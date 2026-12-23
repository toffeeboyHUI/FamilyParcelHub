"""Synthetic bidirectional status and lifecycle checks; no live identifiers."""
import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store, merge_source_events

T1, T2 = "2026-10-20 10:00:00", "2026-10-20 11:00:00"


@pytest.fixture
def hub(tmp_path):
    store = Store(tmp_path)
    yield store
    store.db.close()


def put(hub, provider, status, text, when, *, absent=False, seen="2026-10-24T00:00:00Z", code="SYNTHETIC-CODE"):
    aid = hub.add_account(provider, "合成查询账号")["id"]
    p = Parcel("SYNTHETIC_SOURCE", tracking_number="SYNTHETIC_FULL_WAYBILL", carrier="中通", status=status,
               pickup_code=code, location="合成取件点", status_raw=text, updated_at=when,
               collected_at=when if status == "collected" else "",
               events=[{"time": when, "text": text}])
    hub.success(aid, SyncResult([p]))
    hub.write("UPDATE source_parcels SET absent=?,seen_at=? WHERE account_id=?", (int(absent), seen, aid))
    return aid


@pytest.mark.parametrize("provider", ["cainiao", "jd"])
@pytest.mark.parametrize("text,expected", [
    ("合成：快递员已取走快件，继续派送", "in_transit"),
    ("合成：配送员已领取快件", "in_transit"),
    ("合成：尚未完成取件", "unknown"),
    ("合成：驿站暂存，请领取", "pending"),
])
def test_cached_false_completion_is_repaired_without_manual_mark_or_payload_rewrite(hub, provider, text, expected):
    aid = put(hub, provider, "collected", text, T1)
    before = dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0])
    result = hub.parcels()[0]
    assert result["status"] == expected and not result["collected_at"] and not result["manual_collected"]
    assert dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0]) == before


@pytest.mark.parametrize("absent", [False, True])
def test_explicit_station_waiting_without_code_is_visible_with_original_date(hub, absent):
    put(hub, "cainiao", "unknown", "合成：【代收点】您的快件已投递，收件人凭取件码在【合成驿站】领取", T1,
        code="", absent=absent)
    row = hub.parcels()[0]
    assert row["status"] == "pending" and not row["pickup_code"] and row["updated_at"] == T1
    assert row["absent"] == absent and not row["manual_collected"]


@pytest.mark.parametrize("waiting_provider", ["cainiao", "fengchao"])
@pytest.mark.parametrize("signed_polled_last", [False, True])
def test_generic_receipt_cannot_hide_current_explicit_pickup_inventory(hub, waiting_provider, signed_polled_last):
    put(hub, waiting_provider, "pending", "合成：驿站待取件", T1,
        seen="2026-10-24T00:00:00Z" if signed_polled_last else "2026-10-24T01:00:00Z")
    put(hub, "pdd", "collected", "合成：包裹已签收", T2,
        seen="2026-10-24T01:00:00Z" if signed_polled_last else "2026-10-24T00:00:00Z")
    row = hub.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == "SYNTHETIC-CODE"
    assert row["status_conflict"] and not row["collected_at"]


@pytest.mark.parametrize("provider", ["cainiao", "fengchao", "pdd"])
def test_newer_explicit_recipient_withdrawal_supersedes_older_waiting(hub, provider):
    put(hub, provider, "pending", "合成：驿站待取件", T1)
    put(hub, "jd", "collected", "合成：您的快件已取走", T2)
    row = hub.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == T2 and not row["pickup_code"]
    assert not row["manual_collected"] and row["completion_origin"] == "recipient_withdrawal"


@pytest.mark.parametrize("waiting_time", ["", T2])
@pytest.mark.parametrize("collected_polled_last", [False, True])
def test_missing_or_equal_event_time_does_not_use_poll_order_to_hide_pending(hub, waiting_time, collected_polled_last):
    put(hub, "pdd", "pending", "合成：驿站待取件", waiting_time,
        seen="2026-10-24T00:00:00Z" if collected_polled_last else "2026-10-24T01:00:00Z")
    put(hub, "jd", "collected", "合成：您的快件已取走", T2,
        seen="2026-10-24T01:00:00Z" if collected_polled_last else "2026-10-24T00:00:00Z")
    row = hub.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == "SYNTHETIC-CODE"
    assert row["status_conflict"] and not row["collected_at"]


def test_absent_completion_cannot_hide_current_undated_waiting(hub):
    put(hub, "cainiao", "collected", "合成：您的快件已取走", T2, absent=True)
    put(hub, "pdd", "pending", "合成：驿站待取件", "")
    assert hub.parcels()[0]["status"] == "pending"


def test_scoped_historical_nodes_preserve_timeline_without_poisoning_current_evidence():
    common = dict(provider="fengchao", account_id="SYNTHETIC_A", source_id="SYNTHETIC_SOURCE", account_label="合成来源")
    event = dict(time=T2, text="合成：已取件", state_scope="unmatched_lifecycle")
    scoped = merge_source_events([{**common, "events": [event]}])
    assert scoped[0]["state_scope"] == "unmatched_lifecycle"
    valid = {key: value for key, value in event.items() if key != "state_scope"}
    merged = merge_source_events([{**common, "events": [event]}, {**common, "account_id": "SYNTHETIC_B", "events": [valid]}])
    assert len(merged) == 1 and "state_scope" not in merged[0]


def test_cn_carrier_pickup_scope_survives_cached_and_merged_projection(hub):
    put(hub, "cainiao", "in_transit", "TRANSPORT", T1, code="")
    row = hub.query("SELECT * FROM source_parcels")[0]
    payload = hub.decode(row["payload"])
    payload["location"] = ""
    payload["events"] = [{"time": T1, "text": "合成：快件已取件"}]
    hub.write("UPDATE source_parcels SET payload=?", (hub.encode(payload),))
    parcel = hub.parcels()[0]
    assert parcel["status"] == "in_transit" and not parcel["collected_at"]
    assert parcel["events"][0]["state_scope"] == "courier_collection"


def test_explicit_native_pickup_without_returned_time_does_not_reuse_station_arrival_date(hub):
    aid = hub.add_account("cainiao", "合成原生取件标记")["id"]
    hub.success(aid, SyncResult([Parcel("SYNTHETIC_NATIVE", tracking_number="SYNTHETIC_FULL_WAYBILL", carrier="中通",
        status="collected", completion_basis="native_pickup", updated_at=T1, status_raw="AGENT_SIGN",
        events=[{"time": T1, "text": "合成：驿站待取件"}])]))
    result = hub.parcels()[0]
    assert result["status"] == "collected" and not result["collected_at"] and not result["pickup_code"]
    assert result["completion_basis"] == "native_pickup" and not result["manual_collected"]


def test_feed_exposes_only_controlled_state_evidence_scope():
    from app.mobile_feed import build_mobile_feed
    base = dict(id="SYNTHETIC", status="collected", completion_basis="native_pickup", events=[
        {"time": T1, "text": "合成旧批次取件", "state_scope": "unmatched_lifecycle"},
        {"time": T2, "text": "合成揽收", "state_scope": "courier_collection"},
        {"time": T2, "text": "合成未知载荷", "state_scope": "UNTRUSTED_VALUE"}])
    row = build_mobile_feed({"parcels": [base], "phones": [], "accounts": []})["parcels"][0]
    assert row["completion_basis"] == "native_pickup"
    assert [e.get("state_scope") for e in row["events"]] == ["unmatched_lifecycle", "courier_collection", None]
