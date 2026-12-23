"""Synthetic-only HTTP skip guard and independent JD order-ledger regression."""
from copy import deepcopy
import json

import httpx
import pytest

from app.providers.base import Parcel, ProviderError, SyncResult
from app.providers.jd import JdProvider, _skippable_business_detail
from app.storage import Store
from test_jd import MODERN_CREDENTIALS, modern_detail, modern_order, modern_provider


def response(items):
    return {"success": True, "data": {"orderList": items, "totalNum": len(items)}}


def unsupported(url, *, missing=False, number="SYNTHETIC_UNSUPPORTED"):
    item = modern_order(number, url=url)
    if missing:
        item["statusInfo"].pop("orderStateName")
    return item


@pytest.mark.parametrize("url", [
    "http://business.jd.com/order/detail?key=SYNTHETIC_PRIVATE_KEY",
    "http://business.jd.com:80/order/detail",
    "http://details.jd.com/normal/item.action?orderid=SYNTHETIC_ORDER",
    "http://details.jd.com:80/normal/item.action",
    "http://order.jd.com/center/unknown",
    "http://sub.business.jd.com/other/SYNTHETIC_PATH",
    "https://business.jd.com/order/detail",
    "https://business.jd.com:443/order/detail",
])
@pytest.mark.parametrize("missing", [False, True])
def test_official_default_http_or_unsupported_https_is_only_skipped_never_requested_or_upgraded(url, missing):
    item = unsupported(url, missing=missing)
    original = deepcopy(item)
    provider, calls = modern_provider([response([item, modern_order()])])
    result = provider.sync(MODERN_CREDENTIALS)
    assert not result.complete and len(calls) == 3 and len(result.parcels) == 2
    ledger = next(parcel for parcel in result.parcels if parcel.record_kind == "order")
    physical = next(parcel for parcel in result.parcels if parcel.record_kind == "parcel")
    assert ledger.source_id == "order:unread-detail:" + item["orderId"]
    assert ledger.order_id == item["orderId"] and ledger.title == "合成测试实物商品"
    assert ledger.status == "unknown" and not ledger.tracking_number and not ledger.pickup_code
    assert not ledger.events and not ledger.updated_at and not ledger.collected_at
    assert physical.order_id == "SYNTHETIC_MODERN_A" and physical.status == "pending"
    assert all(request.url.scheme == "https" for request in calls)
    actual_details = [request for request in calls if request.url.host == "details.jd.com"]
    assert len(actual_details) == 1 and actual_details[0].url.params["orderid"] == "SYNTHETIC_MODERN_A"
    assert all(request.url.host != "business.jd.com" for request in calls)
    assert all(request.url.host != "passport.jd.com" for request in calls)
    assert item == original and _skippable_business_detail(url)
    warnings = "；".join(result.warnings)
    assert "无需因此重新登录" in warnings and "旧记录已保留" in warnings
    assert "SYNTHETIC_PRIVATE_KEY" not in warnings and url not in warnings


@pytest.mark.parametrize("url", [
    "http://business.jd.com:443/order/detail", "http://business.jd.com:8080/order/detail",
    "https://business.jd.com:80/order/detail", "https://business.jd.com:444/order/detail",
    "http://user:password@business.jd.com/order/detail", "http://user@business.jd.com/order/detail",
    "http://business.jd.com.attacker.invalid/order/detail", "http://jd.com.attacker.invalid/order/detail",
    "http://attacker.invalid/order/detail", "http://business.jd.com/order\\detail",
    "http://business.jd.com/order/\tSYNTHETIC", "http://business.jd.com/order/%0Adetail",
    "http://business.jd.com/order/%5Cdetail", "http://business.jd.com/order/cancel.action",
    "http://business.jd.com/order/confirm", "http://business.jd.com/order/receipt.action",
    "http://business.jd.com/order/%63ancel.action", "http://business.jd.com/order/%2563ancel.action",
    "http://business.jd.com/order/%252563ancel.action", "http://business.jd.com/order/%25252563ancel.action",
    "http://business.jd.com/order/delete.action", "http://business.jd.com/order/refund.action",
    "http://business.jd.com/oauth/authorize", "http://passport.jd.com/new/login.aspx",
    "http://passport.jd.com/unknown", "http://sso.jd.com/unknown",
    "https://business.jd.com/order/cancel.action", "https://business.jd.com/order/%63ancel.action",
    "http://[SYNTHETIC_MALFORMED", "ftp://business.jd.com/order/detail",
])
def test_unsafe_links_remain_hard_schema_failure_with_no_target_calls(url):
    provider, calls = modern_provider([response([unsupported(url, missing=True)])])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == "schema" and len(calls) == 1
    assert not _skippable_business_detail(url)
    assert calls[0].url.host == "api.m.jd.com"


