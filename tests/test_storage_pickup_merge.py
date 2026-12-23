"""Synthetic cross-platform pickup evidence; no real data or network calls."""
import json
import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store

TRACK = "SYNTHETIC_WAYBILL_0001"


@pytest.fixture
def store(tmp_path):
    value = Store(tmp_path)
    yield value
    value.db.close()


def account(store, provider="cainiao"):
    return store.add_account(provider, "合成测试账号")["id"]


def save(store, aid, source, *, tracking=TRACK, carrier="中通", status="pending", seen="2026-10-22T02:00:00Z", **fields):
    item = Parcel(source, tracking_number=tracking, carrier=carrier, status=status, **fields)
    store.success(aid, SyncResult([item]))
    store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=? AND source_id=?", (seen, aid, source))


def test_real_virtual_and_masked_phones_merge_by_actual_waybill_and_carrier(store):
    cn, fc, jd = account(store), account(store, "fengchao"), account(store, "jd")
    save(store, cn, "CN", phone="19900000001", events=[{"time": "2026-08-20 08:00", "text": "合成揽收"}])
    save(store, fc, "FC", phone="19900000002", carrier="ZTO", pickup_code="TEST-812", location="合成丰巢柜",
         events=[{"time": "2026-08-21 09:00", "text": "合成入柜"}])
    save(store, jd, "JD", phone="199****9999", carrier="中通快递", seen="2026-10-22T03:00:00Z",
         events=[{"time": "2026-08-20 08:00", "text": "合成揽收"}, {"time": "2026-08-20 09:00", "text": "合成转运"}])
    rows = store.parcels()
    assert len(rows) == 1 and len(rows[0]["sources"]) == 3
    assert rows[0]["pickup_code"] == "TEST-812" and rows[0]["location"] == "合成丰巢柜"
    assert len(rows[0]["events"]) == 3
    gathered = next(event for event in rows[0]["events"] if event["text"] == "合成揽收")
    assert len(gathered["sources"]) == 2 and gathered["time"] == "2026-08-20 08:00"


@pytest.mark.parametrize("unknown", ["", "未知", "其他快递", "unknown", "other", "承运商待确认"])
def test_unknown_carrier_joins_only_unique_known_carrier(store, unknown):
    first, second = account(store), account(store, "fengchao")
    save(store, first, "KNOWN", carrier="中通快递")
    save(store, second, "UNKNOWN", carrier=unknown, pickup_code="TEST-123")
    rows = store.parcels()
    assert len(rows) == 1 and rows[0]["carrier"] == "中通" and len(rows[0]["sources"]) == 2


def test_multiple_known_carriers_leave_unknown_source_separate_for_review(store):
    aids = [account(store), account(store, "fengchao"), account(store, "jd")]
    for aid, name in zip(aids, ("中通", "顺丰", "其他")):
        save(store, aid, name, carrier=name)
    rows = store.parcels()
    assert len(rows) == 3
    unresolved = next(row for row in rows if not row["carrier"])
    assert unresolved["carrier_conflict"] and unresolved["needs_review"]
    assert unresolved["carrier_candidates"] == ["中通", "顺丰"]


def test_without_any_known_carrier_source_identity_is_preserved(store):
    first, second = account(store), account(store, "fengchao")
    save(store, first, "CN", carrier="未知")
    save(store, second, "FC", carrier="其他")
    assert len(store.parcels()) == 2


@pytest.mark.parametrize("tracking", ["", "***12345", "ABC…12345", "单号后12345", "1234", "UNKNOWN", "NO_WAYBILL"])
def test_missing_masked_or_incomplete_waybill_never_merges_from_similar_events(store, tracking):
    first, second = account(store), account(store, "fengchao")
    fields = {"phone": "19900000001", "pickup_code": "TEST-SAME", "location": "合成同地点",
              "events": [{"time": "2026-08-21 09:00", "text": "合成同一状态文字"}]}
    save(store, first, "SAME", tracking=tracking, **fields)
    save(store, second, "SAME", tracking=tracking, **fields)
    rows = store.parcels()
    assert len(rows) == 2 and all(not row["tracking_number_complete"] for row in rows)


