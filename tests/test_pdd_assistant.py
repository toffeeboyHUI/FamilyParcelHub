"""Frozen synthetic official-assistant RPC shapes; never real profiles/data."""
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path

import httpx
import pytest

import app.providers.pdd_assistant as assistant
from app.providers.base import ProviderError
from app.providers.pinduoduo import PinduoduoProvider
from app.providers.pdd_assistant import (AssistantSync, PinduoduoAssistantProvider,
    parse_assistant_bundle, RECEIVE, PICKUP, PICKUP_TERMINAL_WARNING)


CREDENTIALS = {"account_id": "synthetic", "generation": 2}


def bundle():
    received = {"order_sn": "SYNTHETIC_ORDER", "shipping_id": 123,
        "tracking_number": "SYNTHETIC_TRACK", "shipping_name": "合成快递", "status_type": 500,
        "status_type_desc": "近1周已签收", "package_desc": "合成商品"}
    pickup = {"order_sn": "SYNTHETIC_ORDER", "shipping_id": 123,
        "tracking_number": "SYNTHETIC_TRACK", "shipping_name": "合成快递", "pick_code": "1-2-3000",
        "pickup_status": 0, "station": {"company_name": "合成驿站", "address": "合成门口左边"},
        "track_desc": "包裹已到合成驿站", "package_desc": "合成商品",
        "order_list": [{"order_sn": "SYNTHETIC_ORDER"}]}
    return {"schema_version": 1, "capture_kind": "pdd_assistant", **CREDENTIALS,
        "preview": False, "complete": False, "producer_complete": False,
        "coverage": "unverified", "identity": "unverified", "entries": [
            {"kind": "phones", "source": "ssr", "page": "search", "data": {"new_binding_list": [
                {"alias": "合成家人", "mobile_id": "SYNTHETIC_PHONE_ID", "phone_masked": "199****0001"}]}},
            {"kind": "list", "source": "ssr", "page": "search", "query_type": 0,
             "data": {"track_info_list": [received]}},
            {"kind": "pickup", "source": "ssr", "page": "pickup", "data": {"count": 1, "combine_list": [pickup]}}],
        "scoped_coverage": {
            "receive": {"complete": False, "status": "partial", "reason": "first_screen_only", "rows_observed": 1},
            "pickup": {"complete": True, "status": "complete", "reason": "explicit_count_match", "server_count": 1, "rows_observed": 1}},
        "session_refresh": {"status": "skipped", "reason": "renewal_disabled_for_safe_read"},
        "warnings": ["assistant_receive_first_screen_partial", "assistant_identity_unverified", "session_refresh_disabled_for_safe_read"],
        "ssr": [{"page": "search", "store_path": "rawData.store", "status": "available", "phone_rows": 1,
                 "parcel_rows": 1, "groups": [{"scope": "receive", "tab_key_kind": "all", "page": 1, "row_count": 1, "has_more": True}]},
                {"page": "pickup", "store_path": "rawData.stores.store", "status": "available", "phone_rows": 0,
                 "parcel_rows": 1, "pickup_group_rows": 1, "pickup_server_count": 1, "pickup_count_matches": True, "pickup_code_rows": 1}],
        "blocked_request_count": 0, "diagnostic": {}}


def receive_row(value):
    return value["entries"][1]["data"]["track_info_list"][0]


def pickup_row(value):
    return value["entries"][2]["data"]["combine_list"][0]


def test_long_station_combination_keeps_complete_bounded_source_address():
    value = bundle()
    company, address = "合" * 300, "成" * 300
    pickup_row(value)["station"] = {"company_name": company, "address": address}
    result = parse_assistant_bundle(value, CREDENTIALS, scopes=(PICKUP,))
    assert not result.errors and result.results[PICKUP].complete
    assert result.results[PICKUP].parcels[0].location == address


def parse(value=None, scopes=(RECEIVE, PICKUP)):
    return parse_assistant_bundle(bundle() if value is None else value, CREDENTIALS, scopes=scopes)


def test_valid_scopes_have_separate_coverage_and_no_inferred_identity_or_time():
    value = bundle()
    result = parse(value)
    assert isinstance(result, AssistantSync) and not result.errors and set(result.results) == {RECEIVE, PICKUP}
    received, pickup = result.results[RECEIVE], result.results[PICKUP]
    assert not received.complete and received.current_inventory_source_ids == ()
    assert pickup.complete and pickup.current_inventory_source_ids == (pickup.parcels[0].source_id,)
    assert received.parcels[0].status == "unknown" and pickup.parcels[0].status == "pending"
    for scope in result.results.values():
        assert scope.credentials is scope.account_identity is None
        for item in scope.parcels:
            assert item.owner == item.phone == item.phone_origin == item.updated_at == item.collected_at == ""
            assert item.events == [] and item.completion_basis == ""
            assert item.title == "合成商品"
    encoded = json.dumps({key: asdict(item) for key, item in result.results.items()}, ensure_ascii=False)
    assert "SYNTHETIC_PHONE_ID" not in encoded and "199" not in encoded and "skipped" not in encoded
    assert pickup.parcels[0].location == "合成驿站 · 合成门口左边"
    assert received.parcels[0].source_id.split(":", 1)[1] == pickup.parcels[0].source_id.split(":", 1)[1]
    assert value == bundle()  # Parser does not mutate capture or credentials.


