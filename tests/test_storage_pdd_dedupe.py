"""Synthetic PDD shipment identity and bounded manual-action lineage."""
import hashlib

import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store


TRACK = "SYNTHETIC_PDD_WAYBILL_0001"


@pytest.fixture
def store(tmp_path):
    value = Store(tmp_path)
    yield value
    value.db.close()


def account(store, provider="pdd"):
    return store.add_account(provider, "合成测试账号")["id"]


def item(order, *, track=TRACK, carrier="", **fields):
    return Parcel(source_id=f"parcel:{order}:{track}", order_id=order,
                  tracking_number=track, carrier=carrier, **fields)


def save(store, aid, *items):
    store.success(aid, SyncResult(list(items)))


def digest(identity):
    return hashlib.sha256(identity.encode()).hexdigest()[:24]


def action(store, identity, collected, when):
    parcel_id = digest(identity)
    store.write("""INSERT INTO overrides(parcel_id,collected,changed_at) VALUES(?,?,?)
      ON CONFLICT(parcel_id) DO UPDATE SET collected=excluded.collected,changed_at=excluded.changed_at""",
                (parcel_id, collected, when))
    return parcel_id


@pytest.mark.parametrize("carrier", ["", "unknown", "未知", "其他快递", "承运商待确认"])
def test_same_pdd_account_exact_waybill_groups_orders_without_rewriting_sources(store, carrier):
    aid = account(store)
    save(store, aid,
         item("SYNTHETIC_ORDER_A", carrier=carrier, status="pending", pickup_code="TEST-CODE",
              events=[{"time": "2026-08-01 10:00:00", "text": "合成揽收"}]),
         item("SYNTHETIC_ORDER_B", track=" synthetic_pdd_waybill_0001 ", carrier=carrier,
              events=[{"time": "2026-08-02 11:00:00", "text": "合成到站"}]))
    before = [tuple(row) for row in store.query("SELECT account_id,source_id,payload FROM source_parcels ORDER BY source_id")]
    rows = store.parcels()
    assert len(rows) == 1
    assert rows[0]["id"] == digest(f"pdd_unknown|{aid}|{TRACK}")
    assert rows[0]["carrier"] == "" and not rows[0]["carrier_conflict"]
    assert len(rows[0]["sources"]) == 2 and len(rows[0]["events"]) == 2
    assert rows[0]["pickup_code"] == "TEST-CODE"
    assert [event["time"] for event in rows[0]["events"]] == ["2026-08-02 11:00:00", "2026-08-01 10:00:00"]
    assert [tuple(row) for row in store.query("SELECT account_id,source_id,payload FROM source_parcels ORDER BY source_id")] == before


def test_unknown_carrier_identity_never_crosses_account_or_other_platform(store):
    aids = [account(store), account(store), account(store, "cainiao"), account(store, "fengchao")]
    for aid in aids:
        save(store, aid, item("SYNTHETIC_ORDER_A"), item("SYNTHETIC_ORDER_B"))
    rows = store.parcels()
    assert len(rows) == 6  # Each PDD account groups itself; CN/FC preserve both sources.
    assert len({row["id"] for row in rows}) == 6
    assert all(len({source["account_id"] for source in row["sources"]}) == 1 for row in rows)


@pytest.mark.parametrize("track", ["", "***12345", "ABC…12345", "1234", "UNKNOWN", "NO_WAYBILL"])
def test_incomplete_or_placeholder_tracking_never_uses_scoped_group(store, track):
    aid = account(store)
    save(store, aid, item("SYNTHETIC_A", track=track, pickup_code="TEST-SAME"),
         item("SYNTHETIC_B", track=track, pickup_code="TEST-SAME"))
    rows = store.parcels()
    assert len(rows) == 2 and all(not row["tracking_number_complete"] for row in rows)


