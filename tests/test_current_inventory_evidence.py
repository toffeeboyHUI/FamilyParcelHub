"""Synthetic native inventory permission, history and freshness regressions."""
from dataclasses import asdict, replace
import copy
import json

import pytest
import app.storage as storage
from app.mobile_feed import build_mobile_feed
from app.providers.base import SyncResult
from app.source_scopes import INVENTORY_MARKER, INVENTORY_BASIS
from test_source_scope_foundation import (hub, account, config, parcel, save, protected,
    PICKUP, RECEIVE, OLD, NEW, WITHDRAWN, PENDING)


@pytest.fixture
def inventory(hub, monkeypatch):
    monkeypatch.setattr(storage, "now", lambda: NEW)
    aid, version = account(hub)
    revision = config(hub, aid, version, [PICKUP, RECEIVE])
    return hub, aid, version, revision


def snapshot(hub, aid, version, revision, rows, *, ids=None, complete=True, scope=PICKUP):
    return hub.success(aid, SyncResult(rows, complete=complete, source_scope=scope,
        current_inventory_source_ids=tuple(p.source_id for p in rows) if ids is None else ids),
        expected_version=version, expected_scope_revision=revision)


def taken(scope=PICKUP, **changes):
    return parcel(scope, status="collected", pickup_code="", updated_at=WITHDRAWN["time"],
        collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN], **changes)


def waiting(scope=PICKUP, **changes):
    return parcel(scope, updated_at="", events=[], status_raw="合成：当前待取清单仍有此件",
                  pickup_code="SYNTHETIC-FRESH-CODE", **changes)


def decoded(hub, source_id):
    return hub.decode(hub.query("SELECT payload FROM source_parcels WHERE source_id=?", (source_id,))[0]["payload"])


def conflict(row, code="SYNTHETIC-FRESH-CODE"):
    assert row["status"] == "pending" and row["pickup_code"] == code
    assert row["needs_review"] and row["status_conflict"] and row["pickup_code_needs_review"]
    assert row["pickup_verification"]["kind"] == "receipt_uncertain"
    assert row["pickup_verification"]["label"] == "平台仍显示待取，与历史取走记录冲突"
    assert row["pickup_verification"]["event_time"] == ""
    assert row["collected_at"] == ""
    assert INVENTORY_MARKER not in json.dumps(row, ensure_ascii=False)
    assert not any(key.startswith("_inventory") or key == "_current_inventory" for key in row)


@pytest.mark.parametrize("physical_time", ["", "2026-01-01 10:00:00", PENDING["time"]])
def test_same_source_preserves_canonical_taken_and_raw_native_instruction(inventory, physical_time):
    hub, aid, version, revision = inventory
    old = taken()
    assert save(hub, aid, version, revision, PICKUP, [old])
    new = replace(waiting(), updated_at=physical_time,
                  events=[{**PENDING, "time": physical_time}] if physical_time else [])
    assert snapshot(hub, aid, version, revision, [new])
    raw = decoded(hub, new.source_id)
    assert raw["status"] == "collected" and raw["collected_at"] == WITHDRAWN["time"]
    marker = raw[INVENTORY_MARKER]
    assert marker["pending"]["pickup_code"] == new.pickup_code
    assert marker["basis"] == INVENTORY_BASIS and marker["observed_at"] == NEW
    row = hub.parcels()[0]
    conflict(row)
    assert row["updated_at"] == physical_time
    assert any(e["text"] == WITHDRAWN["text"] for e in row["events"])
    assert not any(e.get("time") == NEW for e in row["events"])
    assert row["seen_at"] == NEW


@pytest.mark.parametrize("other_scope", [RECEIVE, ""])
@pytest.mark.parametrize("retired", [False, True])
def test_fresh_inventory_conflicts_with_other_scope_taken_even_retired(inventory, other_scope, retired):
    hub, aid, version, revision = inventory
    if other_scope == "":
        revision = config(hub, aid, version, ["", PICKUP, RECEIVE], revision)
    assert save(hub, aid, version, revision, other_scope, [taken(other_scope)])
    if retired:
        revision = config(hub, aid, version, [PICKUP], revision)
    assert snapshot(hub, aid, version, revision, [waiting()])
    row = hub.parcels()[0]
    conflict(row)
    assert any(e["text"] == WITHDRAWN["text"] for e in row["events"])


@pytest.mark.parametrize("provider", ["fengchao", "cainiao", "jd", "pdd"])
def test_other_platform_or_account_terminal_remains_visible_conflict(inventory, provider):
    hub, aid, version, revision = inventory
    other, other_version = account(hub, provider)
    assert hub.success(other, SyncResult([taken("")]), expected_version=other_version)
    assert snapshot(hub, aid, version, revision, [waiting()])
    conflict(hub.parcels()[0])