@pytest.mark.parametrize("field,value", [("schema_version", True), ("schema_version", 2),
    ("capture_kind", "pdd"), ("preview", True), ("preview", 0), ("complete", True),
    ("producer_complete", True), ("coverage", "complete"), ("identity", "verified"),
    ("account_id", "SYNTHETIC_OTHER_ACCOUNT"), ("generation", 3), ("generation", True),
    ("generation", 2.0), ("entries", []), ("entries", {}), ("scoped_coverage", None)])
def test_invalid_or_wrong_profile_envelopes_raise_global_controlled_error(field, value):
    data = bundle(); data[field] = value
    with pytest.raises(ProviderError) as caught:
        parse(data)
    assert caught.value.kind == "schema" and "SYNTHETIC_OTHER" not in caught.value.message


@pytest.mark.parametrize("scopes", [None, (), "assistant_receive", [""], [RECEIVE, RECEIVE], ["other"], [RECEIVE, PICKUP, ""]])
def test_invalid_requested_scopes_are_rejected_before_rpc(scopes, tmp_path):
    key = tmp_path / "synthetic.key"; key.write_bytes(b"x" * 32)
    def forbidden(request):
        raise AssertionError("No RPC for invalid scope selection")
    with httpx.Client(transport=httpx.MockTransport(forbidden)) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        with pytest.raises(ValueError):
            provider.sync_assistant(CREDENTIALS, scopes=scopes)


def test_real_rpc_contract_uses_only_private_generation_and_existing_key(tmp_path):
    key = tmp_path / "synthetic.key"; key.write_bytes(b"x" * 32)
    observed = []
    def handle(request):
        observed.append(request)
        assert request.method == "POST" and request.url.path == "/v1/accounts/synthetic/assistant-sync"
        assert json.loads(request.content) == {"generation": 2}
        assert request.headers["x-parcel-browser-key"] == (b"x" * 32).hex()
        assert not any(name in request.headers for name in ("origin", "cookie", "authorization", "proxy-authorization"))
        return httpx.Response(200, json=bundle())
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        result = provider.sync_assistant(CREDENTIALS, scopes=[PICKUP])
    assert len(observed) == 1 and set(result.results) == {PICKUP} and not result.errors


@pytest.mark.parametrize("kind,expected,status", [("auth_expired", "auth_expired", 401),
    ("verification_required", "verification_required", 409), ("rate_limited", "rate_limited", 429),
    ("stale_generation", "unavailable", 409), ("state_error", "unavailable", 500),
    ("unknown", "unavailable", 410), ("schema", "schema", 502), ("raw-secret", "upstream_error", 500)])
