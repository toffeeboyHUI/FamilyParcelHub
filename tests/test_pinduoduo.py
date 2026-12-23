"""Synthetic PDD capture/RPC fixtures; no live accounts or network requests."""
import json
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.pinduoduo import PinduoduoProvider, parse_capture_bundle

CREDENTIALS = {"account_id": "synthetic-account", "generation": 2, "owner": "合成测试家人"}
CHALLENGE = "a" * 48
KEY = b"S" * 32
ORDER = "SYNTHETIC_ORDER_A"
WAYBILL = "SYNTHETIC_WAYBILL_A"


def order(oid=ORDER, **extra):
    return {"order_sn": oid, "order_goods": [{"goods_name": "合成测试商品"}], "order_status_prompt": "待收货", **extra}


def capture(orders=None, *, details=None, shipments=None):
    orders = [order()] if orders is None else orders
    pages = [{"endpoint": "order_list_v4", "page": 1, "request_page": 1, "observation_page": 1,
              "offset": 0, "next_offset": "SYNTHETIC_CURSOR" if orders else "", "next_offset_source": "orders[-1].offset", "count": len(orders), "terminal": not orders, "success": True}]
    if orders:
        pages.append({"endpoint": "order_list_v4", "page": 1, "request_page": 1, "observation_page": 2,
                      "offset": "SYNTHETIC_CURSOR", "next_offset": "", "count": 0, "terminal": True, "success": True})
    return {"schema_version": 1, "provider": "pdd", "account_id": CREDENTIALS["account_id"],
            "generation": CREDENTIALS["generation"], "captured_at": "2026-10-22T12:00:00+08:00",
            "authenticated": True, "status": "ready", "complete": True, "orders": orders,
            "details": details if details is not None else [{"order_sn": ORDER, "raw": {"order_sn": ORDER, "shipping_status": 0}}],
            "shipments": shipments or [], "pages": pages, "warnings": []}


def shipping(number=WAYBILL, *, rows=None, **extra):
    return {"order_sn": ORDER, "kind": "shipping", "raw": {"shipping": {
        "tracking_number": number, "shipping_name": "合成快递", "pdd_status": "IN_CABINET",
        "pick_code": "TEST-123", "station_name": "合成测试取件点",
        "traces": rows if rows is not None else [
            {"info": "合成测试：待取件", "time": "2026-08-21 09:30:00", "status": "IN_CABINET"},
            {"info": "合成测试：已揽收", "time": "2026-08-20 08:00:00", "status": "GOT"},
        ], **extra}}}


def test_real_waybill_and_logistics_times_are_not_order_id_or_query_time():
    data = capture(shipments=[shipping()])
    result = parse_capture_bundle(data, CREDENTIALS)
    item = result.parcels[0]
    assert result.complete
    assert item.record_kind == "parcel" and item.order_id == ORDER
    assert item.tracking_number == WAYBILL and item.tracking_number != ORDER
    assert item.status == "pending" and item.pickup_code == "TEST-123"
    assert item.updated_at == "2026-08-21 09:30:00"
    assert item.events[0]["time"] == "2026-08-20 08:00:00"
    assert item.location == "合成测试取件点" and item.owner == CREDENTIALS["owner"]
    assert result.credentials == CREDENTIALS


def test_no_waybill_remains_order_and_workflow_is_separate():
    data = capture([order(order_events=[{"text": "合成测试：付款成功", "time": "2026-08-19 08:00"}])])
    result = parse_capture_bundle(data, CREDENTIALS)
    item = result.parcels[0]
    assert result.complete and item.record_kind == "order"
    assert not item.tracking_number and not item.events
    assert item.order_events == [{"time": "2026-08-19 08:00", "text": "合成测试：付款成功"}]
    assert not item.updated_at and not item.collected_at


@pytest.mark.parametrize("workflow", ["订单已取消", "待发货", "虚拟商品，无需物流"])
def test_confirmed_order_detail_without_waybill_is_not_reported_as_missing_physical_shipping(workflow):
    data = capture([order(order_status_prompt=workflow)], details=[{
        "order_sn": ORDER, "raw": {"order_sn": ORDER, "order_status_prompt": workflow,
                                     "order_goods": [], "express_info": None},
    }])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert result.complete and not result.warnings
    assert len(result.parcels) == 1 and result.parcels[0].record_kind == "order"
    assert result.parcels[0].status == "unknown" and not result.parcels[0].events
    assert not result.parcels[0].tracking_number


@pytest.mark.parametrize("workflow", ["订单已取消", "退款成功", "交易成功", "虚拟商品，无需物流"])
def test_business_workflow_cannot_excuse_a_present_real_waybill_without_shipping_evidence(workflow):
    data = capture([order(order_status_prompt=workflow, tracking_number=WAYBILL)])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and result.warnings
    assert result.parcels[0].record_kind == "parcel" and result.parcels[0].tracking_number == WAYBILL
    assert result.parcels[0].status == "unknown" and not result.parcels[0].pickup_code
    assert not result.parcels[0].events


def test_waybill_equal_to_order_id_is_rejected_as_shipping_identity():
    result = parse_capture_bundle(capture([order(tracking_number=ORDER)]), CREDENTIALS)
    assert result.parcels[0].record_kind == "order"
    assert not result.parcels[0].tracking_number


def test_split_order_keeps_each_actual_waybill():
    second = "SYNTHETIC_WAYBILL_B"
    split = {"order_sn": ORDER, "kind": "split", "raw": {"success": True, "result": {"list": [
        {"tracking_number": WAYBILL, "shipping_id": "TEST_A"},
        {"tracking_number": second, "shipping_id": "TEST_B"},
    ]}}}
    data = capture(shipments=[split, shipping(), shipping(second)])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert result.complete
    assert {p.tracking_number for p in result.parcels} == {WAYBILL, second}
    assert len({p.source_id for p in result.parcels}) == 2


def test_missing_one_split_trace_returns_partial_without_faking_completion():
    split = {"order_sn": ORDER, "kind": "split", "raw": {"result": {"list": [
        {"tracking_number": WAYBILL}, {"tracking_number": "SYNTHETIC_WAYBILL_B"}]}}}
    result = parse_capture_bundle(capture(shipments=[split, shipping()]), CREDENTIALS)
    assert not result.complete and result.warnings and len(result.parcels) == 2


def test_preparation_nodes_go_to_order_events_not_transport_events():
    data = capture(shipments=[shipping(rows=[
        {"info": "合成测试：商家配货", "time": "2026-08-19 07:00", "status": "CONFIRM"},
        {"info": "合成测试：运输中", "time": "2026-08-20 08:00", "status": "DEPARTURE"},
    ], pdd_status="DEPARTURE", pick_code="")])
    item = parse_capture_bundle(data, CREDENTIALS).parcels[0]
    assert len(item.events) == 1
    assert "运输中" in item.events[0]["text"]
    assert {e["text"] for e in item.order_events} == {"合成测试：商家配货", "待收货"}
    assert next(e for e in item.order_events if e["text"] == "待收货")["time"] == ""
    assert item.status == "in_transit"


@pytest.mark.parametrize("when", [None, "08-21 09:30", "今天 09:30"])
def test_missing_or_partial_event_time_does_not_invent_year_or_query_time(when):
    rows = [{"info": "合成测试：派送中", "status": "SEND"}]
    if when is not None:
        rows[0]["time"] = when
    item = parse_capture_bundle(capture(shipments=[shipping(rows=rows, pick_code="", pdd_status="SEND")]), CREDENTIALS).parcels[0]
    assert item.events[0]["time"] == (when or "")
    assert item.updated_at == (when or "")


def test_epoch_timestamp_is_explicit_event_time():
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[
        {"info": "合成测试：已签收", "timestamp": 1792612800000, "status": "SIGNED"}], pick_code="", pdd_status="SIGNED")]), CREDENTIALS).parcels[0]
    assert item.status == "collected" and item.updated_at == item.collected_at
    assert item.updated_at.endswith("+08:00")


def test_unknown_logistics_text_does_not_default_to_transit():
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[{"info": "合成测试：未知平台提示"}], pick_code="", pdd_status="")]), CREDENTIALS).parcels[0]
    assert item.status == "unknown"


def test_explicit_empty_success_needs_terminal_page():
    data = capture([], details=[])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert result.complete and result.parcels == []
    data["pages"][0]["terminal"] = False
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and result.warnings


def test_multiple_pages_require_cursor_chain_and_explicit_end():
    data = capture([order(), order("SYNTHETIC_ORDER_B")], details=[
        {"order_sn": ORDER, "raw": {"order_sn": ORDER, "shipping_status": 0}},
        {"order_sn": "SYNTHETIC_ORDER_B", "raw": {"order_sn": "SYNTHETIC_ORDER_B", "shipping_status": 0}},
    ])
    data["pages"] = [
        {"endpoint": "order_list_v4", "page": 1, "request_page": 1, "offset": "", "next_offset": "CURSOR_A", "next_offset_source": "orders[-1].offset", "count": 1, "terminal": False, "success": True},
        {"endpoint": "order_list_v4", "page": 1, "request_page": 1, "offset": "CURSOR_A", "next_offset": "CURSOR_B", "next_offset_source": "orders[-1].offset", "count": 1, "terminal": False, "success": True},
        {"endpoint": "order_list_v4", "page": 1, "request_page": 1, "offset": "CURSOR_B", "next_offset": "", "count": 0, "terminal": True, "success": True},
    ]
    assert parse_capture_bundle(data, CREDENTIALS).complete
    data["pages"][1]["offset"] = "UNRELATED_CURSOR"
    assert not parse_capture_bundle(data, CREDENTIALS).complete


@pytest.mark.parametrize("field,value", [
    ("orders", None), ("orders", {}), ("orders", [{}]), ("authenticated", False),
    ("complete", 1), ("schema_version", True), ("provider", "jd"),
    ("pages", []), ("details", None), ("shipments", {}), ("captured_at", "not-a-time"),
])
def test_unknown_or_malformed_capture_is_never_empty_success(field, value):
    data = capture()
    data[field] = value
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


@pytest.mark.parametrize("field,value", [
    ("count", False), ("count", 0), ("success", False), ("terminal", 1),
    ("endpoint", "unknown"),
])
def test_invalid_page_proof_rejected(field, value):
    data = capture()
    data["pages"][0][field] = value
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


def test_partial_capture_and_missing_detail_keep_old_records():
    data = capture(details=[])
    data.update(status="partial", complete=False)
    data["pages"][0]["terminal"] = False
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and result.parcels and result.warnings


def test_terminal_list_with_detail_budget_reports_the_actual_stage_without_claiming_ready():
    data = capture(shipments=[shipping()])
    data.update(status="partial", complete=False,
                coverage={"pagination_stop": "explicit_end", "detail_stop": "time_budget"},
                warnings=["本轮浏览器查询达到时间上限，已有记录继续保留。"])
    result = parse_capture_bundle(data, CREDENTIALS)
    message = "；".join(result.warnings)
    assert not result.complete and result.parcels[0].events
    assert "列表分页已明确结束" in message and "详情查询时间预算" in message
    assert "分页尚未完整结束" not in message
    assert "本轮观察 1 单，取得详情 1 单、运输轨迹 1 件" in message
    assert result.credentials == CREDENTIALS
    # The account's existing 250-character diagnostic display retains both
    # counts and the real primary stop reason, instead of only generic paging.
    assert "详情查询时间预算" in message[:250]


@pytest.mark.parametrize("coverage", [None, [], {"pagination_stop": [], "detail_stop": {}},
                                      {"pagination_stop": "SYNTHETIC_PRIVATE_CURSOR", "detail_stop": "SYNTHETIC_PRIVATE_VALUE"}])
def test_untrusted_capture_diagnostics_never_reflect_unknown_values_or_escape_the_parser(coverage):
    data = capture(shipments=[shipping()])
    data.update(status="partial", complete=False, coverage=coverage,
                warnings=["SYNTHETIC_PRIVATE_COOKIE_OR_ORDER", {"secret": "SYNTHETIC_PRIVATE"},
                          "部分真实运单未取得物流详情，未补造轨迹。"])
    result = parse_capture_bundle(data, CREDENTIALS)
    message = "；".join(result.warnings)
    assert not result.complete and "SYNTHETIC_PRIVATE" not in message
    assert "部分真实运单物流详情尚未取得" in message


def test_unfinished_pagination_has_its_own_controlled_limit_reason_even_when_detail_is_present():
    data = capture(shipments=[shipping()])
    data["pages"] = data["pages"][:1]
    data.update(status="partial", complete=False,
                coverage={"pagination_stop": "order_limit", "detail_stop": "complete"})
    result = parse_capture_bundle(data, CREDENTIALS)
    message = "；".join(result.warnings)
    assert not result.complete and "订单分页尚未完整结束" in message and "数量达到上限" in message
    assert "列表分页已明确结束" not in message
    assert result.parcels[0].pickup_code == "TEST-123"