@pytest.mark.parametrize("operation", ["partial", "same_second_unmarked", "pause", "pause_resume",
    "reconfigure_other_scope", "reauth", "global_failure", "scope_failure"])
def test_expired_inventory_permission_cannot_reopen_known_taken(inventory, operation):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    conflict(hub.parcels()[0])
    if operation in {"partial", "same_second_unmarked"}:
        assert save(hub, aid, version, revision, PICKUP, [waiting()], complete=operation != "partial")
        assert INVENTORY_MARKER not in decoded(hub, waiting().source_id)
    elif operation in {"pause", "pause_resume", "reconfigure_other_scope"}:
        active = [RECEIVE] if operation != "reconfigure_other_scope" else [PICKUP]
        revision = config(hub, aid, version, active, revision)
        if operation == "pause_resume":
            revision = config(hub, aid, version, [RECEIVE, PICKUP], revision)
    elif operation == "reauth":
        assert hub.save_credentials(aid, {"synthetic": "new-generation"}, expected_version=version, confirmed=True)
    elif operation == "global_failure":
        assert hub.failure(aid, "auth_expired", "合成：授权失效", expected_version=version)
    else:
        assert hub.scope_failure(aid, PICKUP, "network_error", "合成：来源联网失败",
            expected_version=version, expected_scope_revision=revision)
    row = (hub.account_history(aid)["parcels"] if operation == "pause" else hub.parcels())[0]
    assert row["status"] == "collected" and row["pickup_code"] == ""
    assert row["collected_at"] == WITHDRAWN["time"]
    assert row["pickup_verification"] is None


def test_other_scope_complete_does_not_revoke_inventory_or_borrow_clock(inventory, monkeypatch):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    before = copy.deepcopy(decoded(hub, waiting().source_id))
    monkeypatch.setattr(storage, "now", lambda: "2026-10-24T04:05:06+00:00")
    assert save(hub, aid, version, revision, RECEIVE, [])
    conflict(hub.parcels()[0])
    assert decoded(hub, waiting().source_id) == before
    assert next(s for s in hub.source_scopes(aid) if s["source_scope"] == PICKUP)["last_success"] == NEW


@pytest.mark.parametrize("has_old_taken", [False, True])
def test_missing_inventory_is_not_pickup_but_old_taken_still_blocks_stale_other_scope(inventory, has_old_taken):
    hub, aid, version, revision = inventory
    if has_old_taken:
        assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    assert save(hub, aid, version, revision, RECEIVE, [waiting(RECEIVE)])
    assert snapshot(hub, aid, version, revision, [], ids=())
    rows = hub.query("SELECT source_scope,absent FROM source_parcels")
    assert {r["source_scope"]: r["absent"] for r in rows} == {PICKUP: 1, RECEIVE: 0}
    row = hub.parcels()[0]
    if has_old_taken:
        assert row["status"] == "collected" and row["collected_at"] == WITHDRAWN["time"]
    else:
        assert row["status"] == "pending" and not row["collected_at"]
        assert not any("取走" in e.get("text", "") for e in row["events"])


@pytest.mark.parametrize("physical_time", [PENDING["time"], WITHDRAWN["time"]])
def test_later_or_equal_real_physical_activity_not_hidden_after_inventory_missing(inventory, physical_time):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    active = replace(waiting(RECEIVE), updated_at=physical_time,
        events=[{**PENDING, "time": physical_time}])
    assert save(hub, aid, version, revision, RECEIVE, [active])
    assert snapshot(hub, aid, version, revision, [], ids=())
    assert hub.parcels()[0]["status"] == "pending"


