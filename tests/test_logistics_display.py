"""Synthetic navigation safety cases; no household accounts or real waybills."""
from copy import deepcopy
import json

import pytest

from app.logistics_display import build_logistics_display, public_logistics_display
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.storage import Store


def source(**values):
    return {"provider": "cainiao", "status": "in_transit", "status_raw": "TRANSPORT",
            "tracking_number": "SYNTHETIC-WAYBILL-1", "pickup_code": "",
            "query_suspended": False, "events": [{"text": "合成运输事件"}], **values}


def parcel(**values):
    return {"status": "in_transit", "tracking_number": "SYNTHETIC-WAYBILL-1",
            "manual_collected": False, "query_suspended": False, "pickup_code": "",
            "pickup_action": {"kind": "none"}, **values}


def kind(record=None, rows=None):
    return build_logistics_display(parcel() if record is None else record,
                                   [source()] if rows is None else rows)["kind"]


@pytest.mark.parametrize("status", ["pending", "collected", "unknown", "exception"])
@pytest.mark.parametrize("paused", [True, False])
def test_non_transit_and_current_stock_never_routed_to_old_records(status, paused):
    record = parcel(status=status, query_suspended=paused, updated_at="2001-01-01", pickup_code="SYNTHETIC-CODE")
    assert kind(record, [source(status=status, query_suspended=paused)]) == "none"


@pytest.mark.parametrize("stamp", ["2000-01-01", "2026-02-03", "2099-01-01", "", None])
def test_active_in_transit_has_no_age_cutoff(stamp):
    record, rows = parcel(updated_at=stamp), [source(updated_at=stamp)]
    before = deepcopy((record, rows))
    assert kind(record, rows) == "current"
    assert (record, rows) == before


def test_stopped_cache_keeps_original_status_payload_and_can_return_to_current():
    record, rows = parcel(query_suspended=True), [source(query_suspended=True)]
    before = deepcopy((record, rows))
    assert kind(record, rows) == "history"
    assert "不表示已送达或已取走" in build_logistics_display(record, rows)["reason"]
    assert (record, rows) == before
    rows.append(source(query_suspended=False))
    assert kind(record, rows) == "current"


@pytest.mark.parametrize("change", [
    {"pickup_code": "SYNTHETIC-CODE"}, {"pickup_attention": {"kind": "retained"}},
    {"pickup_action": {"kind": "ready"}}, {"pickup_action": {"kind": "code_missing"}},
    {"pickup_action": {"kind": "review"}},
])
def test_pickup_instructions_or_conflicts_override_cache_cleanup(change):
    assert kind(parcel(query_suspended=True, **change), [source(query_suspended=True)]) == "current"


@pytest.mark.parametrize("row", [source(status="pending", query_suspended=True),
                                    source(pickup_code="SYNTHETIC-CODE", query_suspended=True),
                                    source(query_suspended="true"), {}, None])
def test_malformed_or_pending_sibling_does_not_hide_behind_history(row):
    assert kind(parcel(query_suspended=True), [source(query_suspended=True), row]) == "current"


def create_source(**values):
    return source(tracking_number="", status_raw="CREATE", events=[{"description": "商品已经下单"}], **values)


def test_only_typed_cainiao_create_moves_to_order_navigation():
    record, rows = parcel(tracking_number=""), [create_source()]
    before = deepcopy((record, rows))
    assert kind(record, rows) == "order"
    assert (record, rows) == before
    rows.append(source(tracking_number="", events=[{"text": "快递员已揽收"}]))
    assert kind(record, rows) == "current"


@pytest.mark.parametrize("values", [
    {"provider": "pdd"}, {"provider": "jd"}, {"status_raw": "TRANSPORT"},
    {"status_raw": "商品已经下单"}, {"tracking_number": "UNKNOWN"},
    {"tracking_number": "SYNTHETIC-WAYBILL-1"}, {"events": []},
    {"events": [{"text": "商品已经下单", "description": "快递员已揽收"}]},
    {"events": [{"text": "商品已经下单", "stage": "派件中"}]},
    {"events": [{"text": "合成快递已暂存，请领取"}]},
])
def test_no_waybill_or_order_text_alone_is_not_an_order_reclassification(values):
    row = create_source()
    row.update(values)
    assert kind(parcel(tracking_number=""), [row]) == "current"


@pytest.mark.parametrize("value", [None, [], {}, {"kind": "history"},
    {"kind": "history", "label": "x", "reason": 1},
    {"kind": "history", "label": "x" * 81, "reason": "x"},
    {"kind": "history", "label": "x", "reason": "x" * 241},
    {"kind": "unexpected", "label": "x", "reason": "x"}])
def test_public_field_rejects_malformed_values(value):
    assert public_logistics_display(value, "in_transit") is None


def test_public_field_is_fixed_text_and_whitelisted_no_private_payload_copy():
    value = {"kind": "history", "label": "SYNTHETIC-SECRET", "reason": "SYNTHETIC-SECRET",
             "cookie": "SYNTHETIC-SECRET"}
    projected = public_logistics_display(value, "in_transit")
    assert set(projected) == {"kind", "label", "reason"}
    assert "SYNTHETIC-SECRET" not in json.dumps(projected)
    assert public_logistics_display(value, "pending")["kind"] == "none"


def test_store_mobile_roundtrip_does_not_rewrite_source_or_manual_state(tmp_path):
    store = Store(tmp_path)
    try:
        aid = store.add_account("cainiao", "合成查询账号")["id"]
        store.save_credentials(aid, {"test": "SYNTHETIC-SECRET"})
        store.success(aid, SyncResult([Parcel("SYNTHETIC-SOURCE", status="in_transit", status_raw="CREATE",
            events=[{"time": "2026-02-01 08:00:00", "description": "商品已经下单"}])]))
        before = store.query("SELECT payload,seen_at,absent FROM source_parcels")
        changes = store.db.total_changes
        first = store.parcels()[0]
        assert first["logistics_display"]["kind"] == "order"
        assert first["status"] == "in_transit" and not first["manual_collected"]
        mobile = build_mobile_feed({"parcels": [first], "accounts": store.accounts(), "phones": []})
        assert mobile["parcels"][0]["logistics_display"] == first["logistics_display"]
        assert "SYNTHETIC-SECRET" not in json.dumps(mobile)
        assert store.parcels() == [first]
        assert store.query("SELECT payload,seen_at,absent FROM source_parcels") == before
        assert store.db.total_changes == changes
    finally:
        store.db.close()