def test_shipping_candidates_without_order_detail_are_counted_as_partial_instead_of_silent_success():
    data = capture([order(tracking_number=WAYBILL)], details=[], shipments=[shipping()])
    result = parse_capture_bundle(data, CREDENTIALS)
    message = "；".join(result.warnings)
    assert not result.complete and result.parcels[0].events
    assert "本轮观察 1 单，取得详情 0 单、运输轨迹 1 件" in message
    assert "订单尚未取得详情" in message
    assert "分页尚未完整结束" not in message


def test_overlapping_order_pages_use_distinct_orders_in_the_partial_coverage_summary():
    data = capture([order(), order()], shipments=[shipping()])
    data.update(status="partial", complete=False,
                coverage={"pagination_stop": "explicit_end", "detail_stop": "missing_responses"})
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and len(result.parcels) == 1
    assert result.warnings[0].startswith("本轮观察 1 单，取得详情 1 单")


def test_partial_scope_separates_no_waybill_orders_from_unconfirmed_physical_details():
    rows = [order(tracking_number=WAYBILL), order("SYNTHETIC_NO_TRACK_A", order_status_prompt="交易成功"),
            order("SYNTHETIC_NO_TRACK_B", order_status_prompt="交易成功")]
    data = capture(rows, details=[{"order_sn": row["order_sn"], "raw": {"orderSn": row["order_sn"], "shippingStatus": 0}} for row in rows], shipments=[shipping()])
    data.update(status="partial", complete=False, coverage={"pagination_stop": "explicit_end", "detail_stop": "missing_responses", "shipping_unconfirmed_orders": 1})
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and len(result.parcels) == 3
    summary = result.warnings[0]
    assert "2 条已取得详情的订单未返回运单" in summary and "1 条运输详情待确认" in summary
    assert "拆包" not in "；".join(result.warnings) and "登录失效" not in "；".join(result.warnings)
    assert all(item.status == "unknown" for item in result.parcels if item.record_kind == "order")
    assert "旧记录和已有详情已保留" in summary


def test_explicit_partial_counts_replace_repeated_coverage_notices_and_do_not_invent_a_split():
    rows = [order(tracking_number=WAYBILL), order("SYNTHETIC_NO_TRACK_A", order_status_prompt="交易成功"),
            order("SYNTHETIC_NO_TRACK_B", order_status_prompt="交易成功")]
    data = capture(rows, details=[{"order_sn": row["order_sn"], "raw": {"orderSn": row["order_sn"], "shippingStatus": 0}} for row in rows], shipments=[shipping()])
    data.update(status="partial", complete=False, coverage={"pagination_stop": "explicit_end", "detail_stop": "missing_responses", "shipping_unconfirmed_orders": 1},
                warnings=["部分真实运单未取得物流详情，未补造轨迹。"])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and len(result.warnings) == 1
    summary = result.warnings[0]
    assert summary.startswith("本轮观察 3 单，取得详情 3 单、运输轨迹 1 件；旧记录和已有详情已保留。")
    assert "2 条已取得详情的订单未返回运单" in summary and "1 条运输详情待确认" in summary
    assert "拆包" not in summary and "分页" not in summary and "响应" not in summary


def test_an_explicit_worker_multi_package_notice_survives_even_when_its_split_response_is_missing():
    data = capture(shipments=[shipping()])
    data.update(status="partial", complete=False, coverage={"pagination_stop": "explicit_end", "detail_stop": "missing_responses", "shipping_unconfirmed_orders": 1},
                warnings=["拆包物流尚未逐一确认，保留为部分结果。"])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and len(result.warnings) == 2
    assert "1 条运输详情待确认" in result.warnings[0]
    assert result.warnings[1] == "部分拆包物流尚未逐一确认。"


def test_real_split_capture_retains_its_specific_warning_despite_explicit_coverage_counts():
    split = {"order_sn": ORDER, "kind": "split", "raw": {"result": {"list": [
        {"tracking_number": WAYBILL}, {"tracking_number": "SYNTHETIC_WAYBILL_B"}]}}}
    data = capture(shipments=[split, shipping()])
    data.update(status="partial", complete=False, coverage={"shipping_unconfirmed_orders": 1},
                warnings=["拆包物流尚未逐一确认，保留为部分结果。"])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and any("拆包物流尚未逐一确认" in warning for warning in result.warnings)
    assert any("运单尚未取得物流详情" in warning for warning in result.warnings)


def test_explicit_coverage_summary_does_not_suppress_real_transport_time_conflicts():
    data = capture(shipments=[shipping(rows=[
        {"info": "合成待取件", "time": "2026-10-22 10:00:00", "status": "IN_CABINET"},
        {"info": "合成运输中", "time": "", "status": "SEND"},
    ])])
    data.update(status="partial", complete=False, coverage={"shipping_unconfirmed_orders": 1})
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and result.parcels[0].status == "unknown"
    assert any("先后无法确认" in warning for warning in result.warnings)


@pytest.mark.parametrize("count", [True, -1, 10001, "SYNTHETIC_PRIVATE_VALUE", {"secret": "SYNTHETIC_PRIVATE_VALUE"}])
def test_invalid_or_untrusted_partial_scope_counts_are_not_reflected(count):
    data = capture(shipments=[shipping()]);data.update(status="partial", complete=False, coverage={"shipping_unconfirmed_orders": count})
    warnings = "；".join(parse_capture_bundle(data, CREDENTIALS).warnings)
    assert "SYNTHETIC_PRIVATE" not in warnings and "条运输详情待确认" not in warnings


def test_a_later_budget_limited_capture_preserves_old_shipping_details_and_unobserved_records(tmp_path):
    from app.storage import Store
    store = Store(tmp_path)
    try:
        aid = store.add_account("pdd", "合成测试账号")["id"]
        credentials = {**CREDENTIALS, "account_id": aid}
        second = "SYNTHETIC_ORDER_B"
        old = capture([order(), order(second, tracking_number="SYNTHETIC_WAYBILL_B")], details=[
            {"order_sn": ORDER, "raw": {"order_sn": ORDER, "shipping_status": 0}},
            {"order_sn": second, "raw": {"order_sn": second, "shipping_status": 0}},
        ], shipments=[shipping(), {"order_sn": second, "kind": "shipping", "raw": {"shipping": {
            "tracking_number": "SYNTHETIC_WAYBILL_B", "shipping_name": "合成快递",
            "traces": [{"info": "合成运输中", "time": "2026-08-21 08:00:00", "status": "SEND"}]}}}])
        old["account_id"] = aid
        assert store.success(aid, parse_capture_bundle(old, credentials))
        before = {item["tracking_number"]: item for item in store.parcels()}
        limited = capture([order(tracking_number=WAYBILL)], details=[])
        limited.update(account_id=aid, status="partial", complete=False,
                       coverage={"pagination_stop": "time_budget", "detail_stop": "time_budget"})
        limited["pages"] = limited["pages"][:1]
        parsed = parse_capture_bundle(limited, credentials)
        assert not parsed.complete and store.success(aid, parsed)
        after = {item["tracking_number"]: item for item in store.parcels()}
        assert set(after) == set(before)
        for number in before:
            assert after[number]["events"] == before[number]["events"]
            assert after[number]["status"] == before[number]["status"]
            assert after[number]["pickup_code"] == before[number]["pickup_code"]
            assert not after[number]["absent"]
            assert after[number]["updated_at"] == before[number]["updated_at"]
        assert store.account(aid)["status"] == "partial"
    finally:
        store.db.close()


@pytest.mark.parametrize("code,kind", [(40001, "auth_expired"), (40017, "verification_required"),
    (54001, "verification_required"), (54002, "verification_required"), (54003, "verification_required"),
    (40002, "upstream_error"), (99999, "upstream_error")])
def test_captured_failure_codes_are_classified_without_private_text(code, kind):
    data = capture()
    data["details"][0]["raw"] = {"error_code": code, "error_msg": "SYNTHETIC_PRIVATE_MESSAGE_DO_NOT_REFLECT"}
    with pytest.raises(ProviderError) as error:
        parse_capture_bundle(data, CREDENTIALS)
    assert error.value.kind == kind
    assert "PRIVATE_MESSAGE" not in str(error.value)


@pytest.mark.parametrize("field", ["account_id", "generation"])
def test_bundle_binding_cannot_cross_accounts_or_generations(field):
    data = capture()
    data[field] = "other-synthetic-binding"
    with pytest.raises(ProviderError) as error:
        parse_capture_bundle(data, CREDENTIALS)
    assert error.value.kind == "auth_expired"


def test_foreign_detail_and_conflicting_duplicate_order_rejected():
    data = capture()
    data["details"][0]["raw"]["order_sn"] = "OTHER_SYNTHETIC_ORDER"
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)
    data = capture([order(), order(order_status_prompt="different")])
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


def provider(tmp_path, handler, **kwargs):
    key_file = tmp_path / "rpc.key"
    key_file.write_bytes(KEY)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return PinduoduoProvider(client, browser_url="http://parcel-browser:18767", key_file=key_file, **kwargs), client


def test_rpc_uses_private_binding_key_and_never_sends_cookie_or_returns_one(tmp_path):
    def handle(request):
        assert request.method == "POST" and request.url.path == "/v1/accounts/synthetic-account/sync"
        assert request.headers["x-parcel-browser-key"] == KEY.hex()
        assert "cookie" not in request.headers and "authorization" not in request.headers
        assert json.loads(request.content) == {"generation": 2}
        assert request.extensions["timeout"]["connect"] == 10
        return httpx.Response(200, json=capture(shipments=[shipping()]), headers={"set-cookie": "DO_NOT_REPLAY=SYNTHETIC"})
    p, client = provider(tmp_path, handle)
    with client:
        client.cookies.set("EXTRANEOUS", "SYNTHETIC")
        client.headers["Authorization"] = "SYNTHETIC_UNRELATED"
        result = p.sync({**CREDENTIALS, "cookie": "SYNTHETIC_MUST_NOT_LEAVE"})
        assert "cookie" not in result.credentials
        p.sync(CREDENTIALS)


@pytest.mark.parametrize("status,body,kind", [
    (401, {"kind": "auth_expired"}, "auth_expired"),
    (409, {"kind": "stale_generation"}, "auth_expired"),
    (409, {"kind": "verification_required"}, "verification_required"),
    (429, {"kind": "upstream_error"}, "rate_limited"),
    (502, {"kind": "schema"}, "schema"),
    (424, {"kind": "unknown"}, "upstream_error"),
    (302, {"kind": "unknown"}, "upstream_error"),
])
def test_rpc_failures_preserve_typed_errors(tmp_path, status, body, kind):
    p, client = provider(tmp_path, lambda r: httpx.Response(status, json={**body, "message": "PRIVATE_SYNTHETIC"}))
    with client, pytest.raises(ProviderError) as error:
        p.sync(CREDENTIALS)
    assert error.value.kind == kind and "PRIVATE_SYNTHETIC" not in str(error.value)


def test_rpc_does_not_follow_redirect_or_accept_html_as_empty(tmp_path):
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(302, text="<html>login</html>", headers={"location": "https://example.com/private"})
    p, client = provider(tmp_path, handle)
    with client, pytest.raises(ProviderError):
        p.sync(CREDENTIALS)
    assert len(calls) == 1


@pytest.mark.parametrize("url", ["https://example.com", "http://user:password@parcel-browser", "http://parcel-browser/api", "http://parcel-browser/?token=x", "file:///tmp/test", "http://parcel-browser\n:18767"])
def test_worker_url_is_explicit_private_origin_only(url):
    with pytest.raises(ValueError):
        PinduoduoProvider(browser_url=url)


def test_keyfile_is_exact_raw_32_bytes_and_missing_config_does_not_contact_network(tmp_path):
    p, client = provider(tmp_path, lambda r: pytest.fail("must not contact worker"))
    p.key_file.write_bytes(b"too-short")
    with client, pytest.raises(ProviderError):
        p.sync(CREDENTIALS)
    with pytest.raises(ProviderError):
        PinduoduoProvider().sync(CREDENTIALS)


