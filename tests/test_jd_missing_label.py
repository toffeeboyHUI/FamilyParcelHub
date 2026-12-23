"""Synthetic fixtures for the narrowly observed missing-label PC order shape."""
from copy import deepcopy
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.providers.base import Parcel, ProviderError, SyncResult
from app.providers.jd import JdProvider, _active_orders_first, _modern_order
from app.storage import Store
from test_jd import MODERN_CREDENTIALS, modern_detail, modern_order, modern_provider


def unlabeled(*, code=15, number="SYNTHETIC_UNLABELED_ORDER"):
    item = modern_order(number)
    item["statusInfo"] = {"orderState": code}
    return item


def page(items):
    return {"success": True, "data": {"orderList": items, "totalNum": len(items)}}


def test_observed_missing_label_preserves_unknown_name_and_opaque_native_code():
    item = unlabeled(code=987)
    original = deepcopy(item)
    normalized = _modern_order(item)
    assert normalized["stateInfo"] == {"stateName": "", "stateCode": 987}
    assert normalized["progressInfo"] == {"content": "", "tip": ""}
    assert normalized["productList"] == [{"title": "合成测试实物商品"}]
    assert normalized["_state_label_missing"] is True and item == original
    assert "已签收" not in repr(normalized) and "待取件" not in repr(normalized)


def test_existing_named_state_stays_unchanged_and_unmarked():
    normalized = _modern_order(modern_order(status="已完成"))
    assert normalized["stateInfo"] == {"stateName": "已完成", "stateCode": 15}
    assert normalized["progressInfo"]["content"] == "已完成"
    assert "_state_label_missing" not in normalized


@pytest.mark.parametrize("label", [None, "", "   "])
def test_present_null_empty_blank_labels_remain_schema_failure(label):
    item = unlabeled()
    item["statusInfo"]["orderStateName"] = label
    provider, calls = modern_provider([page([item])])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == "schema" and len(calls) == 1


@pytest.mark.parametrize("code", [None, True, False, "15", 15.0, 1.5, float("nan"), {}, []])
def test_missing_label_does_not_accept_unverified_native_code_shapes(code):
    with pytest.raises(ProviderError) as raised:
        _modern_order(unlabeled(code=code))
    assert raised.value.kind == "schema"


@pytest.mark.parametrize("wares", [None, [], {}, [None], [{}], [{"name": None}],
                                   [{"name": ""}], [{"name": " "}], [{"name": 123}],
                                   [{"name": "合成商品"}, {}]])
def test_missing_label_requires_all_real_goods_names(wares):
    item = unlabeled()
    item["wareList"] = wares
    with pytest.raises(ProviderError) as raised:
        _modern_order(item)
    assert raised.value.kind == "schema"


@pytest.mark.parametrize("order_id", [None, "", "  ", 123, True, {}, []])
def test_missing_label_never_invents_a_real_order_identifier(order_id):
    item = unlabeled()
    item["orderId"] = order_id
    with pytest.raises(ProviderError) as raised:
        _modern_order(item)
    assert raised.value.kind == "schema"


def test_unknown_label_is_read_early_without_filtering_completed_or_cancelled():
    completed = _modern_order(modern_order("SYNTHETIC_COMPLETED", status="已完成"))
    unknown = _modern_order(unlabeled())
    active = _modern_order(modern_order("SYNTHETIC_ACTIVE", status="待收货"))
    cancelled = _modern_order(modern_order("SYNTHETIC_CANCELLED", status="已取消"))
    ordered = _active_orders_first({str(i): item for i, item in enumerate([completed, unknown, active, cancelled])})
    assert ordered == [unknown, active, completed, cancelled]
    assert unknown["stateInfo"]["stateName"] == ""


@pytest.mark.parametrize("native_code", [0, 15, 999])
@pytest.mark.parametrize("text,label,expected", [
    ("合成测试：暂存驿站，请凭取件码 1-2-345 领取", "待取件", "pending"),
    ("合成测试：快递员正在派送", "派送中", "in_transit"),
    ("合成测试：收件人已从柜中取走", "已取走", "collected"),
    ("合成测试：已送达收件人本人", "已签收", "collected"),
])
def test_opaque_list_code_never_overrides_actual_carrier_timeline(native_code, text, label, expected):
    trace = modern_detail(text=text)
    event = trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"][0]
    event["StatusName"] = label
    provider, calls = modern_provider([page([unlabeled(code=native_code)])], trace)
    result = provider.sync(MODERN_CREDENTIALS)
    parcel = result.parcels[0]
    assert result.complete and len(calls) == 3
    assert parcel.status == expected
    assert parcel.tracking_number == "SYNTHETIC_JT_001"
    assert parcel.updated_at == "2026-10-21 10:00:00"
    assert bool(parcel.collected_at) is (expected == "collected")
    assert bool(parcel.pickup_code) is (expected == "pending")
    assert sum("未按数字猜测" in warning for warning in result.warnings) == 1