def test_different_complete_waybills_do_not_merge_by_phone_or_event_similarity(store):
    first, second = account(store), account(store, "fengchao")
    fields = {"phone": "19900000001", "events": [{"time": "2026-08-21 09:00", "text": "合成相同入柜"}]}
    save(store, first, "CN", tracking="SYNTHETIC_A", **fields)
    save(store, second, "FC", tracking="SYNTHETIC_B", **fields)
    assert len(store.parcels()) == 2


def test_current_code_and_its_location_win_over_old_absent_code(store):
    old, current = account(store), account(store, "fengchao")
    save(store, old, "OLD", pickup_code="OLD-999", location="合成旧站点")
    store.success(old, SyncResult([]))
    save(store, current, "CURRENT", pickup_code="NEW-123", location="合成当前柜机")
    merged = store.parcels()[0]
    assert merged["pickup_code"] == "NEW-123" and merged["location"] == "合成当前柜机"
    assert not merged["pickup_code_conflict"]
    sources = {source["pickup_code"]: source for source in merged["pickup_code_sources"]}
    assert not sources["OLD-999"]["eligible"] and sources["NEW-123"]["eligible"]


def test_old_collected_code_does_not_override_current_pickup_or_resurrect_after_collection(store):
    old, current = account(store), account(store, "fengchao")
    save(store, old, "OLD", status="collected", pickup_code="OLD-999", collected_at="2026-08-20 09:00")
    save(store, current, "NEW", pickup_code="NEW-123", seen="2026-10-22T03:00:00Z")
    merged = store.parcels()[0]
    assert merged["status"] == "pending" and merged["pickup_code"] == "NEW-123"
    save(store, current, "NEW", status="collected", pickup_code="NEW-123", collected_at="2026-08-21 09:00")
    assert store.parcels()[0]["pickup_code"] == ""


def test_current_valid_code_supplements_newer_codeless_source(store):
    code, latest = account(store, "fengchao"), account(store)
    save(store, code, "CODE", pickup_code="TEST-123", location="合成取件柜")
    save(store, latest, "NO-CODE", seen="2026-10-22T03:00:00Z", location="合成不同摘要地址")
    merged = store.parcels()[0]
    assert merged["pickup_code"] == "TEST-123" and merged["location"] == "合成取件柜"
    assert merged["pickup_code_source"]["account_id"] == code


def test_conflicting_current_codes_mark_review_without_losing_either_source_or_event_time(store):
    first, second = account(store), account(store, "fengchao")
    save(store, first, "CN", pickup_code="CODE-1", updated_at="2026-08-21 08:00",
         events=[{"time": "2026-08-21 08:00", "text": "合成来源一入柜"}])
    save(store, second, "FC", pickup_code="CODE-2", updated_at="2026-08-21 09:00",
         events=[{"time": "2026-08-21 09:00", "text": "合成来源二入柜"}])
    merged = store.parcels()[0]
    assert merged["pickup_code"] == "CODE-2" and merged["pickup_code_conflict"] and merged["needs_review"]
    assert {source["pickup_code"] for source in merged["pickup_code_sources"]} == {"CODE-1", "CODE-2"}
    assert len(merged["events"]) == 2 and merged["events"][0]["time"] == "2026-08-21 09:00"


def test_identical_codes_are_not_a_conflict_and_leading_zero_is_kept(store):
    first, second = account(store), account(store, "fengchao")
    save(store, first, "CN", pickup_code="01-03-005")
    save(store, second, "FC", pickup_code="01-03-005")
    merged = store.parcels()[0]
    assert merged["pickup_code"] == "01-03-005" and not merged["pickup_code_conflict"]


def test_failed_account_code_is_not_current_eligible_evidence(store):
    failed, current = account(store), account(store, "fengchao")
    save(store, failed, "BAD", pickup_code="OLD-999")
    store.failure(failed, "auth_expired", "合成授权失效")
    save(store, current, "GOOD", pickup_code="NEW-123")
    merged = store.parcels()[0]
    assert merged["pickup_code"] == "NEW-123" and not merged["pickup_code_conflict"]
    assert not next(source for source in merged["pickup_code_sources"] if source["source_id"] == "BAD")["eligible"]