def test_rpc_fixed_errors_remain_controlled_global_failures(tmp_path, kind, expected, status):
    key = tmp_path / "synthetic.key"; key.write_bytes(b"x" * 32)
    def handle(request):
        return httpx.Response(status, json={"kind": kind, "message": "SYNTHETIC_PRIVATE_ERROR"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        with pytest.raises(ProviderError) as caught:
            provider.sync_assistant(CREDENTIALS, scopes=[PICKUP])
    assert caught.value.kind == expected and "SYNTHETIC_PRIVATE_ERROR" not in str(caught.value)


@pytest.mark.parametrize("kind,expected", [("terms_required", "verification_required"),
    ("busy", "unavailable"), ("incomplete", "upstream_error"), ("unavailable", "unavailable"),
    ("unauthorized", "unavailable")])
def test_assistant_specific_fixed_error_kinds_do_not_change_legacy_rpc(tmp_path, kind, expected):
    key = tmp_path / "synthetic.key"; key.write_bytes(b"x" * 32)
    def handle(request):
        return httpx.Response(409, json={"kind": kind, "message": "SYNTHETIC_RAW_SECRET"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        with pytest.raises(ProviderError) as caught:
            provider.sync_assistant(CREDENTIALS, scopes=[PICKUP])
    assert caught.value.kind == expected and "SYNTHETIC_RAW_SECRET" not in str(caught.value)
    if kind == "terms_required":
        assert "本人确认服务条款" in caught.value.message
    if kind == "unauthorized":
        assert "无需重新手机登录" in caught.value.message


def test_assistant_transport_strips_inherited_origin_auth_and_cookie_headers(tmp_path):
    key = tmp_path / "synthetic.key"; key.write_bytes(b"x" * 32)
    def handle(request):
        assert not any(k in request.headers for k in ("origin", "cookie", "authorization", "proxy-authorization"))
        return httpx.Response(200, json=bundle())
    with httpx.Client(transport=httpx.MockTransport(handle), headers={"Origin": "https://example.invalid",
            "Authorization": "SYNTHETIC_PRIVATE", "Proxy-Authorization": "SYNTHETIC_PRIVATE"},
            cookies={"SYNTHETIC_COOKIE": "SYNTHETIC_PRIVATE"}) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        assert provider.sync_assistant(CREDENTIALS, scopes=[PICKUP]).results[PICKUP].complete


@pytest.mark.parametrize("auth", [("SYNTHETIC_USER", "SYNTHETIC_PASSWORD"),
    httpx.BasicAuth("SYNTHETIC_USER", "SYNTHETIC_PASSWORD")])
def test_assistant_send_does_not_reapply_client_auth_and_closes_response(tmp_path, auth):
    key = tmp_path / "synthetic.key"; key.write_bytes(b"x" * 32)
    class TrackedBody(httpx.SyncByteStream):
        closed = False
        def __iter__(self):
            yield json.dumps(bundle()).encode("utf-8")
        def close(self):
            self.closed = True
    body = TrackedBody()
    responses = []
    def handle(request):
        assert "authorization" not in request.headers
        assert request.headers["x-parcel-browser-key"] == (b"x" * 32).hex()
        response = httpx.Response(200, headers={"content-type": "application/json"}, stream=body)
        responses.append(response)
        return response
    with httpx.Client(transport=httpx.MockTransport(handle), auth=auth) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        assert provider.sync_assistant(CREDENTIALS, scopes=[PICKUP]).results[PICKUP].complete
    assert len(responses) == 1 and responses[0].is_closed and body.closed


@pytest.mark.parametrize("mode", ["oversize", "html", "malformed", "array", "redirect", "network"])
def test_assistant_response_bounds_and_malformed_errors_never_become_empty_success(tmp_path, monkeypatch, mode):
    key = tmp_path / "synthetic.key"; key.write_bytes(b"x" * 32)
    if mode == "oversize":
        monkeypatch.setattr(assistant, "_MAX_RESPONSE", 500)
    calls = []
    def handle(request):
        calls.append(request)
        if mode == "network":
            raise httpx.ConnectError("SYNTHETIC_RAW_SECRET", request=request)
        if mode == "html":
            return httpx.Response(200, text="SYNTHETIC_RAW_SECRET")
        if mode == "malformed":
            return httpx.Response(200, content=b"{SYNTHETIC_RAW_SECRET", headers={"Content-Type": "application/json"})
        if mode == "array":
            return httpx.Response(200, json=[])
        if mode == "redirect":
            return httpx.Response(302, json={}, headers={"Location": "https://example.invalid/SHOULD_NOT_FOLLOW"})
        return httpx.Response(200, json=bundle())
    with httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=True) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        with pytest.raises(ProviderError) as caught:
            provider.sync_assistant(CREDENTIALS, scopes=[PICKUP])
    assert len(calls) == 1 and "SYNTHETIC_RAW_SECRET" not in str(caught.value)
    assert caught.value.kind == ("network_error" if mode == "network" else "upstream_error" if mode == "redirect" else "schema")


@pytest.mark.parametrize("contents", [None, b"short", b"x" * 33])
def test_bad_control_key_is_configuration_error_not_phone_login_failure(tmp_path, contents):
    key = tmp_path / "synthetic.key"
    if contents is not None:
        key.write_bytes(contents)
    def handle(request):
        raise AssertionError("No request with invalid private key")
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker:3000", key_file=key)
        with pytest.raises(ProviderError) as caught:
            provider.sync_assistant(CREDENTIALS, scopes=[PICKUP])
    assert caught.value.kind == "unavailable" and "无需重新手机登录" in caught.value.message


@pytest.mark.parametrize("status_code", [0, 2, 500, "500", "2"])
def test_native_numbers_do_not_claim_personal_collection(status_code):
    value = bundle()
    receive_row(value)["status_type"] = status_code
    pickup_row(value)["pickup_status"] = status_code
    result = parse(value)
    assert result.results[RECEIVE].parcels[0].status == "unknown"
    assert result.results[PICKUP].parcels[0].status == "pending"
    assert result.results[PICKUP].parcels[0].collected_at == ""


@pytest.mark.parametrize("text", ["本人已领取", "收件人已从合成柜取走快件", "您的快件已派送至本人", "本人已签收"])
def test_pickup_same_row_strict_terminal_text_preserves_code_as_explicit_partial_conflict(text):
    value = bundle(); pickup_row(value)["track_desc"] = text
    result = parse(value)
    assert PICKUP not in result.errors
    scope = result.results[PICKUP]
    assert not scope.complete and scope.current_inventory_source_ids == ()
    assert scope.warnings == [PICKUP_TERMINAL_WARNING]
    item = scope.parcels[0]
    assert item.status == "pending" and item.pickup_code == "1-2-3000"
    assert item.status_raw == text and item.location == "合成驿站 · 合成门口左边"
    assert item.events == [] and item.updated_at == item.collected_at == ""


@pytest.mark.parametrize("text", ["包裹已签收", "您的快件已投递", "您的快件已送达", "包裹已到合成驿站",
    "尚未本人签收", "您的快件投递失败"])
@pytest.mark.parametrize("native", [0, 2, 500])
def test_pickup_generic_or_negative_text_and_numeric_flags_do_not_create_terminal_conflict(text, native):
    value = bundle(); pickup_row(value).update(track_desc=text, pickup_status=native, status_type=native)
    result = parse(value).results[PICKUP]
    assert result.complete and result.current_inventory_source_ids
    assert result.warnings == [] and result.parcels[0].status == "pending"
    assert result.parcels[0].pickup_code == "1-2-3000"
    assert result.parcels[0].events == [] and result.parcels[0].collected_at == ""


@pytest.mark.parametrize("ssr_terminal", [False, True])
def test_conflicting_terminal_summary_across_pickup_observations_is_not_silently_dropped(ssr_terminal):
    value = bundle()
    network = deepcopy(value["entries"][2]); network.update(source="network"); network.pop("page")
    if ssr_terminal:
        pickup_row(value)["track_desc"] = "本人已领取"
    else:
        network["data"]["combine_list"][0]["track_desc"] = "本人已领取"
    value["entries"].append(network)
    result = parse(value)
    assert PICKUP in result.errors and PICKUP not in result.results
    assert RECEIVE in result.results


def test_one_strict_terminal_row_makes_whole_pickup_scope_partial_without_hiding_other_codes():
    value = bundle(); first = pickup_row(value); first["track_desc"] = "本人已领取"
    other = deepcopy(first); other.update(tracking_number="SYNTHETIC_SECOND_TRACK", order_sn="SYNTHETIC_SECOND_ORDER",
        order_list=[], pick_code="SECOND-CODE", track_desc="包裹已到合成驿站")
    value["entries"][2]["data"]["combine_list"].append(other); value["entries"][2]["data"]["count"] = 2
    value["scoped_coverage"]["pickup"].update(server_count=2, rows_observed=2)
    value["ssr"][1].update(parcel_rows=2, pickup_server_count=2)
    result = parse(value).results[PICKUP]
    assert not result.complete and result.current_inventory_source_ids == ()
    assert {item.pickup_code for item in result.parcels} == {"1-2-3000", "SECOND-CODE"}
    assert all(item.status == "pending" and not item.collected_at and item.events == [] for item in result.parcels)
    assert result.warnings == [PICKUP_TERMINAL_WARNING]


@pytest.mark.parametrize("text,state", [("您的快件正在派送中", "in_transit"),
    ("您的快件暂存合成驿站，请领取", "pending"), ("收件人已从合成柜取走快件", "collected"),
    ("本人已签收", "collected"), ("您的快件已送达本人", "collected"),
    ("您的快件已派送成功", "collected"), ("包裹已签收", "unknown"),
    ("近1周已签收", "unknown"), ("已由合成驿站签收", "unknown"),
    ("已送达合成驿站，请凭码领取", "pending"), ("合成：派送失败", "exception"),
    ("尚未本人签收", "unknown"), ("快递员已取件", "in_transit")])
def test_receive_uses_precise_physical_source_text_and_never_fabricates_dates(text, state):
    value = bundle(); receive_row(value).update(track_desc=text, pick_code="TEST-OLD-CODE")
    item = parse(value).results[RECEIVE].parcels[0]
    assert item.status == state and item.events == [] and item.updated_at == item.collected_at == ""
    if state in {"collected", "in_transit", "exception"}:
        assert item.pickup_code == ""


@pytest.mark.parametrize("text", ["您的快件已投递", "您的快件已送达", "您的快件已派送成功"])
@pytest.mark.parametrize("site", [{"company_name": "合成妈妈驿站"}, {"address": "合成丰巢柜"},
    {"company_name": "合成小店", "address": "合成小区门口左侧"}])
def test_receive_generic_delivery_with_validated_pickup_site_is_not_recipient_collection(text, site):
    value = bundle(); receive_row(value).update(track_desc=text, station=site, pick_code="TEST-PENDING-CODE")
    item = parse(value).results[RECEIVE].parcels[0]
    assert item.status == "unknown" and item.pickup_code == "TEST-PENDING-CODE"
    assert item.events == [] and item.updated_at == item.collected_at == ""
    assert text in item.status_raw
    assert all(place not in item.status_raw for place in site.values())


@pytest.mark.parametrize("site", [{"company_name": "合成妈妈驿站"}, {"address": "合成丰巢柜"}])
def test_receive_explicit_personal_withdrawal_still_wins_station_context(site):
    value = bundle(); receive_row(value).update(track_desc="本人已领取", station=site, pick_code="OLD-CODE")
    item = parse(value).results[RECEIVE].parcels[0]
    assert item.status == "collected" and item.pickup_code == ""
    assert item.events == [] and item.updated_at == item.collected_at == ""


@pytest.mark.parametrize("text", ["您的快件已投递", "您的快件已送达", "您的快件已派送成功"])
def test_receive_home_delivery_without_pickup_site_remains_delivered(text):
    value = bundle(); receive_row(value).update(track_desc=text)
    item = parse(value).results[RECEIVE].parcels[0]
    assert item.status == "collected" and not item.pickup_code


@pytest.mark.parametrize("text", [
    "您的快件已派送至本人，如有疑问请联系网点",
    "您的快件已送达，如有疑问请联系网点",
    "您的快件已投递，如有问题请联系营业部",
    "您的快件已派送成功，请联系网点咨询",
    "合成网点已派送至本人，如有疑问请联系营业部",
    "您的快件已送达，如有问题请联系网点签收人员",
])
def test_direct_delivery_is_not_negated_by_a_customer_service_contact_tail(text):
    value = bundle(); receive_row(value).update(track_desc=text)
    item = parse(value).results[RECEIVE].parcels[0]
    assert item.status == "collected" and not item.pickup_code
    assert item.events == [] and item.updated_at == item.collected_at == ""


@pytest.mark.parametrize("text", [
    "您的快件已送达合成妈妈驿站",
    "您的快件已投递至合成自提柜",
    "您的快件已投递，凭码到合成驿站领取",
    "您的快件已送达，合成丰巢柜待取",
    "您的快件已投递，请联系合成驿站领取",
    "您的快件已送达，取件地址：合成妈妈驿站",
    "您的快件未送达，如有疑问请联系网点",
    "您的快件投递失败，如有问题请联系营业部",
])
def test_actual_proxy_collection_negative_or_failure_context_never_becomes_direct_collection(text):
    value = bundle(); receive_row(value).update(track_desc=text, pick_code="TEST-PENDING-CODE")
    item = parse(value).results[RECEIVE].parcels[0]
    assert item.status != "collected"
    assert item.events == [] and item.updated_at == item.collected_at == ""


@pytest.mark.parametrize("label,state", [("已签收", "unknown"), ("近1周已签收", "unknown"),
    ("已取走", "collected"), ("待取件", "pending"), ("已取件", "unknown"), ("派送中", "in_transit")])
def test_aggregate_labels_are_not_promoted_to_physical_pickup(label, state):
    value = bundle(); receive_row(value)["status_type_desc"] = label
    assert parse(value).results[RECEIVE].parcels[0].status == state


def test_source_id_is_stable_across_codes_station_title_native_numbers_and_phone_bindings():
    before = parse().results[PICKUP].parcels[0]
    value = bundle()
    pickup_row(value).update(pick_code="9-8-7000", pickup_status=2, package_desc="新合成商品",
        station={"company_name": "新名称", "address": "合成门口右边"})
    value["entries"][0]["data"]["new_binding_list"] = [{"alias": "合成别名", "phone_masked": "188****0002"}]
    after = parse(value).results[PICKUP].parcels[0]
    assert before.source_id == after.source_id and before.pickup_code != after.pickup_code


@pytest.mark.parametrize("raw,expected", [
    ("取件码 01-02-0034", "01-02-0034"), ("取件码：01-02-0034", "01-02-0034"),
    ("取件码: 00012345", "00012345"), ("取件码　1-02-0034", "1-02-0034"),
    ("取件码01-02-0034", "01-02-0034"), ("01-02-0034", "01-02-0034"),
    ("取件码 01-02-0034 请及时领取", "取件码 01-02-0034 请及时领取"),
    ("您的取件码 01-02-0034", "您的取件码 01-02-0034"),
    ("取件码 ABC123", "取件码 ABC123"), ("取件码 01--02-0034", "取件码 01--02-0034"),
    ("取件码 01-02-0034 / 99-88-7777", "取件码 01-02-0034 / 99-88-7777"),
])
@pytest.mark.parametrize("scope", [RECEIVE, PICKUP])
def test_explicit_assistant_code_field_canonicalizes_only_complete_numeric_display_labels(raw, expected, scope):
    value = bundle()
    row = receive_row(value) if scope == RECEIVE else pickup_row(value)
    row.update(pick_code=raw, track_desc="合成包裹暂存合成驿站，请及时领取")
    before = deepcopy(value)
    item = parse(value, scopes=(scope,)).results[scope].parcels[0]
    assert item.pickup_code == expected and item.status == "pending"
    assert item.status_raw.startswith(row["track_desc"])
    assert item.updated_at == item.collected_at == "" and item.events == []
    assert value == before


def test_logistics_free_text_code_is_not_extracted_as_an_explicit_code_field():
    value = bundle()
    pickup_row(value).update(pick_code="", track_desc="合成驿站待取，取件码 01-02-0034")
    item = parse(value).results[PICKUP].parcels[0]
    assert item.pickup_code == "" and item.status_raw == pickup_row(value)["track_desc"]


def test_canonical_carrier_and_waybill_formatting_have_same_source_identity():
    first = bundle(); pickup_row(first)["shipping_name"] = "中通快递"
    second = deepcopy(first); pickup_row(second).update(shipping_name="zto", tracking_number="  synthetic_track  ")
    assert parse(first).results[PICKUP].parcels[0].source_id == parse(second).results[PICKUP].parcels[0].source_id


@pytest.mark.parametrize("change", [{"tracking_number": ""}, {"tracking_number": "***123"},
    {"tracking_number": "UNKNOWN"}, {"tracking_number": "SYNTHETIC_ORDER"},
    {"tracking_number": "", "order_sn": "", "shipping_id": 123},
    {"combine_list": [{"tracking_number": "SYNTHETIC_NESTED"}]}])
def test_bad_pickup_physical_rows_error_only_that_scope_and_preserve_receive(change):
    value = bundle(); pickup_row(value).update(change)
    result = parse(value)
    assert set(result.errors) == {PICKUP} and set(result.results) == {RECEIVE}
    assert result.errors[PICKUP].kind == "schema"


@pytest.mark.parametrize("count", [None, -1, True, "1", 2, 0, 301])
def test_pickup_bad_count_never_successful_empty(count):
    value = bundle(); value["entries"][2]["data"]["count"] = count
    result = parse(value)
    assert PICKUP in result.errors and PICKUP not in result.results


def test_exact_explicit_zero_can_be_complete_and_revoke_old_presence():
    value = bundle(); value["entries"][2]["data"] = {"count": 0, "combine_list": []}
    value["scoped_coverage"]["pickup"].update(server_count=0, rows_observed=0)
    value["ssr"][1].update(parcel_rows=0, pickup_server_count=0, pickup_code_rows=0)
    result = parse(value).results[PICKUP]
    assert result.complete and result.parcels == [] and result.current_inventory_source_ids == ()


def test_partial_empty_is_error_and_cannot_advance_scope_as_empty_success():
    value = bundle(); value["entries"][2]["data"] = {"count": 0, "combine_list": []}
    value["scoped_coverage"]["pickup"].update(complete=False, status="partial", reason="count_or_schema_unconfirmed", server_count=0, rows_observed=0)
    assert PICKUP in parse(value).errors


@pytest.mark.parametrize("field,new", [("status", "schema"), ("pickup_count_matches", False),
    ("pickup_server_count", 2), ("parcel_rows", True), ("parcel_rows", 2)])
def test_producer_complete_never_bypasses_own_ssr_shape_checks(field, new):
    value = bundle(); value["ssr"][1][field] = new
    assert PICKUP in parse(value).errors


def test_network_only_can_preserve_nonempty_partial_but_not_grant_current_inventory():
    value = bundle(); value["entries"][2].pop("page"); value["entries"][2]["source"] = "network"
    value["scoped_coverage"]["pickup"].update(complete=False, status="partial", reason="count_or_schema_unconfirmed")
    result = parse(value).results[PICKUP]
    assert result.parcels and not result.complete and result.current_inventory_source_ids == ()
    value["scoped_coverage"]["pickup"].update(complete=True, status="complete", reason="explicit_count_match")
    assert PICKUP in parse(value).errors


def test_overlapping_same_physical_observations_deduplicate_and_ssr_is_code_witness():
    value = bundle(); network = deepcopy(value["entries"][2]); network.update(source="network"); network.pop("page")
    network["data"]["combine_list"][0].pop("pick_code")
    value["entries"].append(network)
    result = parse(value).results[PICKUP]
    assert result.complete and len(result.parcels) == 1 and result.parcels[0].pickup_code == "1-2-3000"
    assert len(result.current_inventory_source_ids) == 1


def test_same_identity_natural_response_fills_only_missing_ssr_pickup_code():
    value = bundle(); pickup_row(value).pop("pick_code")
    network = deepcopy(value["entries"][2]); network.update(source="network"); network.pop("page")
    network_row = network["data"]["combine_list"][0]
    network_row.update(pick_code="NATURAL-UNIQUE-CODE", track_desc="自然响应摘要仅供合成测试",
        station={"company_name": "自然响应的另一地点别名", "address": "合成门口右侧"})
    value["entries"].append(network)
    before = deepcopy(value)
    result = parse(value).results[PICKUP]
    item = result.parcels[0]
    assert result.complete and item.pickup_code == "NATURAL-UNIQUE-CODE"
    assert item.location == "合成驿站 · 合成门口左边" and item.status == "pending"
    assert item.status_raw == "包裹已到合成驿站"
    assert item.events == [] and item.updated_at == item.collected_at == ""
    assert result.current_inventory_source_ids == (item.source_id,)
    assert value == before


@pytest.mark.parametrize("change", [{"tracking_number": "SYNTHETIC_OTHER_TRACK"},
    {"order_sn": "SYNTHETIC_OTHER_ORDER", "order_list": []}, {"shipping_name": "韵达"}])
def test_missing_ssr_code_cannot_borrow_code_from_other_physical_identity(change):
    value = bundle(); pickup_row(value).pop("pick_code")
    network = deepcopy(value["entries"][2]); network.update(source="network"); network.pop("page")
    network["data"]["combine_list"][0].update(pick_code="UNRELATED-CODE", **change)
    value["entries"].append(network)
    result = parse(value)
    assert PICKUP in result.errors and PICKUP not in result.results


def test_missing_ssr_code_does_not_choose_between_conflicting_natural_response_codes():
    value = bundle(); pickup_row(value).pop("pick_code")
    for code in ("NATURAL-FIRST", "NATURAL-CONFLICT"):
        network = deepcopy(value["entries"][2]); network.update(source="network"); network.pop("page")
        network["data"]["combine_list"][0]["pick_code"] = code
        value["entries"].append(network)
    result = parse(value)
    assert PICKUP in result.errors and PICKUP not in result.results


def test_overlapping_conflicting_pickup_codes_are_not_chosen_by_capture_order():
    value = bundle(); network = deepcopy(value["entries"][2]); network.update(source="network"); network.pop("page")
    network["data"]["combine_list"][0]["pick_code"] = "SYNTHETIC_CONFLICTING_CODE"
    value["entries"].append(network)
    assert PICKUP in parse(value).errors


def test_duplicate_waybill_with_different_order_is_not_double_inventory():
    value = bundle(); second = deepcopy(pickup_row(value)); second.update(order_sn="SYNTHETIC_OTHER_ORDER", order_list=[])
    value["entries"][2]["data"]["combine_list"].append(second)
    value["entries"][2]["data"]["count"] = 2
    value["scoped_coverage"]["pickup"].update(server_count=2, rows_observed=2)
    value["ssr"][1].update(parcel_rows=2, pickup_server_count=2)
    assert PICKUP in parse(value).errors


def test_changed_membership_between_responses_is_not_a_complete_inventory():
    value = bundle(); network = deepcopy(value["entries"][2]); network.update(source="network"); network.pop("page")
    network["data"]["combine_list"][0]["tracking_number"] = "SYNTHETIC_OTHER_TRACK"
    value["entries"].append(network)
    assert PICKUP in parse(value).errors


def test_receive_order_only_record_has_no_fabricated_waybill_or_pickup_instruction():
    value = bundle(); receive_row(value).update(tracking_number="", pick_code="DO-NOT-DISPLAY")
    result = parse(value).results[RECEIVE]
    item = result.parcels[0]
    assert item.record_kind == "order" and item.order_id == "SYNTHETIC_ORDER"
    assert item.tracking_number == item.pickup_code == "" and item.status == "unknown"
    assert not result.complete and result.current_inventory_source_ids == ()


def test_receive_without_order_or_waybill_is_scope_error_not_successful_empty():
    value = bundle(); receive_row(value).update(order_sn="", tracking_number="")
    result = parse(value)
    assert RECEIVE in result.errors and PICKUP in result.results


def test_receive_explicit_empty_still_partial_and_does_not_claim_end_of_pagination():
    value = bundle(); value["entries"][1]["data"]["track_info_list"] = []
    value["scoped_coverage"]["receive"]["rows_observed"] = 0
    value["ssr"][0]["groups"][0]["has_more"] = False
    result = parse(value).results[RECEIVE]
    assert not result.complete and result.parcels == []


@pytest.mark.parametrize("count", [0, 1, 2, 300])
def test_receive_controlled_summary_counts_this_deduplicated_first_screen_not_family(count):
    value = bundle(); original = deepcopy(receive_row(value))
    value["entries"][1]["data"]["track_info_list"] = [
        {**original, "tracking_number": f"SYNTHETIC_TRACK_{index}", "order_sn": f"SYNTHETIC_ORDER_{index}"}
        for index in range(count)]
    value["scoped_coverage"]["receive"]["rows_observed"] = count
    result = parse(value).results[RECEIVE]
    assert len(result.parcels) == count and result.warnings[0] == f"收件清单本轮{count}条（首屏，非全量）。"
    assert not result.complete


def test_receive_summary_count_is_deduplicated_and_bounded_across_observations():
    value = bundle(); observation = deepcopy(value["entries"][1]); observation.update(source="network"); observation.pop("page")
    value["entries"].append(observation); value["scoped_coverage"]["receive"]["rows_observed"] = 2
    assert parse(value).results[RECEIVE].warnings[0] == "收件清单本轮1条（首屏，非全量）。"
    original = deepcopy(receive_row(value))
    value["entries"][1]["data"]["track_info_list"] = [
        {**original, "tracking_number": f"SYNTHETIC_TRACK_{index}", "order_sn": f"SYNTHETIC_ORDER_{index}"}
        for index in range(300)]
    observation["data"]["track_info_list"] = [{**original, "tracking_number": "SYNTHETIC_OVER_BOUND"}]
    value["scoped_coverage"]["receive"]["rows_observed"] = 301
    assert RECEIVE in parse(value).errors


def test_receive_query_type_and_fields_never_turn_sending_into_receiving():
    value = bundle(); value["entries"][1]["query_type"] = 1
    assert RECEIVE in parse(value).errors
    value = bundle(); value["entries"][1]["data"] = {"mail_order_list": [receive_row(value)]}
    value["scoped_coverage"]["receive"].update(status="unobserved", rows_observed=0)
    assert RECEIVE in parse(value).errors


def test_receive_overlap_deduplicates_only_identical_rows_not_contradictory_state():
    value = bundle(); observation = deepcopy(value["entries"][1]); observation.update(source="network"); observation.pop("page")
    value["entries"].append(observation); value["scoped_coverage"]["receive"]["rows_observed"] = 2
    assert len(parse(value).results[RECEIVE].parcels) == 1
    observation["data"]["track_info_list"][0]["track_desc"] = "本人已签收"
    assert RECEIVE in parse(value).errors


def test_bound_phone_and_contact_fields_never_become_recipient_or_public_payload():
    value = bundle(); pickup_row(value).update(mobile_id="SYNTHETIC_PHONE_ID", phone="19900000001", owner="SYNTHETIC_PERSON")
    pickup_row(value)["station"]["contact_phone"] = "19900000002"
    value["credentials"] = "SYNTHETIC_SECRET"
    result = parse(value).results[PICKUP].parcels[0]
    assert result.phone == result.owner == ""
    encoded = json.dumps(asdict(result), ensure_ascii=False)
    assert "1990000000" not in encoded and "SYNTHETIC_PERSON" not in encoded and "SYNTHETIC_SECRET" not in encoded


@pytest.mark.parametrize("field,text", [("track_desc", "cookie=SYNTHETIC_PRIVATE"),
    ("package_desc", "https://example.invalid/SYNTHETIC_PRIVATE"), ("pick_code", "x" * 129)])
def test_unsafe_or_overlong_new_source_text_is_not_exposed(field, text):
    value = bundle(); pickup_row(value)[field] = text
    result = parse(value)
    assert PICKUP in result.errors and "SYNTHETIC_PRIVATE" not in result.errors[PICKUP].message


def test_subclass_keeps_existing_sync_and_authorization_methods_unchanged():
    assert PinduoduoAssistantProvider.sync is PinduoduoProvider.sync
    for name in ("start_browser", "poll_browser", "browser_frame", "confirm_browser", "finish_browser"):
        assert getattr(PinduoduoAssistantProvider, name) is getattr(PinduoduoProvider, name)


def test_source_requires_no_real_data_or_runtime_directory():
    from app.providers import pdd_assistant as module
    assert Path(module.__file__).resolve() == Path(__file__).resolve().parents[1] / "app/providers/pdd_assistant.py"