def test_browser_auth_wrappers_bind_challenge_to_account_and_hide_worker_state(tmp_path):
    calls = []
    png = b"\x89PNG\r\n\x1a\nSYNTHETIC_PNG_BYTES"
    def handle(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"status": "pending", "challenge_id": CHALLENGE})
        if request.url.path.endswith("/frame"):
            return httpx.Response(200, content=png, headers={"content-type": "image/png"})
        if request.url.path.endswith("/input"):
            return httpx.Response(200, json={"status": "pending", "ok": True})
        if request.url.path.endswith("/check"):
            assert json.loads(request.content) == {"prepare": True}
            return httpx.Response(200, json={"authenticated": True, "status": "identity_required", "account_id": "synthetic-account", "base_generation": 2,
                                             "account_identity": {"provider_account_id": "123456789", "cookie": "SHOULD_NOT_BE_RETURNED"}})
        if request.url.path.endswith("/finish"):
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"authenticated": True, "status": "confirmed", "account_id": "synthetic-new", "generation": 1,
                                         "account_identity": {"provider_account_id": "123456789"}, "cookie": "SHOULD_NOT_BE_RETURNED"})
    p, client = provider(tmp_path, handle)
    with client:
        started = p.start_browser("synthetic-account")
        assert started["challenge_id"] == CHALLENGE
        assert p.browser_frame(CHALLENGE) == png
        for body in ({"kind": "click", "x": 100, "y": 100}, {"kind": "type", "text": "SYNTHETIC"},
                     {"kind": "drag", "from": {"x": 5, "y": 5}, "to": {"x": 25, "y": 5}}, {"kind": "key", "key": "Enter"}):
            assert p.browser_input(CHALLENGE, body)["ok"]
        result = p.poll_browser(CHALLENGE)
        assert result == {"status": "identity_required", "account_id": "synthetic-account", "base_generation": 2,
                          "account_identity": {"provider_account_id": "123456789", "alias": "", "phone_verified_full": "", "phone_masked": "", "evidence": "account_cookie"}}
        assert "credentials" not in result and "SHOULD_NOT_BE_RETURNED" not in json.dumps(result)
        confirmed = p.confirm_browser(CHALLENGE, "synthetic-new")
        assert confirmed["credentials"] == {"account_id": "synthetic-new", "generation": 1}
        p.finish_browser(CHALLENGE)
        with pytest.raises(ProviderError):
            p.poll_browser("b" * 48)


@pytest.mark.parametrize("changes", [{"account_id": "synthetic-other"}, {"base_generation": True}, {"base_generation": -1},
                                      {"base_generation": 9007199254740992}, {"account_identity": None},
                                      {"status": "confirmed", "generation": 3}])
def test_prepared_result_never_silently_commits_or_accepts_wrong_account(tmp_path, changes):
    body = {"authenticated": True, "status": "identity_required", "account_id": CREDENTIALS["account_id"],
            "base_generation": 2, "account_identity": {"provider_account_id": "123456789"}, **changes}
    p, client = provider(tmp_path, lambda _: httpx.Response(200, json=body))
    with client:
        p._challenges[CHALLENGE] = (CREDENTIALS["account_id"], time.monotonic() + 900)
        with pytest.raises(ProviderError):
            p.poll_browser(CHALLENGE)


@pytest.mark.parametrize("changes", [{"account_id": CREDENTIALS["account_id"]}, {"generation": True}, {"generation": 0},
                                      {"generation": 9007199254740992}, {"authenticated": False}, {"account_identity": None}])
def test_commit_validates_exact_destination_generation_and_authentication(tmp_path, changes):
    body = {"authenticated": True, "status": "confirmed", "account_id": "synthetic-new", "generation": 1,
            "account_identity": {"provider_account_id": "123456789"}, **changes}
    def handle(request):
        assert request.url.path.endswith("/commit")
        assert json.loads(request.content) == {"destination_account_id": "synthetic-new"}
        return httpx.Response(200, json=body)
    p, client = provider(tmp_path, handle)
    with client:
        p._challenges[CHALLENGE] = (CREDENTIALS["account_id"], time.monotonic() + 900)
        with pytest.raises(ProviderError):
            p.confirm_browser(CHALLENGE, "synthetic-new")


def test_pdd_identity_is_optional_metadata_and_never_uses_declared_phone_or_visitor_id():
    data = capture(shipments=[shipping()])
    data["account_identity"] = {"provider_account_id": "19000000123", "alias": "SYNTHETIC_UNVERIFIED_ALIAS",
                                "phone_verified_full": "19000000123", "phone_masked": "190****0123",
                                "api_uid": "SYNTHETIC_VISITOR", "cookie": "SYNTHETIC_SECRET"}
    result = parse_capture_bundle(data, CREDENTIALS)
    assert result.account_identity == {"provider_account_id": "19000000123", "alias": "", "phone_verified_full": "", "phone_masked": "", "evidence": "account_cookie"}
    assert result.credentials == CREDENTIALS and result.parcels[0].phone == ""
    assert "SYNTHETIC_SECRET" not in json.dumps(result.account_identity)
    data["account_identity"]["provider_account_id"] = "SYNTHETIC_NOT_NUMERIC"
    assert parse_capture_bundle(data, CREDENTIALS).account_identity["provider_account_id"] == ""
    del data["account_identity"]
    assert parse_capture_bundle(data, CREDENTIALS).account_identity is None


@pytest.mark.parametrize("mode,qr_status,expected", [("qr", "ready", "qr"), ("qr", "loading", "web"),
                                                   ("qr", "failed", "web"), ("web", "ready", "web"),
                                                   (None, None, "web"), ([], [], "web")])
def test_browser_offers_qr_only_after_worker_confirms_ready(tmp_path, mode, qr_status, expected):
    def handle(request):
        return httpx.Response(200, json={"status": "pending", "challenge_id": CHALLENGE, "mode": mode,
                                         "qr_status": qr_status, "cookies": "SYNTHETIC_NEVER_EXPOSE"})
    p, client = provider(tmp_path, handle)
    with client:
        started = p.start_browser("synthetic-account")
    assert started["mode"] == expected
    assert "NEVER_EXPOSE" not in json.dumps(started)


def test_browser_qr_uses_private_rpc_without_returning_worker_state(tmp_path):
    png = b"\x89PNG\r\n\x1a\nSYNTHETIC_ORIGINAL_QR"
    calls = []
    def handle(request):
        calls.append(request.url.path)
        assert request.headers["accept"] == "image/png"
        return httpx.Response(200, content=png, headers={"content-type": "image/png"})
    p, client = provider(tmp_path, handle)
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() + 900)
    with client:
        assert p.browser_qr(CHALLENGE) == png
        with pytest.raises(ProviderError):
            p.browser_qr("b" * 48)
    assert calls == [f"/v1/auth/{CHALLENGE}/qr"]


@pytest.mark.parametrize("kind,status,expected", [("incomplete", 409, "qr_not_ready"),
                                                ("qr_not_ready", 409, "qr_not_ready"),
                                                ("verification_required", 409, "qr_not_ready"),
                                                ("expired", 410, "expired"), ([], 409, "upstream_error")])
def test_browser_qr_errors_are_explicit_and_do_not_return_placeholder(tmp_path, kind, status, expected):
    p, client = provider(tmp_path, lambda request: httpx.Response(status, json={"kind": kind, "message": "SYNTHETIC_PRIVATE"}))
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() + 900)
    with client, pytest.raises(ProviderError) as error:
        p.browser_qr(CHALLENGE)
    assert error.value.kind == expected and "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("body", [
    {"kind": "click", "x": -1, "y": 1}, {"kind": "click", "x": 390, "y": 1},
    {"kind": "click", "x": True, "y": 1}, {"kind": "click", "x": float("nan"), "y": 1},
    {"kind": "type", "text": ""}, {"kind": "type", "text": "x" * 257},
    {"kind": "key", "key": "F12"}, {"kind": "key", "key": []},
    {"kind": "navigate", "url": "https://example.com"},
    {"kind": "click", "x": 1, "y": 1, "url": "https://example.com"},
])
def test_browser_input_only_allows_bounded_human_interaction(tmp_path, body):
    p, client = provider(tmp_path, lambda r: pytest.fail("invalid input must stay local"))
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() + 900)
    with client, pytest.raises(ProviderError):
        p.browser_input(CHALLENGE, body)


def test_empty_transport_history_is_partial_and_does_not_replace_old_trace():
    result = parse_capture_bundle(capture(shipments=[shipping(rows=[])]), CREDENTIALS)
    assert not result.complete and result.warnings
    assert result.parcels[0].events == []


@pytest.mark.parametrize("raw", [{"order_sn": ORDER}, {"shipping": {}}, {"unexpected": []}])
def test_unknown_detail_or_shipping_shape_fails(raw):
    data = capture()
    if "shipping" in raw:
        data["shipments"] = [{"order_sn": ORDER, "kind": "shipping", "raw": raw}]
    else:
        data["details"][0]["raw"] = raw
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


@pytest.mark.parametrize("success", [None, "true", "false", 1, 0])
def test_unknown_success_markers_fail_closed(success):
    data = capture(shipments=[shipping()])
    data["shipments"][0]["raw"]["success"] = success
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


def test_ambiguous_unnumbered_shipping_cannot_attach_to_two_parcels():
    data = capture([order(tracking_number=WAYBILL)], shipments=[
        {"order_sn": ORDER, "kind": "split", "raw": {"result": {"list": [
            {"tracking_number": WAYBILL}, {"tracking_number": "SYNTHETIC_WAYBILL_B"}]}}},
        {"order_sn": ORDER, "kind": "shipping", "raw": {"shipping": {"traces": [{"info": "合成测试：待取件"}]}}},
    ])
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and len(result.parcels) == 2
    assert all(not p.events for p in result.parcels)


def test_one_unnumbered_trace_attaches_only_to_single_explicit_waybill():
    raw = shipping()
    del raw["raw"]["shipping"]["tracking_number"]
    result = parse_capture_bundle(capture([order(tracking_number=WAYBILL)], shipments=[raw]), CREDENTIALS)
    assert result.complete and len(result.parcels) == 1 and result.parcels[0].events


def test_detail_camelcase_shipping_is_recognized_without_losing_preparation_nodes():
    data = capture(details=[{"order_sn": ORDER, "raw": {"orderSn": ORDER,
        "trackingNumber": WAYBILL, "expressInfo": {"shippingName": "合成快递", "pddStatus": "GOT", "traces": [
            {"info": "合成测试：已揽收", "time": "2026-08-20 08:00", "status": "GOT"},
            {"info": "合成测试：商家备货", "time": "2026-08-19 07:00", "status": "CONFIRM"},
        ]}}}])
    item = parse_capture_bundle(data, CREDENTIALS).parcels[0]
    assert len(item.events) == 1
    assert {e["text"] for e in item.order_events} == {"合成测试：商家备货", "待收货"}
    assert item.carrier == "合成快递"


@pytest.mark.parametrize("status", ["pending", "verification_required"])
def test_browser_poll_pending_and_safety_verification_are_explicit(tmp_path, status):
    p, client = provider(tmp_path, lambda r: httpx.Response(200, json={"authenticated": False, "status": status}))
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() + 900)
    with client:
        assert p.poll_browser(CHALLENGE)["status"] == status


@pytest.mark.parametrize("qr_status", ["ready", "loading", "failed", "unavailable", "unknown", [], None])
def test_browser_poll_preserves_only_known_official_qr_state_without_auth(tmp_path, qr_status):
    p, client = provider(tmp_path, lambda r: httpx.Response(200, json={"authenticated": False,
        "status": "pending", "qr_status": qr_status, "cookies": "SYNTHETIC_SECRET"}))
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() + 900)
    with client:
        result = p.poll_browser(CHALLENGE)
    if isinstance(qr_status, str) and qr_status in ("ready", "loading", "failed", "unavailable"):
        assert result["qr_status"] == qr_status
    else:
        assert "qr_status" not in result
    assert result["status"] == "pending" and "credentials" not in result and "SECRET" not in json.dumps(result)


def test_expired_challenge_stays_local_and_does_not_contact_worker(tmp_path):
    p, client = provider(tmp_path, lambda r: pytest.fail("expired challenge must not contact worker"))
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() - 1)
    with client, pytest.raises(ProviderError):
        p.browser_frame(CHALLENGE)


def test_rpc_network_error_and_non_png_are_sanitized(tmp_path):
    def broken(request):
        raise httpx.ReadTimeout("SYNTHETIC_PRIVATE_MUST_NOT_REFLECT", request=request)
    p, client = provider(tmp_path, broken)
    with client, pytest.raises(ProviderError) as error:
        p.sync(CREDENTIALS)
    assert "PRIVATE" not in str(error.value)
    p, client = provider(tmp_path, lambda r: httpx.Response(200, text="<html>login</html>"))
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() + 900)
    with client, pytest.raises(ProviderError):
        p.browser_frame(CHALLENGE)


@pytest.mark.parametrize("value", [{}, [], False, 1.5])
def test_unknown_cursor_shapes_do_not_prove_pagination(value):
    data = capture()
    data["pages"][0]["next_offset"] = value
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


def test_malformed_rpc_error_kind_does_not_escape_as_untyped_exception(tmp_path):
    p, client = provider(tmp_path, lambda r: httpx.Response(502, json={"kind": ["unexpected"]}))
    with client, pytest.raises(ProviderError) as error:
        p.sync(CREDENTIALS)
    assert error.value.kind == "upstream_error"


@pytest.mark.parametrize("generation", [0, -1, True, "1", 1.5, 9007199254740992])
def test_worker_generation_must_be_positive_safe_integer(generation):
    with pytest.raises(ProviderError):
        parse_capture_bundle(capture(), {**CREDENTIALS, "generation": generation})