def test_network_failure_keeps_last_present_pending_code_as_marked_fallback(store):
    aid = account(store, "fengchao")
    save(store, aid, "PENDING", pickup_code="LAST-123", updated_at="2026-08-21 09:00")
    store.failure(aid, "network_error", "合成网络失败")
    merged = store.parcels()[0]
    assert merged["pickup_code"] == "LAST-123" and merged["status"] == "pending"
    assert merged["pickup_code_needs_review"] and merged["needs_review"]
    assert merged["pickup_code_sources"][0]["fallback_eligible"]
    assert not merged["pickup_code_sources"][0]["eligible"]
    assert merged["updated_at"] == "2026-08-21 09:00"


def test_no_fallback_from_absent_or_collected_code_even_if_query_fails(store):
    aid = account(store, "fengchao")
    save(store, aid, "OLD", pickup_code="OLD-123")
    store.success(aid, SyncResult([]))
    store.failure(aid, "network_error", "合成网络失败")
    assert store.parcels()[0]["pickup_code"] == ""


def test_explicit_available_source_repairs_unknown_and_supplies_code(store):
    aid = account(store)
    save(store, aid, "UNKNOWN", status="unknown", status_raw="合成包裹已暂存，请待取件", pickup_code="TEST-123")
    merged = store.parcels()[0]
    assert merged["status"] == "pending" and merged["pickup_code"] == "TEST-123"


@pytest.mark.parametrize("status,prompt", [("collected", "合成已取件"), ("exception", "合成退回，旧待取件提示"), ("in_transit", "合成运输中")])
def test_past_or_non_pickup_codes_are_not_selected(store, status, prompt):
    aid = account(store)
    save(store, aid, "NOT-AVAILABLE", status=status, status_raw=prompt, pickup_code="OLD-123")
    assert store.parcels()[0]["pickup_code"] == ""


@pytest.mark.parametrize("code", ["NEEDSMS", "null", "--", "待获取"])
def test_placeholder_is_not_displayed_as_real_pickup_code(store, code):
    aid = account(store)
    save(store, aid, "PLACEHOLDER", pickup_code=code)
    assert store.parcels()[0]["pickup_code"] == ""


def test_new_pickup_provenance_contains_no_credentials_and_does_not_match_phone_tails(store):
    first, second = account(store), account(store, "fengchao")
    store.save_credentials(first, {"authorization": "SYNTHETIC_CREDENTIAL_MUST_NOT_APPEAR"})
    store.import_phones([{"phone": "19900000001", "owner": "合成家人甲"}, {"phone": "19911110001", "owner": "合成家人乙"}])
    save(store, first, "FULL", phone="19900000001", pickup_code="TEST-123")
    save(store, second, "MASKED", phone="199****0001")
    merged = store.parcels()[0]
    assert merged["owner"] == "合成家人甲" and not merged["owner_conflict"]
    assert "SYNTHETIC_CREDENTIAL_MUST_NOT_APPEAR" not in json.dumps(merged)


def override(store, identity, collected, when):
    parcel_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
    store.write("INSERT INTO overrides(parcel_id,collected,changed_at) VALUES(?,?,?)",
                (parcel_id, collected, when))
    return parcel_id


@pytest.mark.parametrize("legacy_form", ["placeholder", "blank", "source"])
def test_unique_known_carrier_merge_preserves_explicit_legacy_manual_collection(store, legacy_form):
    unknown, known = account(store), account(store, "fengchao")
    save(store, unknown, "UNKNOWN", carrier="unknown" if legacy_form == "placeholder" else "")
    identity = f"unknown|{TRACK}" if legacy_form == "placeholder" else (f"|{TRACK}" if legacy_form == "blank" else f"{unknown}|UNKNOWN")
    override(store, identity, 1, "2026-10-21T08:00:00Z")
    old_payload = store.query("SELECT payload FROM source_parcels WHERE account_id=?", (unknown,))[0]["payload"]
    save(store, known, "KNOWN", carrier="中通", pickup_code="TEST-123")
    rows = store.parcels()
    assert len(rows) == 1 and rows[0]["manual_collected"] and rows[0]["status"] == "collected"
    assert rows[0]["collected_at"] == "2026-10-21T08:00:00Z" and not rows[0]["pickup_code"]
    assert rows[0]["manual_override_from_legacy"] and not rows[0]["manual_override_needs_review"]
    assert store.query("SELECT payload FROM source_parcels WHERE account_id=?", (unknown,))[0]["payload"] == old_payload
    assert len(store.query("SELECT * FROM overrides")) == 1