@pytest.mark.parametrize("native_code", [0, 15, 999])
def test_no_physical_package_is_partial_with_independent_real_order_ledger(native_code):
    provider, calls = modern_provider([page([unlabeled(code=native_code)])], {"multiPackageTrackInfoList": []})
    result = provider.sync(MODERN_CREDENTIALS)
    assert len(calls) == 3 and not result.complete and len(result.parcels) == 1
    ledger = result.parcels[0]
    assert ledger.record_kind == "order" and ledger.status == "unknown"
    assert ledger.order_id == "SYNTHETIC_UNLABELED_ORDER"
    assert ledger.source_id == "order:missing-state:SYNTHETIC_UNLABELED_ORDER"
    assert ledger.title == "合成测试实物商品"
    assert not ledger.tracking_number and not ledger.pickup_code and not ledger.collected_at
    assert not ledger.updated_at and not ledger.events
    assert "旧包裹与取件码已保留" in result.warnings[0]
    assert "无需因此重新登录" in result.warnings[0]


@pytest.mark.parametrize("tracking", ["SYNTHETIC_UNLABELED_ORDER", "1234", "   ",
                                      "https://evil.example/SYNTHETIC", "SYNTHETIC_" * 10])
def test_unverified_waybill_does_not_escape_missing_label_preservation(tracking):
    provider, calls = modern_provider([page([unlabeled()])], modern_detail(tracking=tracking))
    result = provider.sync(MODERN_CREDENTIALS)
    assert len(calls) == 3 and not result.complete and len(result.parcels) == 1
    assert result.parcels[0].record_kind == "order" and result.parcels[0].status == "unknown"
    assert not result.parcels[0].tracking_number and not result.parcels[0].events
    assert "旧包裹与取件码已保留" in result.warnings[0]


@pytest.mark.parametrize("source_variant", ["same", "split"])
@pytest.mark.parametrize("detail_variant", ["empty_packages", "no_link", "empty_tracking", "virtual_business"])
def test_store_preserves_previous_pending_waybill_code_and_time_for_unresolved_missing_label(
        tmp_path, source_variant, detail_variant):
    item = unlabeled()
    trace = {"multiPackageTrackInfoList": []}
    if detail_variant == "no_link":
        item["itemDetail"] = {}
    elif detail_variant == "empty_tracking":
        trace = modern_detail(tracking="")
    elif detail_variant == "virtual_business":
        item["itemDetail"]["itemUrl"] = "https://m-xnzy.jd.com/SYNTHETIC_SERVICE"
    provider, calls = modern_provider([page([item])], trace)
    result = provider.sync(MODERN_CREDENTIALS)
    assert result.complete is False and len(result.parcels) == 1
    assert result.parcels[0].record_kind == "order"
    assert len(calls) == (1 if detail_variant in {"no_link", "virtual_business"} else 3)
    store = Store(tmp_path)
    try:
        account = store.add_account("jd", "合成测试账号")["id"]
        store.save_credentials(account, MODERN_CREDENTIALS)
        order_id = item["orderId"]
        old_source_id = order_id if source_variant == "same" else order_id + ":package:SYNTHETIC_OLD_WAYBILL"
        old = Parcel(old_source_id, tracking_number="SYNTHETIC_OLD_WAYBILL", carrier="极兔速递",
                     status="pending", pickup_code="5-1-4567", updated_at="2026-10-20 15:00:00",
                     status_raw="合成测试：暂存驿站待取件", order_id=order_id,
                     events=[{"time": "2026-10-20 15:00:00", "text": "合成测试：暂存驿站待取件"}])
        store.success(account, SyncResult([old]))
        before = store.query("SELECT payload,seen_at,absent,superseded FROM source_parcels WHERE account_id=? AND source_id=?",
                             (account, old_source_id))[0]
        assert store.success(account, result)
        after = store.query("SELECT payload,seen_at,absent,superseded FROM source_parcels WHERE account_id=? AND source_id=?",
                            (account, old_source_id))[0]
        assert after == before and not after["absent"] and not after["superseded"]
        records = store.parcels()
        assert len(records) == 1
        parcel = records[0]
        assert parcel["status"] == "pending" and not parcel["absent"] and not parcel["manual_collected"]
        assert parcel["tracking_number"] == "SYNTHETIC_OLD_WAYBILL"
        assert parcel["pickup_code"] == "5-1-4567" and parcel["updated_at"] == "2026-10-20 15:00:00"
        assert not parcel["collected_at"]
        orders = store.orders()
        assert len(orders) == 1 and orders[0]["record_kind"] == "order"
        assert orders[0]["order_id"] == order_id and orders[0]["status"] == "unknown"
        assert orders[0]["title"] == "合成测试实物商品"
        assert not orders[0]["absent"] and not orders[0]["tracking_number"]
        assert not orders[0]["pickup_code"] and not orders[0]["updated_at"] and not orders[0]["collected_at"]
        assert not orders[0]["events"]
        assert store.account(account)["status"] == "partial"
        assert "无需因此重新登录" in store.account(account)["message"]
    finally:
        store.db.close()