def test_only_safe_owner_phone_metadata_survives_sync_without_credentials_leak():
    declared = {**CREDENTIALS, "phone": "19900000000", "cookie": "SYNTHETIC_DO_NOT_RETURN", "authorization": "SYNTHETIC_DO_NOT_RETURN"}
    result = parse_capture_bundle(capture(), declared)
    assert result.credentials == {**CREDENTIALS, "phone": "19900000000"}
    assert result.parcels[0].phone == ""  # Login phone is not evidence of consignee identity.
    unsafe = parse_capture_bundle(capture(), {**CREDENTIALS, "owner": "bad\nvalue", "phone": "x" * 41})
    assert "owner" not in unsafe.credentials and "phone" not in unsafe.credentials


@pytest.mark.skipif(shutil.which("node") is None, reason="Optional joint contract test requires Node.js")
def test_actual_node_capture_bundle_contract_roundtrip():
    script = r'''
import {CaptureBundle,PaginationEvidence} from './browser-worker/core.mjs';
const capture=new CaptureBundle('synthetic-account',2),pager=new PaginationEvidence();
const list={kind:'list',endpoint:'order_list_v4'};
pager.add(capture.accept(list,200,{orders:[{order_sn:'SYNTHETIC_ORDER_A',offset:'SYNTHETIC_CURSOR',order_goods:[{goods_name:'合成测试商品'}]}]},{type:'all',page:1,offset:0}));
pager.add(capture.accept(list,200,{orders:[]},{type:'all',page:1,offset:'SYNTHETIC_CURSOR'}));
capture.accept({kind:'detail',order_sn:'SYNTHETIC_ORDER_A'},200,{order_sn:'SYNTHETIC_ORDER_A',shipping_status:0});
console.log(JSON.stringify(capture.result(pager.complete)));
'''
    result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    bundle = json.loads(result.stdout)
    parsed = parse_capture_bundle(bundle, CREDENTIALS)
    assert parsed.complete and len(parsed.parcels) == 1 and parsed.credentials["generation"] == 2
    # Unknown structure admitted as raw by the collector still fails closed here.
    bundle["details"][0]["raw"] = {"unknown": []}
    with pytest.raises(ProviderError):
        parse_capture_bundle(bundle, CREDENTIALS)


@pytest.mark.skipif(shutil.which("node") is None, reason="Optional joint contract test requires Node.js")
def test_actual_node_detail_shipping_equivalence_keeps_no_waybill_business_orders_unknown():
    script = r'''
import {CaptureBundle,PaginationEvidence,OFFICIAL_ORIGIN} from './browser-worker/core.mjs';
import {detailShipmentEvidence} from './browser-worker/browser.mjs';
const capture=new CaptureBundle('synthetic-account',2),pager=new PaginationEvidence();
const oid='SYNTHETIC_ORDER_A',tracking='SYNTHETIC_WAYBILL_A';
const orders=[{order_sn:oid,tracking_number:tracking,order_status_prompt:'交易成功',offset:'SYNTHETIC_A'},
  {order_sn:'SYNTHETIC_NO_TRACK_A',order_status_prompt:'交易成功',offset:'SYNTHETIC_B'},
  {order_sn:'SYNTHETIC_NO_TRACK_B',order_status_prompt:'交易成功',offset:'SYNTHETIC_END'}];
pager.add(capture.accept({kind:'list',endpoint:'order_list_v4'},200,{orders},{type:'all',page:1,offset:0}));
pager.add(capture.accept({kind:'list',endpoint:'order_list_v4'},200,{orders:[]},{type:'all',page:1,offset:'SYNTHETIC_END'}));
let equivalent=false;
for(const order of orders){
  const detail=order.order_sn===oid?{orderSn:oid,trackingNumber:tracking,expressInfo:{trackingNumber:tracking,shippingName:'合成快递',traces:[
    {info:'合成快件已发出，下一站合成分拨中心',time:'2026-10-22 09:00:00',status:'DEPARTURE'},
    {info:'合成包裹已签收',time:'2026-10-22 10:00:00',status:'SIGNED'}]}}
    :{orderSn:order.order_sn,trackingNumber:'',orderGoods:[],orderStatusPrompt:'交易成功'};
  capture.acceptDocument('detail',order.order_sn,detail,OFFICIAL_ORIGIN+'/order.html?order_sn='+order.order_sn);
  if(order.order_sn===oid)equivalent=detailShipmentEvidence(order,{data:detail},oid);
}
console.log(JSON.stringify(capture.result(pager.complete&&equivalent)));
'''
    process = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    bundle = json.loads(process.stdout)
    assert bundle["complete"] and bundle["shipments"] == [] and len(bundle["details"]) == 3
    parsed = parse_capture_bundle(bundle, CREDENTIALS)
    assert parsed.complete and not parsed.warnings and parsed.credentials == CREDENTIALS
    physical = [item for item in parsed.parcels if item.record_kind == "parcel"]
    workflow = [item for item in parsed.parcels if item.record_kind == "order"]
    assert len(physical) == 1 and physical[0].tracking_number == WAYBILL
    assert physical[0].status == "collected" and physical[0].collected_at == "2026-10-22 10:00:00"
    assert len(physical[0].events) == 2 and not physical[0].pickup_code
    assert len(workflow) == 2 and all(item.status == "unknown" and not item.tracking_number and not item.events and not item.collected_at for item in workflow)


@pytest.mark.skipif(shutil.which("node") is None, reason="Optional joint contract test requires Node.js")
@pytest.mark.parametrize("latest_text,latest_status,complete,status", [
    ("合成包裹已签收", "SYNTHETIC_UNPUBLISHED_STATUS", True, "collected"),
    ("合成包裹已签收！（凭取件码）如有问题请电联合成客服", "SYNTHETIC_UNPUBLISHED_STATUS", True, "collected"),
    ("合成您的快件已取出签收，签收代收点：合成妈妈驿站", "SYNTHETIC_UNPUBLISHED_STATUS", True, "collected"),
    ("合成服务提醒，请留意通知", "SYNTHETIC_UNPUBLISHED_STATUS", False, "unknown"),
    ("合成已签收（驿站代收）", "SIGNED", False, "pending"),
])
def test_actual_node_seventeen_bound_detail_nodes_preserve_auxiliary_records_without_inventing_latest_stage(latest_text, latest_status, complete, status):
    script = r'''
import {CaptureBundle,PaginationEvidence,OFFICIAL_ORIGIN} from './browser-worker/core.mjs';
import {detailShipmentEvidence} from './browser-worker/browser.mjs';
const latest=JSON.parse(process.argv[1]),capture=new CaptureBundle('synthetic-account',2),pager=new PaginationEvidence();
const oid='SYNTHETIC_ORDER_A',tracking='SYNTHETIC_WAYBILL_A',order={order_sn:oid,tracking_number:tracking,order_status_prompt:'交易成功',offset:'SYNTHETIC_END'};
pager.add(capture.accept({kind:'list',endpoint:'order_list_v4'},200,{orders:[order]},{type:'all',page:1,offset:0}));
pager.add(capture.accept({kind:'list',endpoint:'order_list_v4'},200,{orders:[]},{type:'all',page:1,offset:'SYNTHETIC_END'}));
const codes=['CREATE','CONFIRM','PRINT','PICK','GOT','SEND','ARRIVAL','DEPARTURE','SEND','ARRIVAL','DEPARTURE','SEND','ARRIVAL','SYNTHETIC_UNPUBLISHED_STATUS','OTHER','SYNTHETIC_UNPUBLISHED_STATUS',latest.status];
const traces=codes.map((code,index)=>{const time='2026-10-22 '+String(index).padStart(2,'0')+':00:00';return {displayTime:time,time,timestamp:1792598400+index*3600,status:code,
  info:index<4?'合成订单处理记录':index>=13&&index<16?'合成服务提醒，请留意通知':index===16?latest.text:'合成快件运输中'};});
const detail={orderSn:oid,trackingNumber:tracking,expressInfo:{trackingNumber:tracking,shippingName:'合成快递',traces}};
capture.acceptDocument('detail',oid,detail,OFFICIAL_ORIGIN+'/order.html?order_sn='+oid);
console.log(JSON.stringify(capture.result(pager.complete&&detailShipmentEvidence(order,{data:detail},oid))));
'''
    process = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script,
                              json.dumps({"text": latest_text, "status": latest_status}, ensure_ascii=False)],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    bundle = json.loads(process.stdout)
    assert bundle["complete"] is complete and bundle["shipments"] == []
    assert len(bundle["details"][0]["raw"]["data"]["expressInfo"]["traces"]) == 17
    parsed = parse_capture_bundle(bundle, CREDENTIALS)
    assert parsed.complete is complete and parsed.credentials == CREDENTIALS
    item = parsed.parcels[0]
    assert item.status == status and item.updated_at == "2026-10-22 16:00:00"
    assert len(item.events) == 13 and len(item.order_events) >= 4
    assert not item.pickup_code and item.tracking_number == WAYBILL
    assert sum(event["text"] == "合成服务提醒，请留意通知" for event in item.events) >= 3


@pytest.mark.skipif(shutil.which("node") is None, reason="Optional joint contract test requires Node.js")
def test_worker_completeness_text_guard_matches_the_python_transport_contract():
    from app.providers.pinduoduo import transport_status
    texts = [
        "合成包裹已签收！（凭取件码）如有问题请电联合成客服", "合成您的快件已取出签收，签收代收点：合成妈妈驿站",
        "合成您的快件已取走【合成驿站】", "合成本人已从驿站取走", "合成收件人已从代收点取出",
        "合成客户已领取", "合成本人签收", "合成快件已取件", "合成您已从快递员处取走",
        "合成快递员已取走，正在运输", "合成快递员已领取快件，正在运输", "合成配送员已取出包裹，继续派送",
        "合成已签收（驿站代收）", "合成驿站已签收", "合成已签收，请凭取件码领取", "合成快件已签收，暂存代收点",
        "合成尚未取走", "合成未本人签收", "合成等待本人签收", "合成待取件", "合成快件暂存代收点",
        "合成快件正在发往驿站", "合成快件已离开分拨中心，发往合成驿站", "合成快件准备签收", "合成运输异常，退回驿站",
        "合成交易成功", "合成订单已完成，配送服务结束", "合成交易成功，发往合成驿站的操作已结束",
        "合成订单已完成，包裹已签收", "合成交易成功，本人已从驿站取走", "合成订单已取消", "合成等待商家发货",
        "合成签收成功（合成代收点）", "合成签收人：合成代收点", "合成快件已由自提柜签收",
        "合成快件已经妥投", "合成订单已完成，快件已由自提柜签收", "合成尚未妥投",
        "合成包裹到达分拣中心", "合成已签收，放在快递柜", "合成已签收，存放在合成驿站",
    ]
    script = "import {transportTextEvidence} from './browser-worker/browser.mjs'; console.log(JSON.stringify(JSON.parse(process.argv[1]).map(transportTextEvidence)));"
    process = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, json.dumps(texts, ensure_ascii=False)],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    assert json.loads(process.stdout) == [transport_status(text) for text in texts]


@pytest.mark.parametrize("page,offset", [(2, "SYNTHETIC_LATER_CURSOR"), (1, "SYNTHETIC_LATER_CURSOR"), (None, ""), (1, None)])
def test_isolated_later_empty_page_or_unknown_start_never_completes(page, offset):
    data = capture([], details=[])
    data["pages"][0].update(page=page, request_page=page, offset=offset)
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and result.parcels == [] and result.warnings


@pytest.mark.skipif(shutil.which("node") is None, reason="Optional joint contract test requires Node.js")
def test_actual_node_isolated_later_empty_capture_cannot_clear_history():
    script = r'''
import {CaptureBundle,PaginationEvidence} from './browser-worker/core.mjs';
const capture=new CaptureBundle('synthetic-account',2),pager=new PaginationEvidence();
pager.add(capture.accept({kind:'list',endpoint:'order_list_v4'},200,{orders:[]},{type:'all',page:2,offset:'SYNTHETIC_LATER_CURSOR'}));
console.log(JSON.stringify(capture.result(pager.complete)));
'''
    result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    bundle = json.loads(result.stdout)
    bundle.update(complete=True, status="ready")  # Even a buggy worker's claim is not sufficient.
    parsed = parse_capture_bundle(bundle, CREDENTIALS)
    assert not parsed.complete and not parsed.parcels


@pytest.mark.parametrize("kind,status,expected", [("expired", 410, "expired"), ("unauthorized", 401, "upstream_error")])
def test_browser_expiry_and_rpc_control_failure_are_not_platform_relogin(tmp_path, kind, status, expected):
    p, client = provider(tmp_path, lambda r: httpx.Response(status, json={"kind": kind, "message": "SYNTHETIC_PRIVATE"}))
    p._challenges[CHALLENGE] = ("synthetic-account", time.monotonic() + 900)
    with client, pytest.raises(ProviderError) as error:
        p.poll_browser(CHALLENGE)
    assert error.value.kind == expected and "PRIVATE" not in str(error.value)