@pytest.mark.parametrize("scheme", ["http", "https"])
@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("old_id_kind", ["same", "split"])
def test_store_keeps_old_physical_source_byte_for_byte_and_new_order_visible(tmp_path, scheme, missing, old_id_kind):
    item = unsupported(scheme + "://business.jd.com/order/detail", missing=missing)
    provider, calls = modern_provider([response([item])])
    result = provider.sync(MODERN_CREDENTIALS)
    assert not result.complete and len(result.parcels) == 1 and len(calls) == 1
    store = Store(tmp_path)
    try:
        aid = store.add_account("jd", "合成测试账号")["id"]
        source_id = item["orderId"] if old_id_kind == "same" else item["orderId"] + ":package:SYNTHETIC_OLD_WAYBILL"
        old = Parcel(source_id, tracking_number="SYNTHETIC_OLD_WAYBILL", carrier="中通",
                     status="pending", pickup_code="4-2-4567", updated_at="2026-10-21 10:00:00",
                     order_id=item["orderId"], events=[{"time": "2026-10-21 10:00:00", "text": "合成测试：驿站待取"}])
        store.success(aid, SyncResult([old]))
        before = store.query("SELECT * FROM source_parcels WHERE account_id=? AND source_id=?", (aid, source_id))[0]
        store.success(aid, result)
        after = store.query("SELECT * FROM source_parcels WHERE account_id=? AND source_id=?", (aid, source_id))[0]
        assert after == before
        physical = store.parcels()
        assert len(physical) == 1 and physical[0]["status"] == "pending"
        assert physical[0]["pickup_code"] == old.pickup_code and physical[0]["updated_at"] == old.updated_at
        assert not physical[0]["absent"] and not physical[0]["manual_collected"]
        orders = store.orders()
        assert len(orders) == 1 and orders[0]["order_id"] == item["orderId"]
        assert orders[0]["status"] == "unknown" and orders[0]["title"] == "合成测试实物商品"
        assert not orders[0]["tracking_number"] and not orders[0]["pickup_code"]
        assert not orders[0]["updated_at"] and not orders[0]["collected_at"] and not orders[0]["events"]
        assert store.account(aid)["status"] == "partial"
    finally:
        store.db.close()


@pytest.mark.parametrize("missing", [False, True])
def test_new_order_without_history_is_visible_in_order_ledger(missing, tmp_path):
    item = unsupported("http://business.jd.com/order/detail", missing=missing)
    provider, calls = modern_provider([response([item])])
    result = provider.sync(MODERN_CREDENTIALS)
    store = Store(tmp_path)
    try:
        aid = store.add_account("jd", "合成测试账号")["id"]
        store.success(aid, result)
        assert not result.complete and len(calls) == 1 and store.parcels() == []
        assert len(store.orders()) == 1 and store.orders()[0]["order_id"] == item["orderId"]
        assert store.orders()[0]["title"] == "合成测试实物商品"
    finally:
        store.db.close()


@pytest.mark.parametrize("url", ["http://m-xnzy.jd.com/SYNTHETIC_SERVICE",
                                 "http://m-xnzy.jd.com:80/SYNTHETIC_SERVICE",
                                 "http://business.jd.com/order/detail"])
@pytest.mark.parametrize("status", ["待发货", "等待出库", "已完成"])
def test_http_skip_precedes_virtual_and_warehouse_shortcuts(url, status):
    item = unsupported(url)
    item["statusInfo"]["orderStateName"] = status
    provider, calls = modern_provider([response([item])])
    result = provider.sync(MODERN_CREDENTIALS)
    assert len(calls) == 1 and not result.complete and len(result.parcels) == 1
    ledger = result.parcels[0]
    assert ledger.record_kind == "order" and ledger.status == "unknown"
    assert not ledger.tracking_number and ledger.order_id == item["orderId"]


@pytest.mark.parametrize("url", ["http://m-xnzy.jd.com:81/SYNTHETIC_SERVICE",
                                 "http://user:password@m-xnzy.jd.com/SYNTHETIC_SERVICE",
                                 "http://m-xnzy.jd.com/order/cancel.action",
                                 "https://m-xnzy.jd.com:444/SYNTHETIC_SERVICE",
                                 "https://user:password@m-xnzy.jd.com/SYNTHETIC_SERVICE",
                                 "https://m-xnzy.jd.com/order/cancel.action"])
def test_virtual_shortcut_cannot_bypass_nondefault_userinfo_or_mutation_hard_failure(url):
    provider, calls = modern_provider([response([unsupported(url)])])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == "schema" and len(calls) == 1


@pytest.mark.parametrize("status,kind", [(401, "auth"), (403, "verification"), (429, "rate_limit"), (500, "network")])
@pytest.mark.parametrize("missing", [False, True])
def test_supported_real_details_auth_rate_and_network_failures_are_not_swallowed(status, kind, missing):
    calls = []
    item = unsupported("https://details.jd.com/normal/item.action?orderid=SYNTHETIC_SUPPORTED", missing=missing)
    def handle(request):
        calls.append(request)
        if request.url.host == "api.m.jd.com":
            return httpx.Response(200, json=response([item]))
        assert request.url.host == "details.jd.com" and request.url.scheme == "https"
        return httpx.Response(status, text="SYNTHETIC_PRIVATE_PLATFORM_RESPONSE")
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == kind and len(calls) == 2
    assert "SYNTHETIC_PRIVATE" not in raised.value.message


@pytest.mark.parametrize("url", [
    "http://business.jd.com/order/detail", "http://business.jd.com:80/order/detail",
    "http://details.jd.com/normal/item.action", "https://business.jd.com/order/detail",
    "https://details.jd.com:444/normal/item.action",
    "https://user:password@details.jd.com/normal/item.action",
])
def test_skip_eligibility_never_grants_permission_for_an_actual_get(url):
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(200, text="SYNTHETIC_UNEXPECTED_GET")
    provider = JdProvider(request_interval=0)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ProviderError) as raised:
            provider._html(client, url)
    assert raised.value.kind == "schema" and calls == []