def test_new_physical_redelivery_remains_pending_when_permission_invalidates(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    new = replace(waiting(), updated_at=PENDING["time"], status_raw="合成：已撤回签收，重新配送至驿站待取",
        events=[{"time": PENDING["time"], "text": "合成：已撤回签收，重新配送至驿站待取"}])
    assert snapshot(hub, aid, version, revision, [new])
    assert save(hub, aid, version, revision, PICKUP, [new])
    row = hub.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == new.pickup_code


def test_manual_collected_remains_manual_and_does_not_get_inventory_warning(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    row = hub.parcels()[0]
    hub.set_collected(row["id"], True)
    row = hub.parcels()[0]
    assert row["status"] == "collected" and row["manual_collected"] and not row["pickup_code"]
    assert row["pickup_verification"] is None


@pytest.mark.parametrize("change", [{"order_id": "SYNTHETIC_NEW_ORDER"},
    {"carrier": "韵达"}, {"tracking_number": "SYNTHETIC_OTHER_WAYBILL"}])
def test_same_source_identity_collision_rejects_before_mutating_any_row(inventory, change):
    hub, aid, version, revision = inventory
    old = taken(order_id="SYNTHETIC_OLD_ORDER")
    assert save(hub, aid, version, revision, PICKUP, [old])
    before = protected(hub)
    with pytest.raises(ValueError, match="identity changed"):
        snapshot(hub, aid, version, revision, [replace(waiting(order_id=old.order_id), **change)])
    assert protected(hub) == before


def test_different_explicit_order_ids_across_scope_do_not_hide_new_native_item(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, RECEIVE, [taken(RECEIVE, order_id="SYNTHETIC_OLD_ORDER")])
    assert snapshot(hub, aid, version, revision, [waiting(order_id="SYNTHETIC_NEW_ORDER")])
    conflict(hub.parcels()[0])


@pytest.mark.parametrize("change", [{"tracking_number": "SYNTHETIC_DISTINCT_WAYBILL"}, {"carrier": "韵达"}])
def test_unrelated_identity_cannot_borrow_inventory_privilege(inventory, change):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, RECEIVE, [taken(RECEIVE)])
    assert snapshot(hub, aid, version, revision, [replace(waiting(), **change)])
    rows = hub.parcels()
    assert len(rows) == 2 and {p["status"] for p in rows} == {"collected", "pending"}
    assert all(p["pickup_verification"] is None for p in rows)


@pytest.mark.parametrize("bad_ids", [["assistant_pickup:SOURCE"], ("missing",),
    ("assistant_pickup:SOURCE", "assistant_pickup:SOURCE"), (True,), "assistant_pickup:SOURCE"])
def test_invalid_inventory_ids_are_atomic(inventory, bad_ids):
    hub, aid, version, revision = inventory
    before = protected(hub)
    with pytest.raises(ValueError):
        snapshot(hub, aid, version, revision, [waiting()], ids=bad_ids)
    assert protected(hub) == before


@pytest.mark.parametrize("change", [{"status": "collected"}, {"record_kind": "order"},
    {"pickup_code": "x" * 129}, {"status_raw": "x" * 4001}])
def test_selected_inventory_row_must_be_bounded_pending_parcel(inventory, change):
    hub, aid, version, revision = inventory
    before = protected(hub)
    with pytest.raises(ValueError):
        snapshot(hub, aid, version, revision, [replace(waiting(), **change)])
    assert protected(hub) == before


@pytest.mark.parametrize("scope,complete", [(RECEIVE, True), ("", True), (PICKUP, False)])
def test_inventory_permission_is_not_granted_by_ordinary_scope_or_partial(inventory, scope, complete):
    hub, aid, version, revision = inventory
    if scope == "":
        revision = config(hub, aid, version, ["", RECEIVE, PICKUP], revision)
    before = protected(hub)
    with pytest.raises(ValueError):
        snapshot(hub, aid, version, revision, [waiting(scope)], scope=scope, complete=complete)
    assert protected(hub) == before


def test_default_syncresult_contract_and_unmarked_native_scope_remain_a2(inventory):
    hub, aid, version, revision = inventory
    assert SyncResult([]).current_inventory_source_ids == ()
    assert "current_inventory_source_ids" not in asdict(waiting())
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert save(hub, aid, version, revision, PICKUP, [waiting()])
    row = hub.parcels()[0]
    assert row["status"] == "collected" and row["pickup_verification"] is None
    assert INVENTORY_MARKER not in decoded(hub, waiting().source_id)


def test_inventory_prefers_current_code_but_does_not_manufacture_logistics_time(inventory):
    hub, aid, version, revision = inventory
    old = replace(waiting(RECEIVE), updated_at=PENDING["time"], pickup_code="OLD-RECEIVE-CODE")
    assert save(hub, aid, version, revision, RECEIVE, [old])
    assert snapshot(hub, aid, version, revision, [waiting()])
    row = hub.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == waiting().pickup_code
    assert row["pickup_code_source"]["source_id"] == waiting().source_id
    assert NEW not in {row["updated_at"], row["collected_at"]}


def test_outer_transaction_rollback_and_revision_cas_cannot_leave_marker(inventory):
    hub, aid, version, revision = inventory
    before = protected(hub)
    hub.db.execute("BEGIN")
    assert snapshot(hub, aid, version, revision, [waiting()])
    hub.db.rollback()
    assert protected(hub) == before
    assert snapshot(hub, aid, version, revision - 1, [waiting()]) is False
    assert protected(hub) == before


@pytest.mark.parametrize("field,value", [("account_id", "SYNTHETIC_OTHER_ACCOUNT"),
    ("source_id", "assistant_pickup:SYNTHETIC_OTHER_SOURCE"), ("source_scope", RECEIVE),
    ("basis", "unverified"), ("credentials_version", True), ("scope_revision", True),
    ("observed_at", OLD), ("credentials_version", 999), ("scope_revision", 999)])
def test_marker_binding_or_freshness_mismatch_cannot_override_terminal(inventory, field, value):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    conflict(hub.parcels()[0])  # Seed the projection cache before a maintenance write.
    raw = decoded(hub, waiting().source_id)
    raw[INVENTORY_MARKER][field] = value
    hub.write("UPDATE source_parcels SET payload=? WHERE source_id=?", (hub.encode(raw), waiting().source_id))
    row = hub.parcels()[0]
    assert row["status"] == "collected" and not row["pickup_code"]
    assert row["pickup_verification"] is None
    assert INVENTORY_MARKER not in json.dumps(row)


def test_parent_disabled_rejects_new_observation_and_keeps_history_only_terminal(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    hub.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    before = protected(hub)
    assert snapshot(hub, aid, version, revision, [waiting()]) is False
    assert protected(hub) == before
    assert not hub.parcels()
    row = hub.account_history(aid)["parcels"][0]
    assert row["status"] == "collected" and not row["pickup_code"]


def test_partial_with_no_row_cannot_leave_previous_marker_current(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    assert save(hub, aid, version, revision, PICKUP, [], complete=False)
    row = hub.parcels()[0]
    assert row["status"] == "collected" and not row["pickup_code"]
    assert INVENTORY_MARKER in decoded(hub, waiting().source_id)  # Archived only; not a current vote.


def test_global_failure_then_only_receive_recovery_cannot_revive_old_inventory(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    assert hub.failure(aid, "auth_expired", "合成：失效", expected_version=version)
    assert save(hub, aid, version, revision, RECEIVE, [waiting(RECEIVE)])
    row = hub.parcels()[0]
    assert row["status"] == "collected" and not row["pickup_code"]
    assert next(s for s in hub.source_scopes(aid) if s["source_scope"] == PICKUP)["status"] == "not_queried"


def test_full_native_reobservation_after_empty_reasserts_only_visible_conflict(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    assert snapshot(hub, aid, version, revision, [], ids=())
    assert hub.parcels()[0]["status"] == "collected"
    assert snapshot(hub, aid, version, revision, [waiting()])
    conflict(hub.parcels()[0])
    assert decoded(hub, waiting().source_id)["collected_at"] == WITHDRAWN["time"]


def test_current_inventory_conflict_does_not_inherit_retired_query_suspension(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, RECEIVE, [taken(RECEIVE)])
    revision = config(hub, aid, version, [PICKUP], revision)
    assert snapshot(hub, aid, version, revision, [waiting()])
    row = hub.parcels()[0]
    conflict(row)
    assert row["source_scope"] == PICKUP and row["source_scope_enabled"]
    assert row["source_scope_status"] == "ready" and not row["query_suspended"]
    assert row["query_suspended_message"] == ""


def test_multiple_native_items_are_explicitly_selected_not_implicitly_whole_scope(inventory):
    hub, aid, version, revision = inventory
    first, second = taken(), replace(taken(), source_id=PICKUP + ":SECOND", tracking_number="SYNTHETIC_SECOND_WAYBILL")
    assert save(hub, aid, version, revision, PICKUP, [first, second])
    new_second = replace(waiting(), source_id=second.source_id, tracking_number=second.tracking_number)
    assert snapshot(hub, aid, version, revision, [waiting(), new_second], ids=(waiting().source_id,))
    rows = {r["tracking_number"]: r for r in hub.parcels()}
    conflict(rows[first.tracking_number])
    assert rows[second.tracking_number]["status"] == "collected"
    assert INVENTORY_MARKER not in decoded(hub, second.source_id)


@pytest.mark.parametrize("waybill", ["", "***345", "UNKNOWN", "SYNTHETIC_ORDER"])
def test_missing_or_nonphysical_waybill_cannot_erase_old_terminal(inventory, waybill):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    before = protected(hub)
    item = replace(waiting(), tracking_number=waybill, order_id="SYNTHETIC_ORDER")
    with pytest.raises(ValueError, match="complete physical waybill"):
        snapshot(hub, aid, version, revision, [item])
    assert protected(hub) == before
    assert hub.parcels()[0]["status"] == "collected"


def test_parent_disable_enable_revokes_inventory_and_rejects_old_inflight_revision(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    prior_scopes = hub.source_scopes(aid)
    prior_credentials = hub.account(aid, secret=True)["credentials"]
    hub.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    hub.write("UPDATE accounts SET enabled=1 WHERE id=?", (aid,))
    row = hub.parcels()[0]
    assert row["status"] == "collected" and not row["pickup_code"]
    assert hub.account(aid)["source_scope_revision"] == revision + 2
    assert hub.account(aid, secret=True)["credentials"] == prior_credentials
    for old, new in zip(prior_scopes, hub.source_scopes(aid)):
        assert new["last_success"] == old["last_success"] and new["last_attempt"] == old["last_attempt"]
        assert new["status"] == "not_queried"
    before = protected(hub)
    assert snapshot(hub, aid, version, revision, [waiting()]) is False
    assert protected(hub) == before
    assert snapshot(hub, aid, version, revision + 2, [waiting()])
    conflict(hub.parcels()[0])


def test_parent_enabled_same_value_leaves_revision_and_observation_unchanged(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    hub.write("UPDATE accounts SET enabled=1 WHERE id=?", (aid,))
    assert hub.account(aid)["source_scope_revision"] == revision
    conflict(hub.parcels()[0])


def test_parent_toggle_trigger_rolls_back_with_outer_transaction(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    before = protected(hub)
    hub.db.execute("BEGIN")
    hub.db.execute("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    assert hub.account(aid)["source_scope_revision"] == revision + 1
    hub.db.rollback()
    assert protected(hub) == before
    conflict(hub.parcels()[0])


def test_second_connection_toggle_invalidates_cached_inventory_projection(inventory):
    hub, aid, version, revision = inventory
    assert save(hub, aid, version, revision, PICKUP, [taken()])
    assert snapshot(hub, aid, version, revision, [waiting()])
    conflict(hub.parcels()[0])
    other = storage.Store(hub.root)
    try:
        other.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
        other.write("UPDATE accounts SET enabled=1 WHERE id=?", (aid,))
    finally:
        other.db.close()
    row = hub.parcels()[0]
    assert row["status"] == "collected" and not row["pickup_code"]
    assert row["pickup_verification"] is None


def test_unconfigured_parent_toggle_keeps_legacy_status_and_revision(hub):
    aid, version = account(hub, "fengchao")
    assert hub.success(aid, SyncResult([parcel()]), expected_version=version)
    old = hub.account(aid, secret=True)
    hub.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    hub.write("UPDATE accounts SET enabled=1 WHERE id=?", (aid,))
    new = hub.account(aid, secret=True)
    assert "source_scope_revision" not in new
    assert {key: old[key] for key in old if key != "enabled"} == {key: new[key] for key in new if key != "enabled"}
    assert not hub.query("SELECT * FROM account_source_scopes")


@pytest.mark.parametrize("other_order", ["", "SYNTHETIC_SHARED_ORDER"])
def test_new_native_source_after_old_absent_taken_keeps_live_projection_and_mobile_warning(inventory, other_order, monkeypatch):
    hub, aid, version, revision = inventory
    old = taken(order_id=other_order)
    assert save(hub, aid, version, revision, PICKUP, [old])
    assert snapshot(hub, aid, version, revision, [waiting(order_id=other_order)])
    assert snapshot(hub, aid, version, revision, [], ids=())
    later_query = "2026-10-24T04:05:06+00:00"
    monkeypatch.setattr(storage, "now", lambda: later_query)
    new = replace(waiting(order_id=other_order), source_id=PICKUP + ":NEW_NATIVE_ROW")
    assert snapshot(hub, aid, version, revision, [new])
    row = hub.parcels()[0]
    conflict(row)
    assert row["source_id"] == new.source_id and not row["absent"]
    assert row["account_status"] == "ready" and row["source_scope_status"] == "ready"
    assert row["source_scope"] == PICKUP and row["source_scope_enabled"]
    assert row["seen_at"] == row["last_success"] == later_query
    assert not row["query_suspended"] and row["query_suspended_message"] == ""
    assert row.get("completion_origin", "") == row.get("completion_basis", "") == ""
    feed = build_mobile_feed({"parcels": [row], "accounts": hub.accounts(), "phones": []})
    mobile = feed["parcels"][0]
    conflict(mobile)
    assert not mobile["absent"] and mobile["pickup_code"] == new.pickup_code
    assert any(e["text"] == WITHDRAWN["text"] for e in mobile["events"])
    assert decoded(hub, old.source_id)["collected_at"] == WITHDRAWN["time"]