def test_expired_worker_sync_requires_reauthentication_instead_of_auth_dialog_expiry(tmp_path):
    p, client = provider(tmp_path, lambda r: httpx.Response(410, json={"kind": "expired"}))
    with client, pytest.raises(ProviderError) as error:
        p.sync(CREDENTIALS)
    assert error.value.kind == "auth_expired"


@pytest.mark.parametrize("text,code,expected", [
    ("合成：快递员已取件，包裹正在运输", "GOT", "in_transit"),
    ("合成：未本人签收，请核对", "SIGNED", "unknown"),
    ("合成：快件异常退回代收点", "OTHER", "exception"),
    ("合成：包裹已暂存代收点，请取件", "IN_CABINET", "pending"),
    ("合成：已取件", "SIGNED", "collected"),
])
def test_collection_requires_recipient_evidence_and_preserves_exceptions(text, code, expected):
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[{"info": text, "status": code}], pick_code="", pdd_status=code)]), CREDENTIALS).parcels[0]
    assert item.status == expected


@pytest.mark.parametrize("summary", ["交易成功", "已收货", "订单已完成", "已确认收货"])
@pytest.mark.parametrize("container", ["list", "detail"])
def test_order_completion_cannot_sign_physical_parcel_or_invent_transport_time(summary, container):
    raw = {"tracking_number": WAYBILL, "order_status_prompt": summary,
           "status_desc": "已签收", "status": "SIGNED", "pdd_status": "SIGNED",
           "updated_at": "2026-10-22 14:40:00", "update_time": 1792640000}
    data = capture([order(**raw)] if container == "list" else [order(order_status_prompt=summary)],
                   details=[{"order_sn": ORDER, "raw": {"order_sn": ORDER, **raw}}] if container == "detail" else [])
    result = parse_capture_bundle(data, CREDENTIALS)
    item = result.parcels[0]
    assert item.record_kind == "parcel" and item.tracking_number == WAYBILL
    assert item.status == "unknown" and item.status_raw == ""
    assert item.events == [] and item.updated_at == item.collected_at == ""
    assert item.order_events == [{"time": "", "text": summary}]
    assert not result.complete


@pytest.mark.parametrize("summary", ["交易成功", "已收货", "订单已完成"])
def test_order_without_waybill_stays_order_after_business_completion(summary):
    item = parse_capture_bundle(capture([order(order_status_prompt=summary)]), CREDENTIALS).parcels[0]
    assert item.record_kind == "order" and item.status == "unknown"
    assert item.status_raw == summary and item.events == []
    assert not item.tracking_number and not item.updated_at and not item.collected_at


@pytest.mark.parametrize("text,code,expected", [
    ("合成：已签收(驿站代收)", "SIGNED", "pending"),
    ("合成：驿站已签收，请及时领取", "SIGNED", "pending"),
    ("合成：签收人：合成代收点", "SIGNED", "pending"),
    ("合成：已签收，门卫代收", "SIGNED", "pending"),
    ("合成：快件已入库", "SIGNED", "unknown"),  # Generic inventory is not station arrival.
    ("合成：待取件，取件码 TEST-456", "SIGNED", "pending"),
    ("合成：已在合成驿站取出签收", "SIGNED", "collected"),
    ("合成：本人签收", "OTHER", "collected"),
    ("合成：客户已签收", "SIGNED", "collected"),
    ("合成：准备本人签收", "SEND", "in_transit"),
    ("合成：等待本人签收", "SIGNED", "unknown"),
    ("合成：未本人签收，请核对", "SIGNED", "unknown"),
])
def test_transport_receipt_at_station_is_not_recipient_collection(text, code, expected):
    event_time = "2026-10-22 10:43:00"
    item = parse_capture_bundle(capture([order(order_status_prompt="交易成功")], shipments=[shipping(
        rows=[{"info": text, "time": event_time, "status": code}], pick_code="", pdd_status=code,
    )]), CREDENTIALS).parcels[0]
    assert item.status == expected and item.status_raw == text
    assert item.updated_at == event_time
    assert item.collected_at == (event_time if expected == "collected" else "")
    assert [{key: event[key] for key in ("time", "text")} for event in item.events] == [{"time": event_time, "text": text}]
    assert {e["text"] for e in item.order_events} == {"交易成功"}