def test_different_real_waybills_never_merge_by_same_order_or_code(store):
    aid = account(store)
    save(store, aid, item("SYNTHETIC_ORDER", track="SYNTHETIC_WAYBILL_A", pickup_code="TEST-SAME"),
         item("SYNTHETIC_ORDER", track="SYNTHETIC_WAYBILL_B", pickup_code="TEST-SAME"))
    assert len(store.parcels()) == 2


def test_unique_known_carrier_keeps_existing_cross_platform_merge(store):
    pdd, cn = account(store), account(store, "cainiao")
    save(store, pdd, item("SYNTHETIC_A"), item("SYNTHETIC_B"))
    save(store, cn, item("SYNTHETIC_C", carrier="中通快递"))
    rows = store.parcels()
    assert len(rows) == 1 and rows[0]["carrier"] == "中通" and len(rows[0]["sources"]) == 3


def test_known_carrier_conflict_preserves_each_unknown_pdd_source(store):
    pdd, cn, fc = account(store), account(store, "cainiao"), account(store, "fengchao")
    save(store, pdd, item("SYNTHETIC_A"), item("SYNTHETIC_B"))
    save(store, cn, item("SYNTHETIC_C", carrier="中通"))
    save(store, fc, item("SYNTHETIC_D", carrier="顺丰"))
    rows = store.parcels()
    assert len(rows) == 4
    unresolved = [row for row in rows if not row["carrier"]]
    assert len(unresolved) == 2 and all(row["carrier_conflict"] and row["needs_review"] for row in unresolved)
    assert all(row["carrier_candidates"] == ["中通", "顺丰"] for row in unresolved)


def test_only_exact_member_source_manual_action_migrates_to_its_pdd_account(store):
    first, second = account(store), account(store)
    a = item("SYNTHETIC_A", status="pending", pickup_code="TEST-CODE")
    save(store, first, a, item("SYNTHETIC_B"))
    save(store, second, item("SYNTHETIC_C"))
    action(store, f"{first}|{a.source_id}", 1, "2026-10-20T01:00:00Z")
    rows = {row["account_id"]: row for row in store.parcels()}
    assert rows[first]["manual_collected"] and rows[first]["pickup_code"] == ""
    assert rows[first]["manual_override_from_legacy"]
    assert not rows[second]["manual_collected"]


@pytest.mark.parametrize("label", ["", "unknown", "未知"])
def test_generic_unknown_carrier_manual_mark_is_unresolved_never_account_inheritance(store, label):
    first, second = account(store), account(store)
    for aid in (first, second):
        save(store, aid, item("SYNTHETIC_A", carrier=label), item("SYNTHETIC_B", carrier=label))
    action(store, f"{label}|{TRACK}", 1, "2026-10-20T01:00:00Z")
    rows = store.parcels()
    assert len(rows) == 2
    assert all(not row["manual_collected"] and row["manual_override_needs_review"] for row in rows)


def test_scoped_manual_action_survives_later_unique_carrier_and_undo(store):
    pdd, cn = account(store), account(store, "cainiao")
    save(store, pdd, item("SYNTHETIC_A", status="pending", pickup_code="TEST-CODE"), item("SYNTHETIC_B"))
    scoped = store.parcels()[0]["id"]
    assert store.set_collected(scoped, True)
    save(store, cn, item("SYNTHETIC_C", carrier="中通"))
    merged = store.parcels()[0]
    assert merged["manual_collected"] and merged["manual_override_from_legacy"]
    assert store.set_collected(merged["id"], False)
    assert not store.parcels()[0]["manual_collected"]
    # If later contradictory carrier evidence splits the group, a prior undo
    # must not resurrect the old scoped group's positive manual action.
    save(store, cn, item("SYNTHETIC_C", carrier="中通"), item("SYNTHETIC_D", carrier="顺丰"))
    rows = store.parcels()
    assert len(rows) == 4 and not any(row["manual_collected"] for row in rows)