@pytest.mark.parametrize("detail_variant", ["empty_packages", "no_link", "empty_tracking", "virtual_business"])
def test_new_order_without_previous_history_is_visible_only_in_order_ledger(tmp_path, detail_variant):
    item = unlabeled()
    trace = {"multiPackageTrackInfoList": []}
    if detail_variant == "no_link":
        item["itemDetail"] = {}
    elif detail_variant == "empty_tracking":
        trace = modern_detail(tracking="")
    elif detail_variant == "virtual_business":
        item["itemDetail"]["itemUrl"] = "https://m-xnzy.jd.com/SYNTHETIC_SERVICE"
    provider, _ = modern_provider([page([item])], trace)
    result = provider.sync(MODERN_CREDENTIALS)
    store = Store(tmp_path)
    try:
        account = store.add_account("jd", "合成测试账号")["id"]
        store.success(account, result)
        assert not result.complete and store.parcels() == []
        orders = store.orders()
        assert len(orders) == 1
        ledger = orders[0]
        assert ledger["record_kind"] == "order" and ledger["order_id"] == item["orderId"]
        assert ledger["title"] == "合成测试实物商品" and ledger["status"] == "unknown"
        assert not ledger["absent"] and not ledger["tracking_number"] and not ledger["pickup_code"]
        assert not ledger["updated_at"] and not ledger["collected_at"] and not ledger["events"]
        if detail_variant == "empty_tracking":
            # Only real order-workflow nodes survive; carrier events without
            # a valid waybill are not promoted into this order ledger.
            assert len(ledger["order_events"]) == 2
            assert all(event["text"].startswith("合成测试") for event in ledger["order_events"])
    finally:
        store.db.close()


def test_mixed_response_updates_proven_physical_collection_and_preserves_unresolved_old_shipment(tmp_path):
    unresolved = unlabeled()
    resolved = unlabeled(number="SYNTHETIC_PROVEN_ORDER")
    provider, calls = modern_provider([page([unresolved, resolved])])
    transport = provider.transport
    def handle(request):
        if request.url.params.get("functionId") == "pcdetail_traceMultiPackage":
            # Record the same mock request path, then choose a synthetic
            # per-order response. No network request is performed.
            transport.handle_request(request)
            order_id = json.loads(request.url.params["body"])["orderId"]
            if order_id == unresolved["orderId"]:
                return httpx.Response(200, json={"multiPackageTrackInfoList": []})
            trace = modern_detail(tracking="SYNTHETIC_PROVEN_WAYBILL", text="合成测试：收件人已从柜中取走")
            trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"][0]["StatusName"] = "已取走"
            return httpx.Response(200, json=trace)
        return transport.handle_request(request)
    provider.transport = httpx.MockTransport(handle)
    result = provider.sync(MODERN_CREDENTIALS)
    assert not result.complete and len(result.parcels) == 2
    physical = next(parcel for parcel in result.parcels if parcel.record_kind == "parcel")
    ledger = next(parcel for parcel in result.parcels if parcel.record_kind == "order")
    assert physical.order_id == resolved["orderId"] and physical.status == "collected"
    assert ledger.order_id == unresolved["orderId"] and ledger.status == "unknown"
    store = Store(tmp_path)
    try:
        account = store.add_account("jd", "合成测试账号")["id"]
        old = [Parcel(item["orderId"], tracking_number=tracking, carrier="极兔速递", status="pending",
                      pickup_code="1-2-345", updated_at="2026-10-20 15:00:00", order_id=item["orderId"])
               for item, tracking in [(unresolved, "SYNTHETIC_OLD_WAYBILL"), (resolved, "SYNTHETIC_PROVEN_WAYBILL")]]
        store.success(account, SyncResult(old))
        store.success(account, result)
        records = {row["tracking_number"]: row for row in store.parcels()}
        assert records["SYNTHETIC_OLD_WAYBILL"]["status"] == "pending"
        assert records["SYNTHETIC_OLD_WAYBILL"]["pickup_code"] == "1-2-345"
        assert not records["SYNTHETIC_OLD_WAYBILL"]["absent"]
        assert records["SYNTHETIC_PROVEN_WAYBILL"]["status"] == "collected"
        assert records["SYNTHETIC_PROVEN_WAYBILL"]["collected_at"] == "2026-10-21 10:00:00"
        assert len(store.orders()) == 1 and store.orders()[0]["order_id"] == unresolved["orderId"]
    finally:
        store.db.close()