@pytest.mark.parametrize("text", ["交易成功", "已收货", "订单已完成"])
def test_business_nodes_even_with_signed_code_remain_order_workflow(text):
    item = parse_capture_bundle(capture([order(order_status_prompt=text)], shipments=[shipping(
        rows=[{"info": text, "time": "2026-10-22 14:40", "status": "SIGNED"}],
        pick_code="", pdd_status="",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "unknown" and item.status_raw == ""
    assert item.events == [] and item.updated_at == item.collected_at == ""
    assert {e["text"] for e in item.order_events} == {text}
    assert {e["time"] for e in item.order_events} == {"2026-10-22 14:40", ""}


def test_order_completion_cannot_override_actual_station_or_pickup_evidence():
    item = parse_capture_bundle(capture([order(tracking_number=WAYBILL, order_status_prompt="交易成功",
                                              updated_at="2026-10-22 14:40")], shipments=[shipping()]), CREDENTIALS).parcels[0]
    assert item.status == "pending" and item.pickup_code == "TEST-123"
    assert item.updated_at == "2026-08-21 09:30:00" and not item.collected_at
    assert {e["text"] for e in item.order_events} == {"交易成功"}
    assert all(e["time"] != "2026-10-22 14:40" for e in item.events)


def test_actual_recipient_withdrawal_wins_over_stale_pickup_code():
    item = parse_capture_bundle(capture(shipments=[shipping(
        rows=[{"info": "合成：本人已从驿站取出签收", "time": "2026-10-22 10:43"}],
        pdd_status="IN_CABINET", pick_code="SYNTHETIC-OLD",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "collected" and item.collected_at == "2026-10-22 10:43"


def test_unidentified_shipping_preserves_transport_origin_on_unique_waybill():
    raw = shipping(rows=[], pick_code="", pdd_status="SIGNED", pdd_status_desc="合成：已签收(驿站代收)")
    del raw["raw"]["shipping"]["tracking_number"]
    item = parse_capture_bundle(capture([order(tracking_number=WAYBILL, order_status_prompt="交易成功")],
                                        shipments=[raw]), CREDENTIALS).parcels[0]
    assert item.status == "pending" and item.status_raw == "合成：已签收(驿站代收)"
    assert item.events == [] and not item.updated_at and not item.collected_at


@pytest.mark.parametrize("more", [True, "false", None, 0])
def test_explicit_more_pages_or_unknown_flag_cannot_prove_empty_completion(more):
    data = capture([], details=[])
    data["pages"][0]["has_more"] = more
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


def test_legacy_observer_chain_without_real_request_page_or_cursor_source_is_partial():
    data = capture()
    del data["pages"][0]["request_page"]
    assert not parse_capture_bundle(data, CREDENTIALS).complete
    data = capture()
    del data["pages"][0]["next_offset_source"]
    assert not parse_capture_bundle(data, CREDENTIALS).complete


def test_reused_zero_offset_is_not_advancement_even_with_page_increment():
    data = capture()
    data["pages"][0]["next_offset"] = ""
    data["pages"][1].update(page=2, request_page=2, offset=0)
    assert not parse_capture_bundle(data, CREDENTIALS).complete


def bootstrap_capture():
    """The first document page is independent of the following real XHR."""
    initial = {"orderSn": ORDER, "orderGoods": [{"goodsName": "合成首屏商品"}],
               "orderStatusPrompt": "交易成功", "offset": "SYNTHETIC_DOCUMENT_CURSOR"}
    later = order("SYNTHETIC_ORDER_B", offset="SYNTHETIC_XHR_CURSOR")
    data = capture([initial, later], details=[
        {"order_sn": ORDER, "source": "document", "document_path": "/order.html", "raw": {"data": {
            "orderSn": ORDER, "shippingStatus": 0}}},
        {"order_sn": "SYNTHETIC_ORDER_B", "raw": {"order_sn": "SYNTHETIC_ORDER_B", "shipping_status": 0}},
    ])
    data["bootstrap"] = {"source": "window.rawData.ordersStore.orders", "document_path": "/orders.html",
                         "endpoint": "order_list_v4", "type": "all", "use_v4_api": True,
                         "count": 1, "orders": [initial], "next_offset": initial["offset"],
                         "next_offset_source": "orders[-1].offset"}
    data["pages"] = [
        {"endpoint": "order_list_v4", "source": "xhr", "type": "all", "page": 1, "request_page": 1,
         "offset": initial["offset"], "next_offset": later["offset"], "next_offset_source": "orders[-1].offset",
         "count": 1, "terminal": False, "success": True},
        {"endpoint": "order_list_v4", "source": "xhr", "type": "all", "page": 1, "request_page": 1,
         "offset": later["offset"], "next_offset": None, "count": 0, "terminal": True, "success": True},
    ]
    return data


def test_document_bootstrap_and_real_xhr_cursor_chain_cover_initial_camelcase_orders():
    data = bootstrap_capture()
    result = parse_capture_bundle(data, CREDENTIALS)
    assert result.complete and len(result.parcels) == 2
    assert result.parcels[0].order_id == ORDER and result.parcels[0].title == "合成首屏商品"
    assert result.parcels[0].record_kind == "order" and result.parcels[0].status == "unknown"
    assert data["pages"][0]["offset"] != 0  # Never fabricate a page-zero XHR.


@pytest.mark.parametrize("field,value", [
    ("source", "unverified-document"), ("document_path", "/personal.html"), ("endpoint", "order_list_v3"),
    ("type", "pending"), ("use_v4_api", False), ("next_offset_source", "observed-next-request"),
    ("next_offset", "SYNTHETIC_UNRELATED_CURSOR"),
])
def test_bootstrap_claim_or_unknown_cursor_does_not_promote_partial_to_complete(field, value):
    data = bootstrap_capture()
    data["bootstrap"][field] = value
    result = parse_capture_bundle(data, CREDENTIALS)
    assert not result.complete and result.parcels and result.warnings


def test_bootstrap_first_xhr_must_match_actual_document_cursor():
    data = bootstrap_capture()
    data["pages"][0]["offset"] = "SYNTHETIC_UNRELATED_CURSOR"
    assert not parse_capture_bundle(data, CREDENTIALS).complete
    data = bootstrap_capture()
    del data["bootstrap"]
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


@pytest.mark.parametrize("change", ["count", "missing_order", "replaced_order", "duplicate_order", "invalid_cursor"])
def test_bootstrap_metadata_cannot_replace_actual_independent_records(change):
    data = bootstrap_capture()
    if change == "count":
        data["bootstrap"]["count"] = 2
    elif change == "missing_order":
        data["orders"].pop(0)
    elif change == "replaced_order":
        data["bootstrap"]["orders"] = [{**data["orders"][0], "orderStatusPrompt": "different"}]
    elif change == "duplicate_order":
        data["bootstrap"]["orders"] *= 2
        data["bootstrap"]["count"] = 2
    else:
        data["bootstrap"]["next_offset"] = {"unknown": "cursor"}
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


@pytest.mark.parametrize("change", ["no_xhr", "not_authenticated", "no_terminal"])
def test_document_only_bootstrap_is_never_session_or_completion_proof(change):
    data = bootstrap_capture()
    if change == "no_xhr":
        data["pages"] = []
    elif change == "not_authenticated":
        data["authenticated"] = False
    else:
        data["pages"].pop()
    if change == "no_terminal":
        assert not parse_capture_bundle(data, CREDENTIALS).complete
    else:
        with pytest.raises(ProviderError):
            parse_capture_bundle(data, CREDENTIALS)


def test_empty_document_bootstrap_does_not_prove_empty_account():
    data = capture([], details=[])
    data["bootstrap"] = {"source": "window.rawData.ordersStore.orders", "document_path": "/orders.html",
                         "endpoint": "order_list_v4", "type": "all", "use_v4_api": True,
                         "count": 0, "orders": [], "next_offset": 0, "next_offset_source": "orders[-1].offset"}
    assert not parse_capture_bundle(data, CREDENTIALS).complete


def test_document_detail_express_info_keeps_actual_transport_nodes_and_times():
    rows = [{"deliveryPhone": "SYNTHETIC_MASKED", "displayTime": "2026-10-22 10:43:00",
             "info": "合成：已签收(驿站代收)", "status": "SIGNED", "time": 1792636980, "timestamp": 1792636980000},
            {"displayTime": "2026-10-21 08:30:00", "info": "合成：已揽收", "status": "GOT"}]
    data = capture([order(order_status_prompt="交易成功")], details=[
        {"order_sn": ORDER, "source": "document", "document_path": "/order.html", "raw": {"data": {
            "orderSn": ORDER, "orderStatusPrompt": "交易成功",
            "expressInfo": {"shippingId": 123, "shippingName": "合成快递", "trackingNumber": WAYBILL, "traces": rows},
            "express": {"lastTrace": "合成：已签收(驿站代收)", "prefix": "物流", "statusPrompt": "交易成功",
                        "timeLabel": "合成显示时间", "timestamp": 1792636980000}}}},
    ])
    result = parse_capture_bundle(data, CREDENTIALS)
    item = result.parcels[0]
    assert result.complete and item.tracking_number == WAYBILL and item.carrier == "合成快递"
    assert item.status == "pending" and item.updated_at == "2026-10-22 10:43:00" and not item.collected_at
    assert len(item.events) == 2 and item.order_events == [{"time": "", "text": "交易成功"}]
    assert "deliveryPhone" not in item.events[0] and item.phone == ""


def document_shipping(*, number=WAYBILL, oid=ORDER, cabinet=None):
    return {"order_sn": ORDER, "kind": "shipping", "source": "document", "document_path": "/goods_express.html",
            "raw": {"store": {"traceData": {"shipping": {
                "orderSn": oid, "trackingNumber": number, "shippingName": "合成快递", "shippingStatus": 4,
                "traces": [{"displayTime": "2026-10-22 10:43:00", "info": "合成：已签收(驿站代收)", "status": "SIGNED"}],
                "pickCode": {"SYNTHETIC_UNKNOWN_KEY": "DO_NOT_GUESS"}, "cabinetInfo": None,
            }}, "cabinetData": cabinet if cabinet is not None else {
                "address": "合成取件点", "code": "TEST-4-12", "companyName": "合成驿站公司"}}}}


def test_document_shipping_cabinet_code_binds_only_explicit_same_order_waybill():
    result = parse_capture_bundle(capture([order(order_status_prompt="交易成功")], shipments=[document_shipping()]), CREDENTIALS)
    item = result.parcels[0]
    assert result.complete and item.tracking_number == WAYBILL
    assert item.pickup_code == "TEST-4-12" and item.location == "合成取件点" and item.carrier == "合成快递"
    assert item.status == "pending" and item.updated_at == "2026-10-22 10:43:00"
    assert "DO_NOT_GUESS" not in item.pickup_code


def test_cabinet_data_does_not_spread_to_sibling_waybill_in_split_order():
    other = "SYNTHETIC_WAYBILL_B"
    result = parse_capture_bundle(capture(shipments=[document_shipping(), shipping(other, pick_code="")]), CREDENTIALS)
    by_number = {item.tracking_number: item for item in result.parcels}
    assert by_number[WAYBILL].pickup_code == "TEST-4-12" and by_number[other].pickup_code == ""


@pytest.mark.parametrize("pickup", ["40001", "54001", "54002", "43058"])
def test_numeric_cabinet_pickup_code_is_not_api_auth_error(pickup):
    row = document_shipping(cabinet={"code": pickup, "address": "合成取件点"})
    result = parse_capture_bundle(capture(shipments=[row]), CREDENTIALS)
    assert result.complete and result.parcels[0].pickup_code == pickup and result.parcels[0].status == "pending"


def test_cabinet_explicit_failure_still_takes_precedence_over_business_pickup_code():
    row = document_shipping(cabinet={"code": "40001", "error_code": 54001})
    with pytest.raises(ProviderError) as error:
        parse_capture_bundle(capture(shipments=[row]), CREDENTIALS)
    assert error.value.kind == "verification_required"


@pytest.mark.parametrize("change", ["wrong_order", "missing_order", "no_tracking", "wrong_cabinet_order", "wrong_cabinet_tracking", "unknown_code_shape", "wrong_document"])
def test_document_cabinet_data_needs_strict_order_and_tracking_binding(change):
    row = document_shipping()
    shipping_data = row["raw"]["store"]["traceData"]["shipping"]
    cabinet = row["raw"]["store"]["cabinetData"]
    if change == "wrong_order":
        shipping_data["orderSn"] = "SYNTHETIC_OTHER_ORDER"
    elif change == "missing_order":
        del shipping_data["orderSn"]
    elif change == "no_tracking":
        del shipping_data["trackingNumber"]
    elif change == "wrong_cabinet_order":
        cabinet["orderSn"] = "SYNTHETIC_OTHER_ORDER"
    elif change == "wrong_cabinet_tracking":
        cabinet["trackingNumber"] = "SYNTHETIC_OTHER_WAYBILL"
    elif change == "unknown_code_shape":
        cabinet["code"] = {"unverified": "TEST-123"}
    else:
        row["document_path"] = "/order.html"
    with pytest.raises(ProviderError):
        parse_capture_bundle(capture([order(tracking_number=WAYBILL)], shipments=[row]), CREDENTIALS)


@pytest.mark.parametrize("container", ["detail_nested", "shipping_nested", "split_item", "trace", "camel_snake_order", "camel_snake_tracking"])
def test_explicit_inner_order_or_waybill_conflict_cannot_be_overwritten_by_outer_capture(container):
    alien = "SYNTHETIC_OTHER_ORDER"
    trace = {"info": "合成：本人已领取", "time": "2026-10-22 10:43", "status": "SIGNED"}
    data = capture([order(tracking_number=WAYBILL)])
    if container == "detail_nested":
        data["details"] = [{"order_sn": ORDER, "raw": {"orderSn": ORDER, "trackingNumber": WAYBILL,
            "expressInfo": {"orderSn": alien, "traces": [trace]}}}]
    elif container == "shipping_nested":
        data["shipments"] = [{"order_sn": ORDER, "kind": "shipping", "raw": {"order_sn": ORDER,
            "shipping": {"orderSn": alien, "traces": [trace]}}}]
    elif container == "split_item":
        data["shipments"] = [{"order_sn": ORDER, "kind": "split", "raw": {"list": [
            {"orderSn": alien, "trackingNumber": WAYBILL, "traces": [trace]}]}}]
    elif container == "trace":
        data["shipments"] = [shipping(rows=[{**trace, "orderSn": alien}])]
    elif container == "camel_snake_order":
        data["details"] = [{"order_sn": ORDER, "raw": {"order_sn": ORDER, "orderSn": alien, "shippingStatus": 0}}]
    else:
        data["shipments"] = [shipping(trackingNumber="SYNTHETIC_OTHER_WAYBILL")]
    with pytest.raises(ProviderError):
        parse_capture_bundle(data, CREDENTIALS)


@pytest.mark.skipif(shutil.which("node") is None, reason="Optional joint contract test requires Node.js")
def test_actual_node_document_bootstrap_shipping_contract_roundtrip():
    script = r'''
import {CaptureBundle,PaginationEvidence,OFFICIAL_ORIGIN} from './browser-worker/core.mjs';
const capture=new CaptureBundle('synthetic-account',2),pager=new PaginationEvidence();
const oid='SYNTHETIC_ORDER_A',waybill='SYNTHETIC_WAYBILL_A',offset='SYNTHETIC_DOCUMENT_CURSOR';
const bootstrap=capture.acceptBootstrap({type:0,useV4Api:true,orders:[{orderSn:oid,offset,
  orderGoods:[{goodsName:'合成首屏商品'}],orderStatusPrompt:'交易成功'}]},OFFICIAL_ORIGIN+'/orders.html?type=0');
pager.addBootstrap(bootstrap);
pager.add(capture.accept({kind:'list',endpoint:'order_list_v4'},200,{orders:[]},{type:'all',page:1,offset}));
capture.acceptDocument('detail',oid,{orderSn:oid,expressInfo:{shippingId:123,shippingName:'合成快递',trackingNumber:waybill,
  traces:[{displayTime:'2026-10-22 10:43:00',info:'合成：已签收(驿站代收)',status:'SIGNED'}]}},
  OFFICIAL_ORIGIN+'/order.html?order_sn='+oid);
capture.acceptDocument('shipping',oid,{traceData:{shipping:{orderSn:oid,trackingNumber:waybill,shippingName:'合成快递',
  shippingStatus:4,traces:[{displayTime:'2026-10-22 10:43:00',info:'合成：已签收(驿站代收)',status:'SIGNED'}],
  pickCode:{unverified:'DO_NOT_GUESS'},cabinetInfo:null}},cabinetData:{code:'TEST-4-12',address:'合成取件点',companyName:'合成驿站'}},
  OFFICIAL_ORIGIN+'/goods_express.html?order_sn='+oid);
console.log(JSON.stringify(capture.result(pager.complete)));
'''
    process = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
    bundle = json.loads(process.stdout)
    parsed = parse_capture_bundle(bundle, CREDENTIALS)
    assert parsed.complete and len(parsed.parcels) == 1
    item = parsed.parcels[0]
    assert item.tracking_number == WAYBILL and item.status == "pending" and item.pickup_code == "TEST-4-12"
    assert item.updated_at == "2026-10-22 10:43:00" and not item.collected_at
    assert item.title == "合成首屏商品" and len(item.events) == 1


@pytest.mark.parametrize("text", [
    "您的快件已取走【合成驿站】", "合成：包裹已取走", "合成：本人已从驿站取走签收",
    "合成：收件人已取出", "合成：客户已领取", "合成：已取件",
    "合成：本人已从驿站取走", "合成：收件人已从代收点取出", "合成：您已从快递员处取走",
])
def test_explicit_transport_withdrawal_wins_over_and_clears_historical_pickup_code(text):
    when = "2026-08-21 09:30:00"
    item = parse_capture_bundle(capture([order(order_status_prompt="交易成功")], shipments=[shipping(
        rows=[{"info": text, "time": when, "status": "SIGNED"}], pdd_status="IN_CABINET", pick_code="TEST-OLD",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "collected" and item.pickup_code == ""
    assert item.updated_at == item.collected_at == when
    assert [{key: event[key] for key in ("time", "text")} for event in item.events] == [{"time": when, "text": text}]


@pytest.mark.parametrize("text", [
    "合成：快递员已取走，正在运输", "合成：揽收员已取走", "合成：寄件员已取走",
    "合成：配送员已取走，继续派送", "合成：快递员已上门取件",
    "合成：快递员已取出包裹，继续派送", "合成：快递员已领取快件，正在运输", "合成：配送员已取出包裹，继续派送",
])
def test_courier_or_sender_taking_parcel_is_not_recipient_withdrawal(text):
    item = parse_capture_bundle(capture(shipments=[shipping(
        rows=[{"info": text, "time": "2026-10-22 10:43", "status": "GOT"}],
        pdd_status="GOT", pick_code="TEST-PRESERVED",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "in_transit" and item.pickup_code == "" and item.location == "" and not item.collected_at


@pytest.mark.parametrize("text", ["合成：尚未取走", "合成：等待本人取走", "合成：待取走", "合成：未被客户取走"])
def test_negative_or_future_withdrawal_does_not_clear_pending_code(text):
    item = parse_capture_bundle(capture(shipments=[shipping(
        rows=[{"info": text, "time": "2026-10-22 10:43", "status": "IN_CABINET"}],
        pdd_status="IN_CABINET", pick_code="TEST-PRESERVED",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "pending" and item.pickup_code == "TEST-PRESERVED" and not item.collected_at


def test_explicit_shipping_signature_outranks_and_clears_old_cabinet_code():
    item = parse_capture_bundle(capture(shipments=[shipping(
        rows=[{"info": "合成：已签收", "time": "2026-10-22 10:43", "status": "SIGNED"}],
        pdd_status="SIGNED", pick_code="TEST-PRESERVED",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "collected" and item.pickup_code == "" and item.collected_at == "2026-10-22 10:43"


@pytest.mark.parametrize("text", ["合成：包裹已签收！（凭取件码）", "合成：快件已签收", "合成：签收成功（凭码）"])
@pytest.mark.parametrize("old_code", ["", "TEST-OLD-CODE"])
def test_transport_signature_completion_is_not_pending_just_because_code_remains(text, old_code):
    when = "2026-03-10 15:08:00"
    item = parse_capture_bundle(capture([order(order_status_prompt="交易成功")], shipments=[shipping(
        rows=[{"info": text, "time": when}], pdd_status="IN_CABINET", pick_code=old_code,
    )]), CREDENTIALS).parcels[0]
    assert item.status == "collected" and item.pickup_code == ""
    assert item.updated_at == item.collected_at == when and item.status_raw == text
    assert [{key: event[key] for key in ("time", "text")} for event in item.events] == [{"time": when, "text": text}]
    assert item.order_events == [{"time": "", "text": "交易成功"}]


@pytest.mark.parametrize("text", [
    "合成：包裹已签收（驿站代收）", "合成：服务站已签收，请领取", "合成：签收人：前台",
    "合成：快件已签收，暂存代收点", "合成：已签收，请凭取件码领取", "合成：已签收，快件已入库",
    "合成：签收成功（驿站代收）", "合成：签收成功（自提柜暂存）",
])
def test_explicit_proxy_receipt_or_waiting_collection_still_pending_despite_signed_code(text):
    item = parse_capture_bundle(capture(shipments=[shipping(
        rows=[{"info": text, "time": "2026-03-10 15:08"}], pdd_status="SIGNED", pick_code="TEST-CURRENT",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "pending" and item.pickup_code == "TEST-CURRENT" and not item.collected_at


@pytest.mark.parametrize("text", ["合成：尚未签收", "合成：非本人签收，请核对", "合成：等待本人签收", "合成：签收失败"])
def test_negative_signature_is_not_completed_by_signed_code_or_old_pickup(text):
    item = parse_capture_bundle(capture(shipments=[shipping(
        rows=[{"info": text, "time": "2026-03-10 15:08"}], pdd_status="SIGNED", pick_code="TEST-OLD",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "unknown" and not item.collected_at


def test_pickup_code_alone_or_its_age_does_not_prove_pending_or_completion():
    item = parse_capture_bundle(capture(shipments=[shipping(
        rows=[{"info": "合成：来源未说明当前状态", "time": "2026-03-10 15:08"}], pdd_status="", pick_code="TEST-OLD",
    )]), CREDENTIALS).parcels[0]
    assert item.status == "unknown" and item.pickup_code == "TEST-OLD" and not item.collected_at


@pytest.mark.parametrize("hint", ["IN_CABINET", "SIGNED", ""])
@pytest.mark.parametrize("old_code", ["", "TEST-OLD"])
@pytest.mark.parametrize("text", [
    "合成：快件已离开【合成始发网点】，正发往【合成转运中心】",
    "合成：快件正在运输，正发往【合成驿站】",
    "合成：快件已到达【合成转运中心】，已入库",
])
def test_latest_actual_movement_outranks_stale_cabinet_hint_and_clears_pickup_instructions(hint, old_code, text):
    latest_time = "2026-09-20 14:07:00"
    result = parse_capture_bundle(capture([order(order_status_prompt="交易成功")], shipments=[shipping(
        rows=[{"info": "合成：驿站代收，待取件", "time": "2026-09-19 10:00:00"},
              {"info": text, "time": latest_time}], pdd_status=hint, pick_code=old_code,
    )]), CREDENTIALS)
    item = result.parcels[0]
    assert item.status == "in_transit" and not item.pickup_code and not item.location and not item.collected_at
    assert item.updated_at == latest_time and item.status_raw == text and len(item.events) == 2
    assert item.events[-1]["stage"] == "运输中" and item.events[-1]["stage_origin"] == "derived"
    assert item.order_events == [{"time": "", "text": "交易成功"}]


@pytest.mark.parametrize("arrival", ["合成：快件已到达【合成驿站】", "合成：快件已送至【合成丰巢柜机】"])
def test_explicit_actual_pickup_arrival_after_movement_still_pending(arrival):
    result = parse_capture_bundle(capture(shipments=[shipping(rows=[
        {"info": "合成：快件已离开合成网点，正发往合成驿站", "time": "2026-09-19 10:00:00"},
        {"info": arrival, "time": "2026-09-20 14:07:00"}], pdd_status="GOT", pick_code="TEST-CURRENT")]), CREDENTIALS)
    item = result.parcels[0]
    assert item.status == "pending" and item.pickup_code == "TEST-CURRENT" and item.location


@pytest.mark.parametrize("waiting_time", ["", "2026-09-20 14:07:00"])
def test_undated_or_equal_time_movement_and_pickup_conflict_is_unknown(waiting_time):
    result = parse_capture_bundle(capture(shipments=[shipping(rows=[
        {"info": "合成：快件已离开网点，正发往转运中心", "time": "2026-09-20 14:07:00"},
        {"info": "合成：驿站待取件", "time": waiting_time}], pick_code="TEST-OLD")]), CREDENTIALS)
    item = result.parcels[0]
    assert item.status == "unknown" and not item.pickup_code and not item.location and not item.updated_at
    assert not result.complete and result.warnings and len(item.events) == 2


def test_source_node_label_is_display_only_and_does_not_override_station_receipt_text():
    row = {"info": "合成：已签收，驿站代收，请领取", "time": "2026-09-20 14:07:00", "statusDesc": "已签收"}
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[row], pick_code="TEST-CURRENT")]), CREDENTIALS).parcels[0]
    assert item.status == "pending" and item.pickup_code == "TEST-CURRENT"
    assert item.events[0]["stage"] == "已签收" and item.events[0]["stage_origin"] == "source"


def test_signed_node_with_station_code_collection_instruction_is_still_pending():
    text = "合成：【代收点】快件已投递，收件人凭取件码在【合成驿站】领取"
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[{
        "info": text, "time": "2026-09-20 14:07:00", "statusDesc": "已签收"}],
        pdd_status="SIGNED", pick_code="TEST-CURRENT")]), CREDENTIALS).parcels[0]
    assert item.status == "pending" and item.pickup_code == "TEST-CURRENT" and not item.collected_at
    assert item.events[0]["stage"] == "已签收" and item.events[0]["stage_origin"] == "source"


def test_numeric_stage_is_not_guessed_and_missing_label_remains_missing():
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[
        {"info": "合成：来源没有提供明确物流节点", "time": "2026-09-20 14:07:00", "track_type": 999, "status": 123}],
        pdd_status="", pick_code="")]), CREDENTIALS).parcels[0]
    assert item.status == "unknown" and "stage" not in item.events[0]


@pytest.mark.parametrize("relative", ["今天 11:12:19", "昨天 11:12:19", "09-20 11:12"])
@pytest.mark.parametrize("clock_field", ["timestamp", "time"])
def test_actual_timestamp_is_not_masked_by_relative_display_time(relative, clock_field):
    from datetime import datetime
    actual = "2026-09-20T11:12:19+08:00"
    numeric = int(datetime.fromisoformat(actual).timestamp())
    row = {"info": "合成：驿站待取件", "displayTime": relative, clock_field: numeric * 1000}
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[row])]), CREDENTIALS).parcels[0]
    assert item.updated_at == actual and item.events[0]["time"] == actual and item.status == "pending"


def test_relative_display_without_absolute_source_time_is_not_dated_from_query_time():
    row = {"info": "合成：驿站待取件", "displayTime": "今天 11:12:19"}
    item = parse_capture_bundle(capture(shipments=[shipping(rows=[row])]), CREDENTIALS).parcels[0]
    assert item.events[0]["time"] == "今天 11:12:19"

@pytest.mark.parametrize('text', [
    '合成：您的快件已由【合成自提柜】签收',
    '合成：【合成自提柜】包裹已签收，已经妥投',
])
def test_final_cabinet_carrier_receipt_automatically_exits_pickup_without_personal_claim(text):
    from app.providers.pinduoduo import transport_stage,transport_status,transport_completion_event
    old_code='SYNTHETIC-CURRENT-CODE'
    result=parse_capture_bundle(capture(shipments=[shipping(rows=[{'info':text,'time':'2026-08-20 10:57:40'}],pdd_status='SIGNED',pick_code=old_code)]),CREDENTIALS)
    item=result.parcels[0]
    assert transport_status(text)=='collected'
    assert item.status=='collected' and not item.pickup_code and item.collected_at=='2026-08-20 10:57:40'
    assert item.events[0]['stage']=='已签收' and item.events[0]['stage_origin']=='derived'
    assert transport_completion_event(item.events)=={'time':'2026-08-20 10:57:40','text':text}
    assert transport_stage({'text':text,'stage':'待取件','stage_origin':'derived'})=={'stage':'已签收','stage_origin':'derived'}


def test_original_carrier_stage_is_preserved_while_old_derived_display_is_recomputed():
    from app.providers.pinduoduo import transport_stage
    text='合成：您的快件已由【合成柜机】签收'
    assert transport_stage({'text':text,'stage':'待取件','stage_origin':'source'})=={'stage':'待取件','stage_origin':'source'}
    assert transport_stage({'text':text,'statusDesc':'已签收'})=={'stage':'已签收','stage_origin':'source'}
    assert transport_stage({'text':'合成：未由自提柜签收，请核对'})!={'stage':'已签收','stage_origin':'derived'}


def lifecycle_rows(completed='合成：您的快件已取走【合成原驿站】', later='合成：您的快件已送至合成另一柜机，请领取', *, gap_days=60):
    from datetime import datetime,timedelta
    first=datetime(2026,2,3,14,16,24)
    return [{'text':completed,'time':first.isoformat(' ')},
            {'text':later,'time':(first+timedelta(days=gap_days)).isoformat(' ')}]


@pytest.mark.parametrize('terminal', [
    '合成：您的快件已取走【合成原驿站】',
    '合成：本人已从合成驿站取出包裹',
    '合成：您已从合成柜机取走包裹',
    '合成：您的快件已取出签收，签收代收点为合成站',
    '合成：收件人已领取',
    '合成：客户已取件',
])
@pytest.mark.parametrize('later', ['合成：快件已送至合成另一柜机，请领取', '合成：快件已离开合成中心，正发往合成网点'])
def test_same_bound_order_late_new_lifecycle_keeps_both_real_times_and_strong_withdrawal(terminal,later):
    from copy import deepcopy
    from app.providers.pinduoduo import transport_lifecycle_conflict
    rows=lifecycle_rows(terminal,later);before=deepcopy(rows)
    evidence=transport_lifecycle_conflict(rows)
    assert evidence['kind']=='post_collection_lifecycle'
    assert evidence['completion']==rows[0]
    assert evidence['later']['time']==rows[1]['time'] and evidence['later']['text']==later
    assert evidence['later']['status'] in ('pending','in_transit') and rows==before


@pytest.mark.parametrize('terminal', [
    '合成：包裹已签收！（凭取件码）',
    '合成：您的快件已由【合成自提柜】签收',
    '合成：驿站代收，请领取',
    '合成：本人已签收',
    '合成：交易成功，订单已完成',
    '合成：快递员已取走您的快件',
    '合成：配送员已领取快件，继续派送',
    '合成：您的快件未实际取走',
    '合成：您的快件已取走，但并非本人操作',
])
def test_carrier_proxy_business_courier_or_negated_receipt_is_not_lifecycle_withdrawal(terminal):
    from app.providers.pinduoduo import transport_lifecycle_conflict
    assert transport_lifecycle_conflict(lifecycle_rows(terminal)) is None


@pytest.mark.parametrize('gap', [0,1,3,29])
def test_short_interval_activity_never_uses_long_interval_lifecycle_barrier(gap):
    from app.providers.pinduoduo import transport_lifecycle_conflict
    assert transport_lifecycle_conflict(lifecycle_rows(gap_days=gap)) is None


@pytest.mark.parametrize('reopen', [
    '合成：快件已退回原寄件网点', '合成：收件人拒收，正在处理中',
    '合成：您的快件重新派送中', '合成：您的快件再次配送', '合成：快件二次派送',
    '合成：商家重新发货', '合成：包裹重新寄出', '合成：物流更正先前签收记录',
    '合成：签收异常处理中', '合成：未实际签收，已联系网点', '合成：已撤销签收',
])
def test_explicit_return_redelivery_or_correction_cannot_be_hidden_by_lifecycle_barrier(reopen):
    from app.providers.pinduoduo import transport_lifecycle_conflict
    rows=lifecycle_rows();rows.insert(1,{'text':reopen,'time':'2026-03-10 12:00:00'})
    assert transport_lifecycle_conflict(rows) is None


@pytest.mark.parametrize('bad_time', ['', '今天 10:00', '2026-02-03', 'SYNTHETIC_UNKNOWN_TIME'])
def test_lifecycle_requires_real_full_clock_for_every_physical_node(bad_time):
    from app.providers.pinduoduo import transport_lifecycle_conflict
    rows=lifecycle_rows();rows[0]['time']=bad_time
    assert transport_lifecycle_conflict(rows) is None


def test_lifecycle_requires_first_later_activity_itself_to_start_after_thirty_days():
    from app.providers.pinduoduo import transport_lifecycle_conflict
    rows=lifecycle_rows();rows.insert(1,{'text':'合成：快件继续派送中','time':'2026-02-05 11:00:00'})
    assert transport_lifecycle_conflict(rows) is None


def test_lifecycle_tied_incompatible_latest_or_completion_nodes_are_not_guessed():
    from app.providers.pinduoduo import transport_lifecycle_conflict
    rows=lifecycle_rows();rows.append({'text':'合成：快件正在运输中','time':rows[-1]['time']})
    assert transport_lifecycle_conflict(rows) is None
    rows=lifecycle_rows();rows.append({'text':'合成：快件待领取','time':rows[0]['time']})
    assert transport_lifecycle_conflict(rows) is None


def test_lifecycle_source_stage_alone_is_not_personal_withdrawal_evidence():
    from app.providers.pinduoduo import transport_lifecycle_conflict
    rows=lifecycle_rows('合成：快件已由柜机签收');rows[0].update(stage='已取件',stage_origin='source')
    assert transport_lifecycle_conflict(rows) is None


def test_parser_does_not_revive_completed_order_from_late_reused_waybill_activity():
    rows=lifecycle_rows();raw=[{'info':r['text'],'time':r['time']} for r in rows]
    result=parse_capture_bundle(capture(shipments=[shipping(rows=raw,pdd_status='IN_CABINET',pick_code='SYNTHETIC-OLD-CODE')]),CREDENTIALS)
    item=result.parcels[0]
    assert item.status=='collected' and item.collected_at==rows[0]['time'] and item.updated_at==rows[0]['time']
    assert item.status_raw==rows[0]['text'] and not item.pickup_code and not item.location
    assert {(e['time'],e['text']) for e in item.events}=={(r['time'],r['text']) for r in rows}
    assert any('明确取走后' in w and '后续轨迹需核对' in w for w in result.warnings)
    assert result.complete  # This historical per-parcel conflict is not missing account coverage.


def test_parser_allows_explicit_redelivery_and_retains_its_real_current_code():
    rows=lifecycle_rows();raw=[{'info':rows[0]['text'],'time':rows[0]['time']},
        {'info':'合成：快件退回原网点，重新派送','time':'2026-03-10 12:00:00'},
        {'info':rows[1]['text'],'time':rows[1]['time']}]
    item=parse_capture_bundle(capture(shipments=[shipping(rows=raw,pdd_status='IN_CABINET',pick_code='SYNTHETIC-NEW-CURRENT-CODE')]),CREDENTIALS).parcels[0]
    assert item.status=='pending' and item.pickup_code=='SYNTHETIC-NEW-CURRENT-CODE' and not item.collected_at


@pytest.mark.parametrize('text', [
    '合成：快件已由【合成自提柜】签收', '合成：【合成快递柜】包裹已签收，已经妥投',
    '合成：签收成功（合成驿站）', '合成：合成驿站已签收',
    '合成：包裹已投递合成自提柜，已签收', '合成：快件已经妥投',
    '合成：快件已妥投（合成柜机）',
    '合成：签收成功（合成代收点）',
])
def test_platform_final_receipt_is_completion_even_when_a_pickup_place_is_named(text):
    from app.providers.pinduoduo import transport_completion_kind,transport_event_status
    when='2026-08-20 11:20:30'
    event={'info':text,'time':when}
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[event],pdd_status='IN_CABINET',pick_code='SYNTHETIC-OLD-CODE')]),CREDENTIALS).parcels[0]
    assert item.status=='collected' and item.collected_at==item.updated_at==when and not item.pickup_code
    assert transport_event_status(event)=='collected'
    assert transport_completion_kind(event)=='carrier_receipt'


@pytest.mark.parametrize('text', [
    '合成：包裹已签收，驿站代收', '合成：由前台代签，等待领取',
    '合成：签收人：门卫', '合成：已由自提柜签收，请凭取件码领取',
    '合成：快件已签收，暂存合成自提柜', '合成：快件已入柜',
    '合成：已送至合成驿站，等待领取', '合成：已签收，快件已入库',
    '合成：【自提柜】快件已投递，收件人凭取件码领取',
])
@pytest.mark.parametrize('label', [None,'已签收'])
def test_explicit_storage_or_collection_instruction_is_not_hidden_by_source_receipt(text,label):
    from app.providers.pinduoduo import transport_completion_kind,transport_event_status
    event={'info':text,'time':'2026-08-20 11:20:30','status':'SIGNED'}
    if label: event['statusDesc']=label
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[event],pdd_status='SIGNED',pick_code='SYNTHETIC-CURRENT-CODE')]),CREDENTIALS).parcels[0]
    assert item.status=='pending' and item.pickup_code=='SYNTHETIC-CURRENT-CODE' and not item.collected_at
    assert transport_event_status(event)=='pending' and transport_completion_kind(event)==''


@pytest.mark.parametrize('fields', [
    {'status':'SIGNED'}, {'statusDesc':'已签收'}, {'status':'已签收'},
    {'statusDesc':'已妥投'},
    {'stage':'已签收','stage_origin':'source'},
    {'stages':[{'stage':'已签收','origin':'source'}]},
])
def test_real_physical_source_completion_label_can_resolve_an_ambiguous_trace(fields):
    from app.providers.pinduoduo import transport_completion_kind,transport_event_status,transport_state_event
    event={'text':'合成：来源更新了此快件的配送结果','time':'2026-08-20 11:20:30',**fields}
    assert transport_event_status(event)=='collected' and transport_completion_kind(event)=='carrier_receipt'
    assert transport_state_event([event])=={'time':event['time'],'text':event['text'],'status':'collected'}


@pytest.mark.parametrize('fields', [
    {'stage':'已签收','stage_origin':'derived'}, {'stage':'已签收'},
    {'stages':[{'stage':'已签收','origin':'derived'}]},
])
def test_cached_derived_or_unattributed_stage_never_proves_a_completion(fields):
    from app.providers.pinduoduo import transport_completion_kind,transport_event_status
    event={'text':'合成：来源更新了此快件的配送结果','time':'2026-08-20 11:20:30',**fields}
    assert transport_event_status(event)=='unknown' and transport_completion_kind(event)==''


@pytest.mark.parametrize('text,expected', [
    ('合成：尚未签收','unknown'), ('合成：尚未妥投','unknown'),
    ('合成：快递员已取出包裹，继续派送','in_transit'),
    ('合成：快件正在运输，发往合成驿站','in_transit'),
    ('合成：交易成功，订单已完成','unknown'), ('合成：系统已自动确认收货','unknown'),
])
def test_source_signed_does_not_override_negation_business_or_courier_evidence(text,expected):
    from app.providers.pinduoduo import transport_completion_kind,transport_event_status
    event={'text':text,'time':'2026-08-20 11:20:30','status':'SIGNED','stage':'已签收','stage_origin':'source'}
    assert transport_event_status(event)==expected and transport_completion_kind(event)==''


def test_latest_source_receipt_beats_old_aggregate_cabinet_hint_but_not_a_later_pickup_node():
    from app.providers.pinduoduo import transport_completion_kind,transport_state_event
    source={'info':'合成：来源更新了此快件的配送结果','time':'2026-08-20 11:20:30','status':'SIGNED'}
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[source],pdd_status='IN_CABINET',pick_code='SYNTHETIC-OLD-CODE')]),CREDENTIALS).parcels[0]
    assert item.status=='collected' and not item.pickup_code
    assert item.events[0]['stage_origin']=='source' and transport_completion_kind(item.events[0])=='carrier_receipt'
    later={'text':'合成：原签收记录更正，重新派送至驿站，请领取','time':'2026-08-21 11:20:30'}
    assert transport_state_event([item.events[0],later])['status']=='pending'


@pytest.mark.parametrize('text,kind', [
    ('合成：本人已从合成柜机取走包裹','recipient_withdrawal'),
    ('合成：您的快件已取走【合成驿站】','recipient_withdrawal'),
    ('合成：快递员已取走包裹，继续派送',''),
    ('合成：您的快件已取走，但并非本人操作','carrier_receipt'),
    ('合成：已由自提柜签收','carrier_receipt'),
])
def test_personal_withdrawal_evidence_is_distinct_from_ordinary_carrier_receipt(text,kind):
    from app.providers.pinduoduo import transport_completion_kind
    assert transport_completion_kind({'text':text})==kind


@pytest.mark.parametrize('text', ['合成：订单已完成，快件已由自提柜签收','合成：交易成功，包裹已经妥投'])
def test_real_carrier_completion_in_a_transport_node_is_not_dropped_as_order_workflow(text):
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[{'info':text,'time':'2026-08-20 11:20:30'}],pick_code='SYNTHETIC-OLD-CODE')]),CREDENTIALS).parcels[0]
    assert item.status=='collected' and not item.pickup_code and item.events[0]['text']==text