def test_pdd_itself_can_fill_carrier_and_inherit_only_its_scoped_history(store):
    aid = account(store)
    save(store, aid, item("SYNTHETIC_A"), item("SYNTHETIC_B"))
    assert store.set_collected(store.parcels()[0]["id"], True)
    save(store, aid, item("SYNTHETIC_A", carrier="中通"), item("SYNTHETIC_B", carrier="中通快递"))
    merged = store.parcels()[0]
    assert merged["id"] == digest(f"中通|{TRACK}") and merged["manual_collected"]
    assert merged["manual_override_from_legacy"]


@pytest.mark.parametrize("label", ["", "unknown"])
def test_pdd_carrier_resolution_does_not_promote_generic_unknown_manual_history(store, label):
    first, second = account(store), account(store)
    save(store, first, item("SYNTHETIC_A"))
    save(store, second, item("SYNTHETIC_B"))
    action(store, f"{label}|{TRACK}", 1, "2026-10-20T01:00:00Z")
    save(store, first, item("SYNTHETIC_A", carrier="中通"))
    merged = store.parcels()[0]
    assert len(merged["sources"]) == 2
    assert not merged["manual_collected"] and merged["manual_override_needs_review"]


def test_scoped_manual_group_never_spreads_when_carrier_conflict_appears(store):
    pdd, cn = account(store), account(store, "cainiao")
    save(store, pdd, item("SYNTHETIC_A"), item("SYNTHETIC_B"))
    scoped = store.parcels()[0]["id"]
    assert store.set_collected(scoped, True)
    save(store, cn, item("SYNTHETIC_C", carrier="中通"), item("SYNTHETIC_D", carrier="顺丰"))
    rows = store.parcels()
    assert len(rows) == 4 and not any(row["manual_collected"] for row in rows)
    assert all(row["manual_override_needs_review"] for row in rows if row["provider"] == "pdd")


def test_platform_collected_clears_group_code_without_dropping_event_provenance(store):
    aid = account(store)
    save(store, aid,
         item("SYNTHETIC_A", status="pending", pickup_code="TEST-CODE", events=[{"time": "2026-08-01 08:00:00", "text": "合成入柜"}]),
         item("SYNTHETIC_B", status="collected", collected_at="2026-08-02 09:00:00",
              events=[{"time": "2026-08-02 09:00:00", "text": "合成本人领取"}]))
    # Explicitly older/absent pending evidence cannot win over actual pickup.
    store.write("UPDATE source_parcels SET absent=1 WHERE account_id=? AND source_id=?",
                (aid, f"parcel:SYNTHETIC_A:{TRACK}"))
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["pickup_code"] == ""
    assert len(row["events"]) == 2 and len(row["sources"]) == 2


def pickup_with_newer_pdd_query(store, *, pdd_status="pending", events=None,
                              other_provider="fengchao", collection_at="2026-08-02 10:00:00",
                              extra_active=None, pdd_updated=""):
    other, pdd = account(store, other_provider), account(store)
    save(store, other, item("SYNTHETIC_PICKUP", carrier="韵达", status="collected",
                           collected_at=collection_at,
                           events=[{"time": collection_at, "text": "合成本人取件"}]))
    parcels = [item("SYNTHETIC_PDD", status=pdd_status, pickup_code="TEST-HISTORICAL-CODE",
                    updated_at=pdd_updated, events=events or [])]
    parcels.extend(extra_active or [])
    save(store, pdd, *parcels)
    store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=?", ("2026-10-21T01:00:00Z", other))
    store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=?", ("2026-10-22T02:00:00Z", pdd))
    return other, pdd