@pytest.mark.parametrize("latest_identity", ["new", "legacy"])
def test_latest_undo_wins_across_new_and_legacy_identity(store, latest_identity):
    unknown, known = account(store), account(store, "fengchao")
    save(store, unknown, "UNKNOWN", carrier="unknown")
    save(store, known, "KNOWN", carrier="中通", pickup_code="TEST-123")
    old, new = f"unknown|{TRACK}", f"中通|{TRACK}"
    marked, undone = (old, new) if latest_identity == "new" else (new, old)
    override(store, marked, 1, "2026-10-21T08:00:00Z")
    override(store, undone, 0, "2026-10-21T09:00:00Z")
    merged = store.parcels()[0]
    assert not merged["manual_collected"] and merged["status"] == "pending"
    assert merged["manual_override_changed_at"] == "2026-10-21T09:00:00Z"
    assert merged["pickup_code"] == "TEST-123"


def test_conflicting_carriers_do_not_propagate_old_unknown_merged_manual_mark(store):
    unknown, first, second = account(store), account(store, "fengchao"), account(store, "jd")
    save(store, unknown, "UNKNOWN", carrier="unknown")
    save(store, first, "FIRST", carrier="中通")
    save(store, second, "SECOND", carrier="顺丰")
    override(store, f"unknown|{TRACK}", 1, "2026-10-21T08:00:00Z")
    rows = store.parcels()
    assert len(rows) == 3 and not any(row["manual_collected"] for row in rows)
    unresolved = next(row for row in rows if not row["carrier"])
    assert unresolved["manual_override_needs_review"] and unresolved["needs_review"]


def test_no_known_carrier_does_not_propagate_old_merged_manual_mark(store):
    first, second = account(store), account(store, "fengchao")
    save(store, first, "FIRST", carrier="unknown")
    save(store, second, "SECOND", carrier="unknown")
    override(store, f"unknown|{TRACK}", 1, "2026-10-21T08:00:00Z")
    rows = store.parcels()
    assert len(rows) == 2 and all(not row["manual_collected"] for row in rows)
    assert all(row["manual_override_needs_review"] and row["needs_review"] for row in rows)


def test_masked_old_merged_identity_never_marks_multiple_new_source_rows_collected(store):
    first, second = account(store), account(store, "fengchao")
    for aid, source in ((first, "FIRST"), (second, "SECOND")):
        save(store, aid, source, tracking="***12345")
    override(store, "中通|***12345", 1, "2026-10-21T08:00:00Z")
    rows = store.parcels()
    assert len(rows) == 2 and all(not row["manual_collected"] for row in rows)
    assert all(row["manual_override_needs_review"] for row in rows)


def test_missing_waybill_manual_action_stays_on_its_exact_source_only(store):
    first, second = account(store), account(store, "fengchao")
    save(store, first, "FIRST", tracking="")
    save(store, second, "SECOND", tracking="")
    override(store, f"{first}|FIRST", 1, "2026-10-21T08:00:00Z")
    rows = store.parcels()
    assert len(rows) == 2 and sum(row["manual_collected"] for row in rows) == 1
    assert next(row for row in rows if row["account_id"] == second)["status"] == "pending"


def test_source_now_reports_known_carrier_but_legacy_unknown_manual_mark_survives(store):
    aid = account(store)
    save(store, aid, "SAME-SOURCE", carrier="UNKNOWN")
    override(store, f"UNKNOWN|{TRACK}", 1, "2026-10-21T08:00:00Z")
    save(store, aid, "SAME-SOURCE", carrier="中通")
    merged = store.parcels()[0]
    assert merged["manual_collected"] and merged["manual_override_from_legacy"]


def test_unknown_legacy_mark_with_only_conflicting_known_sources_is_review_not_collection(store):
    first, second = account(store), account(store, "fengchao")
    save(store, first, "FIRST", carrier="中通")
    save(store, second, "SECOND", carrier="顺丰")
    override(store, f"unknown|{TRACK}", 1, "2026-10-21T08:00:00Z")
    rows = store.parcels()
    assert len(rows) == 2 and not any(row["manual_collected"] for row in rows)
    assert all(row["manual_override_needs_review"] and row["needs_review"] for row in rows)


def test_equal_override_times_prefer_current_identity_undo(store):
    aid = account(store)
    save(store, aid, "KNOWN", carrier="中通")
    override(store, f"unknown|{TRACK}", 1, "2026-10-21T08:00:00Z")
    override(store, f"中通|{TRACK}", 0, "2026-10-21T08:00:00Z")
    assert not store.parcels()[0]["manual_collected"]