def test_real_source_waiting_stage_is_not_confused_with_a_cached_derived_guess():
    from app.providers.pinduoduo import transport_event_status
    event={'info':'合成：包裹已由自提柜签收','time':'2026-08-20 11:20:30','stage':'待取件','stage_origin':'source'}
    assert transport_event_status(event)=='pending'
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[event],pdd_status='SIGNED',pick_code='SYNTHETIC-CURRENT-CODE')]),CREDENTIALS).parcels[0]
    assert item.status=='pending' and item.pickup_code=='SYNTHETIC-CURRENT-CODE'
    assert transport_event_status({**event,'stage_origin':'derived'})=='collected'


def test_source_inventory_label_alone_does_not_assert_recipient_pickup_arrival():
    from app.providers.pinduoduo import transport_event_status
    event={'text':'合成：快件已入库','time':'2026-08-20 11:20:30','stage':'已入库','stage_origin':'source'}
    assert transport_event_status(event)=='unknown'


def test_unmatched_lifecycle_is_auditable_but_does_not_control_current_state_or_timing():
    from app.providers.pinduoduo import transport_event_status,transport_state_event,transport_completion_kind,transport_lifecycle_conflict,transport_movement_conflict
    current={'text':'合成：已入柜，待取件','time':'2026-05-03 08:00:00'}
    past={'text':'合成：本人已从柜机取走','time':'2026-05-04 08:00:00','state_scope':'unmatched_lifecycle'}
    assert transport_event_status(past)=='unknown' and transport_completion_kind(past)==''
    assert transport_state_event([current,past])['status']=='pending'
    assert transport_state_event([current,{**past,'time':'今天 08:00:00'}])['time']==current['time']
    assert transport_lifecycle_conflict([current,past]) is None
    assert not transport_movement_conflict([current,{**past,'text':'合成：快件正在运输'}])