@pytest.mark.parametrize("pdd_status", ["pending", "in_transit"])
@pytest.mark.parametrize("event_time", ["2026-08-01 08:00:00", "2026-08-02T02:00:00Z"])
def test_new_query_old_pdd_transport_cannot_undo_later_other_platform_pickup(store, pdd_status, event_time):
    pickup_with_newer_pdd_query(store, pdd_status=pdd_status,
                               events=[{"time": event_time, "text": "合成历史入柜待取件"}])
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == "2026-08-02 10:00:00"
    assert row["pickup_code"] == "" and row["pickup_code_source"] is None
    assert row["status_conflict"] and row["needs_review"]
    assert "较早物流节点" in row["status_conflict_message"]
    assert len(row["sources"]) == 2 and len(row["events"]) == 2
    assert {source["status"] for source in row["sources"]} == {"collected", pdd_status}
    assert any(source["pickup_code"] == "TEST-HISTORICAL-CODE" for source in row["pickup_code_sources"])


@pytest.mark.parametrize("events", [
    [],
    [{"time": "", "text": "合成待取件"}],
    [{"time": "平台未提供", "text": "合成待取件"}],
    [{"time": "2026-08-03 10:00:00", "text": "合成新到站"}],
    [{"time": "2026-08-01 08:00:00", "text": "合成旧转运"}, {"time": "", "text": "合成未标时间新待取"}],
    [{"time": "2026-08-01 08:00:00", "text": "合成旧转运"}, {"time": "2026-08-03 08:00:00", "text": "合成新待取"}],
    [{"time": "2026-08-01 08:00:00", "text": "合成交易成功"}],
    [{"time": "2026-08-01 08:00:00", "text": ""}],
])
def test_missing_undated_unknown_newer_or_business_only_pdd_nodes_do_not_prove_old_activity(store, events):
    pickup_with_newer_pdd_query(store, events=events, pdd_updated="2026-08-01 08:00:00")
    row = store.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == "TEST-HISTORICAL-CODE"
    assert row["status_conflict"] and row["needs_review"]
    assert "较早物流节点" not in row["status_conflict_message"]


def test_every_pdd_active_source_needs_its_own_dated_transport_proof(store):
    pickup_with_newer_pdd_query(store, events=[{"time": "2026-08-01 08:00:00", "text": "合成旧入柜"}],
                               extra_active=[item("SYNTHETIC_UNDATED", status="in_transit", events=[])])
    row = store.parcels()[0]
    assert row["status"] != "collected" and row["status_conflict"]
    assert len(row["sources"]) == 3


def test_other_platform_real_active_state_blocks_pdd_historical_override(store):
    pickup_with_newer_pdd_query(store, events=[{"time": "2026-08-01 08:00:00", "text": "合成旧入柜"}])
    cn = account(store, "cainiao")
    save(store, cn, item("SYNTHETIC_CN", carrier="韵达", status="pending", pickup_code="TEST-CURRENT",
                        events=[{"time": "2026-08-01 08:00:00", "text": "合成菜鸟待取件"}]))
    store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=?", ("2026-10-22T03:00:00Z", cn))
    row = store.parcels()[0]
    assert row["status"] == "pending" and row["status_conflict"] and len(row["sources"]) == 3


def test_pdd_exception_never_uses_historical_activity_shortcut(store):
    pickup_with_newer_pdd_query(store, pdd_status="exception",
                               events=[{"time": "2026-08-01 08:00:00", "text": "合成历史异常"}])
    row = store.parcels()[0]
    assert row["status"] == "exception" and row["status_conflict"]


@pytest.mark.parametrize("collection_at", ["", "无取件时间", "1999-08-02 10:00:00"])
def test_other_platform_collection_requires_valid_actual_pickup_time(store, collection_at):
    pickup_with_newer_pdd_query(store, collection_at=collection_at,
                               events=[{"time": "2026-08-01 08:00:00", "text": "合成旧入柜"}])
    row = store.parcels()[0]
    assert row["status"] == "pending" and row["status_conflict"]


def test_pdd_collection_without_other_platform_proof_keeps_existing_resolution(store):
    pickup_with_newer_pdd_query(store, other_provider="pdd",
                               events=[{"time": "2026-08-01 08:00:00", "text": "合成旧入柜"}])
    row = store.parcels()[0]
    assert row["status"] == "pending" and row["status_conflict"]