def change_override(store, parcel_id, collected, when):
    store.write("""INSERT INTO overrides(parcel_id,collected,changed_at) VALUES(?,?,?)
      ON CONFLICT(parcel_id) DO UPDATE SET collected=excluded.collected,changed_at=excluded.changed_at""",
                (parcel_id, collected, when))


def marked_then_merged(store):
    unknown, first, second = account(store), account(store, "fengchao"), account(store, "jd")
    save(store, unknown, "UNKNOWN", carrier="unknown")
    old_id = store.parcels()[0]["id"]
    change_override(store, old_id, 1, "2026-10-22T08:00:00Z")
    save(store, first, "KNOWN-A", carrier="ZTO")
    merged_id = store.parcels()[0]["id"]
    assert merged_id != old_id and store.parcels()[0]["manual_collected"]
    return unknown, first, second, old_id, merged_id


def test_undo_before_carrier_split_persistently_cancels_old_exact_source_mark(store):
    unknown, _, second, old_id, merged_id = marked_then_merged(store)
    change_override(store, merged_id, 0, "2026-10-22T09:00:00Z")
    # No projection between the undo and new conflicting source: the SQL action
    # itself must save the cancellation, rather than depend on a later read.
    save(store, second, "KNOWN-B", carrier="SF")
    rows = store.parcels()
    original = next(row for row in rows if row["account_id"] == unknown)
    assert original["id"] == old_id and not original["manual_collected"]
    assert original["status"] == "pending" and original["manual_override_changed_at"] == "2026-10-22T09:00:00Z"
    assert not any(row["manual_collected"] for row in rows)


def test_later_merged_positive_does_not_erase_undo_or_spread_to_ambiguous_source(store):
    unknown, first, second, _, merged_id = marked_then_merged(store)
    change_override(store, merged_id, 0, "2026-10-22T09:00:00Z")
    change_override(store, merged_id, 1, "2026-10-22T10:00:00Z")
    assert store.parcels()[0]["manual_collected"]
    save(store, second, "KNOWN-B", carrier="SF")
    rows = {row["account_id"]: row for row in store.parcels()}
    assert rows[first]["manual_collected"]
    assert not rows[unknown]["manual_collected"] and not rows[second]["manual_collected"]
    assert rows[unknown]["manual_override_changed_at"] == "2026-10-22T09:00:00Z"


@pytest.mark.parametrize("fresh_time", ["2026-10-22T09:00:00Z", "2026-10-22T11:00:00Z"])
def test_new_exact_positive_can_override_a_persisted_undo_even_in_the_same_second(store, fresh_time):
    unknown, _, second, old_id, merged_id = marked_then_merged(store)
    change_override(store, merged_id, 0, "2026-10-22T09:00:00Z")
    save(store, second, "KNOWN-B", carrier="SF")
    assert not next(row for row in store.parcels() if row["account_id"] == unknown)["manual_collected"]
    change_override(store, old_id, 1, fresh_time)
    rows = store.parcels()
    assert sum(row["manual_collected"] for row in rows) == 1
    assert next(row for row in rows if row["account_id"] == unknown)["manual_collected"]


def test_after_split_new_undo_does_not_follow_inactive_old_alias_and_cancel_fresh_source_mark(store):
    unknown, first, second, old_id, merged_id = marked_then_merged(store)
    change_override(store, merged_id, 0, "2026-10-22T09:00:00Z")
    save(store, second, "KNOWN-B", carrier="SF")
    rows = store.parcels()  # The current evidence no longer proves an alias.
    assert len(rows) == 3
    change_override(store, old_id, 1, "2026-10-22T11:00:00Z")
    change_override(store, merged_id, 0, "2026-10-22T12:00:00Z")
    rows = {row["account_id"]: row for row in store.parcels()}
    assert rows[unknown]["manual_collected"] and not rows[first]["manual_collected"]
    assert rows[unknown]["manual_override_changed_at"] == "2026-10-22T11:00:00Z"