def test_courier_collection_scope_does_not_override_explicit_recipient_or_negative_text():
    from app.providers.pinduoduo import transport_event_status
    assert transport_event_status({'text':'合成：快件已取件','state_scope':'courier_collection'})=='in_transit'
    assert transport_event_status({'text':'合成：本人已取件','state_scope':'courier_collection'})=='collected'
    assert transport_event_status({'text':'合成：尚未已取件','state_scope':'courier_collection'})=='unknown'


def test_normalization_retains_unmatched_history_without_using_its_status_or_date():
    current={'info':'合成：已入柜，待取件','time':'2026-05-03 08:00:00'}
    history={'info':'合成：本人已从柜机取走','time':'2026-05-04 08:00:00','state_scope':'unmatched_lifecycle'}
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[current,history])]),CREDENTIALS).parcels[0]
    assert item.status=='pending' and item.pickup_code and item.updated_at==current['time']
    assert len(item.events)==2 and item.events[-1]['state_scope']=='unmatched_lifecycle'


def test_a_current_valid_duplicate_is_not_suppressed_by_an_unmatched_history_copy():
    text='合成：快件已签收';when='2026-05-03 08:00:00'
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[
        {'info':text,'time':when,'state_scope':'unmatched_lifecycle'},
        {'info':text,'time':when},
    ])]),CREDENTIALS).parcels[0]
    assert item.status=='collected' and len(item.events)==1 and 'state_scope' not in item.events[0]


@pytest.mark.parametrize('scope',[None,[],{},True,'SYNTHETIC_UNKNOWN_SCOPE'])
def test_unknown_scope_metadata_neither_crashes_nor_suppresses_actual_carrier_evidence(scope):
    item=parse_capture_bundle(capture(shipments=[shipping(rows=[{'info':'合成：快件已签收','time':'2026-05-03 08:00:00','state_scope':scope}])]),CREDENTIALS).parcels[0]
    assert item.status=='collected' and 'state_scope' not in item.events[0]


@pytest.mark.parametrize('text,status',[
    ('合成：快件已送达收件人。','collected'),
    ('合成：快件配送完成。','collected'),
    ('合成：已到达合成配送站。','in_transit'),
    ('合成：已送达合成快递营业厅。','in_transit'),
    ('合成：已送达合成服务点，请自提。','pending'),
    ('合成：配送完成，等待领取。','pending'),
])
def test_new_physical_delivery_node_not_old_cabinet_summary_controls_pickup_code(text,status):
    rows=[{'info':'合成：旧节点已入柜，等待领取。','time':'2026-05-02 08:00:00','status':'IN_CABINET'},
          {'info':text,'time':'2026-05-03 08:00:00','status':'OTHER'}]
    item=parse_capture_bundle(capture(shipments=[shipping(rows=rows)]),CREDENTIALS).parcels[0]
    assert item.status==status and item.updated_at=='2026-05-03 08:00:00'
    assert bool(item.pickup_code)==(status=='pending')
    assert bool(item.collected_at)==(status=='collected')
    if status=='in_transit': assert not item.location


@pytest.mark.parametrize('label',['已送达','配送完成','DELIVERED'])
def test_bound_shipping_delivery_label_remains_source_text_and_clears_old_cabinet_code(label):
    rows=[{'info':'合成：运输中。','time':'2026-05-02 08:00:00','status':'SEND'},
          {'info':'合成：本次服务结果已更新。','time':'2026-05-03 08:00:00','status_name':label}]
    item=parse_capture_bundle(capture(shipments=[shipping(rows=rows)]),CREDENTIALS).parcels[0]
    assert item.status=='collected' and not item.pickup_code and item.collected_at=='2026-05-03 08:00:00'
    assert item.events[-1]['stage']==label and item.events[-1]['stage_origin']=='source'