def test_later_complete_physical_response_retires_ledger_without_duplicate_order(tmp_path):
    item = unlabeled()
    pending_provider, _ = modern_provider([page([item])], {"multiPackageTrackInfoList": []})
    real_provider, _ = modern_provider([page([item])], modern_detail())
    first = pending_provider.sync(MODERN_CREDENTIALS)
    later = real_provider.sync(MODERN_CREDENTIALS)
    assert not first.complete and later.complete
    store = Store(tmp_path)
    try:
        account = store.add_account("jd", "合成测试账号")["id"]
        store.success(account, first)
        assert len(store.orders()) == 1 and store.parcels() == []
        store.success(account, later)
        assert store.orders() == [] and len(store.parcels()) == 1
        assert store.parcels()[0]["status"] == "pending" and not store.parcels()[0]["absent"]
        old = store.query("SELECT superseded FROM source_parcels WHERE account_id=? AND source_id=?",
                          (account, "order:missing-state:" + item["orderId"]))[0]
        assert old["superseded"] == 1
    finally:
        store.db.close()


def test_twenty_rows_continue_after_missing_label_in_first_row_and_read_every_real_detail():
    items = [unlabeled()] + [modern_order("SYNTHETIC_ORDER_" + str(i), status="已完成") for i in range(1, 20)]
    requests = []
    def handle(request):
        requests.append(request)
        if request.url.host == "details.jd.com":
            hidden = ''.join('<input type="hidden" id="' + key + '" value="SYNTHETIC_VALUE">'
                             for key in ("orderStatus", "orderType", "orderStoreId", "pickDate"))
            return httpx.Response(200, text=hidden)
        function = request.url.params["functionId"]
        if function == "pcorder_center_list":
            assert json.loads(parse_qs(request.content.decode())["body"][0])["page"] == 1
            return httpx.Response(200, json=page(items))
        assert function == "pcdetail_traceMultiPackage"
        order_id = json.loads(request.url.params["body"])["orderId"]
        return httpx.Response(200, json=modern_detail(tracking="SYNTHETIC_TRACK_" + order_id,
                                                    text="合成测试：暂存驿站，待领取"))
    result = JdProvider(transport=httpx.MockTransport(handle), request_interval=0).sync(MODERN_CREDENTIALS)
    assert result.complete and len(result.parcels) == 20 and len(requests) == 41
    assert {parcel.order_id for parcel in result.parcels} == {item["orderId"] for item in items}
    assert all(parcel.status == "pending" and parcel.record_kind == "parcel" for parcel in result.parcels)
    assert all(parcel.tracking_number != parcel.order_id for parcel in result.parcels)
    assert all(request.url.host != "passport.jd.com" for request in requests)


@pytest.mark.parametrize("trace,kind", [({}, "schema"), ({"code": 13}, "auth"), ({"code": 429}, "rate_limit")])
def test_missing_list_label_does_not_turn_failed_details_into_success(trace, kind):
    provider, calls = modern_provider([page([unlabeled()])], trace)
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == kind and len(calls) == 3


def test_missing_label_external_link_stays_unfetched_in_order_ledger():
    item = unlabeled()
    item["itemDetail"]["itemUrl"] = "https://evil.example/SYNTHETIC_PATH"
    provider, calls = modern_provider([page([item])])
    result = provider.sync(MODERN_CREDENTIALS)
    assert not result.complete and len(calls) == 1
    assert result.parcels and all(p.record_kind == "order" and not p.tracking_number and not p.pickup_code for p in result.parcels)
    assert all(request.url.host != "evil.example" for request in calls)