def test_same_second_current_undo_then_new_collection_preserves_actual_operation_order(store):
    aid = account(store)
    save(store, aid, "ONE", pickup_code="SYNTHETIC-CODE")
    pid, when = store.parcels()[0]["id"], "2026-10-22T09:00:00Z"
    change_override(store, pid, 1, when)
    change_override(store, pid, 0, when)
    assert not store.parcels()[0]["manual_collected"]
    change_override(store, pid, 1, when)
    assert store.parcels()[0]["manual_collected"]
    change_override(store, pid, 0, when)
    row = store.parcels()[0]
    assert not row["manual_collected"] and row["status"] == "pending" and row["pickup_code"] == "SYNTHETIC-CODE"


def test_legacy_undo_migration_backfills_cancellation_without_modifying_source_payloads(store):
    unknown, _, second, _, merged_id = marked_then_merged(store)
    change_override(store, merged_id, 0, "2026-10-22T09:00:00Z")
    original_payloads = store.query("SELECT account_id,source_id,payload FROM source_parcels ORDER BY account_id,source_id")
    for trigger in ("record_override_insert", "record_override_update"):
        store.write(f"DROP TRIGGER {trigger}")
    store.write("DROP TABLE override_events")
    store.write("DROP TABLE override_aliases")
    store.db.close()
    reopened = Store(store.root)
    try:
        assert not reopened.parcels()[0]["manual_collected"]
        change_override(reopened, merged_id, 1, "2026-10-22T10:00:00Z")
        save(reopened, second, "KNOWN-B", carrier="SF")
        assert not next(row for row in reopened.parcels() if row["account_id"] == unknown)["manual_collected"]
        assert reopened.query("SELECT account_id,source_id,payload FROM source_parcels WHERE source_id != 'KNOWN-B' ORDER BY account_id,source_id") == original_payloads
    finally:
        reopened.db.close()


def test_undo_never_changes_real_platform_collection(store):
    aid = account(store)
    save(store, aid, "REAL", status="collected", collected_at="2026-08-21T09:00:00Z")
    pid = store.parcels()[0]["id"]
    change_override(store, pid, 1, "2026-10-22T08:00:00Z")
    change_override(store, pid, 0, "2026-10-22T09:00:00Z")
    row = store.parcels()[0]
    assert not row["manual_collected"] and row["status"] == "collected"
    assert row["collected_at"] == "2026-08-21T09:00:00Z"


def test_recipient_phone_ids_union_actual_complete_numbers_on_one_waybill(store):
    store.import_phones([{"phone": "19900000001", "owner": "SYNTHETIC_A"},
                         {"phone": "19911110001", "owner": "SYNTHETIC_B"}])
    phones = {row["phone"]: row["id"] for row in store.query("SELECT id,phone FROM phones")}
    first, second, third = account(store), account(store, "fengchao"), account(store, "jd")
    save(store, first, "ONE", phone="19900000001")
    save(store, second, "TWO", phone="+8619911110001", phone_origin="recipient")
    save(store, third, "THREE", phone="199****0001")
    rows = store.parcels()
    assert len(rows) == 1 and rows[0]["recipient_phone_ids"] == sorted(phones.values())
    assert len(rows[0]["sources"]) == 3


@pytest.mark.parametrize("payload_phone", ["", "0001", "199****0001", "199••••0001", "19999990001"])
def test_recipient_phone_ids_never_use_login_number_mask_or_matching_tail(store, payload_phone):
    store.import_phones([{"phone": "19900000001", "owner": "SYNTHETIC_A"}])
    aid = store.add_account("cainiao", "SYNTHETIC_LOGIN", phone="19900000001")["id"]
    save(store, aid, "PARCEL", phone=payload_phone)
    row = store.parcels()[0]
    assert row["recipient_phone_ids"] == []


def test_actual_recipient_mapping_is_separate_from_account_phone_and_owner_display(store):
    store.import_phones([{"phone": "19900000001", "owner": "SYNTHETIC_A"},
                         {"phone": "18800000002", "owner": "SYNTHETIC_B"}])
    phones = {row["phone"]: row["id"] for row in store.query("SELECT id,phone FROM phones")}
    aid = store.add_account("cainiao", "SYNTHETIC_LOGIN", phone="19900000001")["id"]
    save(store, aid, "PARCEL", phone="18800000002")
    assert store.parcels()[0]["recipient_phone_ids"] == [phones["18800000002"]]


@pytest.mark.parametrize("origin,expected", [(None, False), ("account", False), ("recipient", True)])
def test_fengchao_phonebook_mapping_requires_explicit_recipient_origin(store, origin, expected):
    store.import_phones([{"phone": "19900000001", "owner": "SYNTHETIC_PHONEBOOK_OWNER"}])
    phone_id = store.query("SELECT id FROM phones")[0]["id"]
    aid = store.add_account("fengchao", "SYNTHETIC_LOGIN", owner="SYNTHETIC_ACCOUNT_OWNER", phone="19900000001")["id"]
    save(store, aid, "FC", phone="19900000001", **({"phone_origin": origin} if origin is not None else {}))
    if origin is None:
        # Explicit old persisted payload: missing provenance must stay unknown
        # even after the dataclass gains a default phone_origin field.
        row = store.query("SELECT payload FROM source_parcels WHERE account_id=?", (aid,))[0]
        raw = store.decode(row["payload"]);raw.pop("phone_origin", None)
        store.write("UPDATE source_parcels SET payload=? WHERE account_id=?", (store.encode(raw), aid))
    projected = store.parcels()[0]
    assert projected["recipient_phone_ids"] == ([phone_id] if expected else [])
    assert projected["owner_origin"] == ("phonebook" if expected else "account")
    assert projected["owner"] == ("SYNTHETIC_PHONEBOOK_OWNER" if expected else "SYNTHETIC_ACCOUNT_OWNER")
    assert projected["phone"]  # Display compatibility does not grant identity.


def test_observed_undo_and_new_positive_follow_operation_sequence_when_clock_moves_backwards(store):
    unknown, first, second, _, merged_id = marked_then_merged(store)
    change_override(store, merged_id, 0, "2026-10-22T07:59:59Z")
    assert not store.parcels()[0]["manual_collected"]
    change_override(store, merged_id, 1, "2026-10-22T07:59:58Z")
    assert store.parcels()[0]["manual_collected"]
    save(store, second, "KNOWN-B", carrier="SF")
    rows = {row["account_id"]: row for row in store.parcels()}
    assert rows[first]["manual_collected"] and not rows[unknown]["manual_collected"]


def test_atomic_manual_action_excludes_sync_between_identity_validation_and_override(store, monkeypatch):
    unknown, first, second, old_id, merged_id = marked_then_merged(store)
    # The attempted sync introduces a second carrier and real collected state.
    # It must wait until the user's exact old view has been validated and undone.
    reached, sync_started, release = Event(), Event(), Event()
    original_records = store._records

    def paused_records(kind):
        result = original_records(kind)
        if kind == "parcel" and not reached.is_set():
            reached.set()
            assert sync_started.wait(3)
            assert release.wait(3)
        return result

    monkeypatch.setattr(store, "_records", paused_records)

    def sync():
        sync_started.set()
        save(store, second, "KNOWN-B", carrier="SF", status="collected", collected_at="2026-08-21T09:00:00Z")

    with ThreadPoolExecutor(max_workers=2) as executor:
        manual = executor.submit(store.set_collected, merged_id, False)
        assert reached.wait(3)
        incoming = executor.submit(sync)
        assert sync_started.wait(3) and not incoming.done()
        release.set()
        assert manual.result(timeout=3) is True
        incoming.result(timeout=3)
    rows = {row["account_id"]: row for row in store.parcels()}
    assert rows[unknown]["id"] == old_id and not rows[unknown]["manual_collected"]
    assert not rows[first]["manual_collected"]
    assert rows[second]["status"] == "collected" and not rows[second]["manual_collected"]
    assert rows[second]["collected_at"] == "2026-08-21T09:00:00Z"


def test_atomic_action_rejects_stale_identity_and_undo_preserves_unordered_platform_conflict(store):
    unknown, first, second, old_id, merged_id = marked_then_merged(store)
    assert store.set_collected(old_id, False) is False
    assert len(store.query("SELECT * FROM overrides")) == 1
    save(store, first, "KNOWN-A", carrier="ZTO", status="collected", collected_at="2026-08-21T09:00:00Z", seen="2026-10-22T03:00:00Z")
    assert store.set_collected(merged_id, False) is True
    row = store.parcels()[0]
    assert not row["manual_collected"] and row["status"] == "pending"
    assert not row["collected_at"] and row["status_conflict"]
    assert any(source["status"] == "collected" for source in row["sources"])
