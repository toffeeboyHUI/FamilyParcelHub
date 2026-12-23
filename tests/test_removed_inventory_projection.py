"""Synthetic native-list removal is uncertainty, never physical completion."""
from copy import deepcopy
from dataclasses import replace

import pytest

import app.storage as storage
from app.providers.base import Parcel, SyncResult
from app.storage import Store
from app.source_scopes import INVENTORY_BASIS, inventory_observation_is_current, inventory_observation_was_removed
from app.mobile_feed import build_mobile_feed


RECEIVE, PICKUP = "assistant_receive", "assistant_pickup"
BEFORE, OBSERVED, AFTER = "2026-02-01T01:02:03+00:00", "2026-02-02T01:02:03+00:00", "2026-02-03T01:02:03+00:00"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    store = Store(tmp_path)
    aid = store.add_account("pdd", "合成查询账号")["id"]
    store.save_credentials(aid, {"synthetic": True})
    version = store.account(aid)["credentials_version"]
    item = Parcel("legacy:ONE", tracking_number="SYNTHETIC_WAYBILL_ONE", carrier="中通", status="pending",
        pickup_code="01-02-0034", location="合成驿站", title="合成商品",
        status_raw="合成包裹已暂存合成驿站，请及时领取",
        updated_at="2026-02-01 08:00:00", events=[{"time": "2026-02-01 08:00:00", "text": "合成包裹已暂存合成驿站，请及时领取"}])
    monkeypatch.setattr(storage, "now", lambda: BEFORE)
    assert store.success(aid, SyncResult([item]), expected_version=version)
    revision = store.configure_source_scopes(aid, [RECEIVE, PICKUP], expected_version=version)["revision"]
    receive = replace(item, source_id=RECEIVE + ":ONE", events=[], updated_at="", pickup_code="")
    assert store.success(aid, SyncResult([receive], complete=False, source_scope=RECEIVE),
        expected_version=version, expected_scope_revision=revision)
    monkeypatch.setattr(storage, "now", lambda: OBSERVED)
    pickup = replace(receive, source_id=PICKUP + ":ONE", pickup_code="取件码 01-02-0034")
    assert store.success(aid, SyncResult([pickup], source_scope=PICKUP,
        current_inventory_source_ids=(pickup.source_id,)), expected_version=version, expected_scope_revision=revision)
    monkeypatch.setattr(storage, "now", lambda: AFTER)
    context = dict(store=store, aid=aid, version=version, revision=revision, item=item, receive=receive, pickup=pickup)
    yield context
    context["store"].db.close()


def remove(context, *, complete=True):
    assert context["store"].success(context["aid"], SyncResult([], source_scope=PICKUP, complete=complete),
        expected_version=context["version"], expected_scope_revision=context["revision"])


def projected(context):
    row, = context["store"].parcels()
    return row


def test_later_complete_list_removal_moves_old_code_to_details_without_hiding_or_claiming_pickup(setup):
    remove(setup)
    before = deepcopy(setup["store"].query("SELECT * FROM source_parcels"))
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == "" and not row["manual_collected"]
    assert row["pickup_code"] == "" and row["pickup_code_source"] is None
    assert row["pickup_verification"]["kind"] == "receipt_uncertain"
    assert row["pickup_verification"]["label"] == "已移出待取清单 · 取走待确认"
    assert row["pickup_verification"]["event_time"] == "" and "完整待取清单" in row["pickup_verification"]["message"]
    assert {s["pickup_code"] for s in row["pickup_code_sources"]} == {"01-02-0034"}
    assert all(not source["eligible"] and not source["fallback_eligible"] for source in row["pickup_code_sources"])
    assert not any("_current_inventory_removed" in str(key) for key in row)
    assert setup["store"].query("SELECT * FROM source_parcels") == before


def test_a_fresh_current_pickup_observation_immediately_restores_current_code(setup, monkeypatch):
    remove(setup)
    assert projected(setup)["pickup_code"] == ""
    monkeypatch.setattr(storage, "now", lambda: "2026-02-04T01:02:03+00:00")
    item = setup["pickup"]
    assert setup["store"].success(setup["aid"], SyncResult([item], source_scope=PICKUP,
        current_inventory_source_ids=(item.source_id,)), expected_version=setup["version"], expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["status"] == "pending"
    assert row["pickup_verification"] is None


@pytest.mark.parametrize("failure", ["schema", "partial", "auth_expired", "verification_required", "network_error"])
def test_failure_or_partial_scope_cannot_revoke_old_code(setup, failure):
    remove(setup)
    if failure == "partial":
        remove(setup, complete=False)
    else:
        assert setup["store"].scope_failure(setup["aid"], PICKUP, failure, "合成失败", expected_version=setup["version"],
            expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


def test_partial_empty_list_has_no_absence_permission(setup):
    remove(setup, complete=False)
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


@pytest.mark.parametrize("provider", ["cainiao", "fengchao", "pdd"])
def test_current_other_platform_or_account_pickup_inventory_blocks_removal_classification(setup, provider):
    remove(setup)
    store = setup["store"]
    aid = store.add_account(provider, "合成另一查询账号")["id"]
    store.save_credentials(aid, {"synthetic": True})
    version = store.account(aid)["credentials_version"]
    item = replace(setup["item"], source_id="SYNTHETIC_OTHER_SOURCE")
    if provider == "pdd":
        revision = store.configure_source_scopes(aid, [PICKUP], expected_version=version)["revision"]
        item = replace(item, source_id=PICKUP + ":OTHER")
        assert store.success(aid, SyncResult([item], source_scope=PICKUP,
            current_inventory_source_ids=(item.source_id,)), expected_version=version, expected_scope_revision=revision)
    else:
        assert store.success(aid, SyncResult([item]), expected_version=version)
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


@pytest.mark.parametrize("provider", ["jd", "cainiao", "fengchao"])
@pytest.mark.parametrize("complete", [False, True])
def test_any_live_positive_pickup_including_partial_platform_results_blocks_list_removal(setup, provider, complete):
    remove(setup)
    store = setup["store"]
    aid = store.add_account(provider, "合成另一查询账号")["id"]
    store.save_credentials(aid, {"synthetic": True})
    version = store.account(aid)["credentials_version"]
    item = replace(setup["item"], source_id="SYNTHETIC_OTHER_SOURCE")
    assert store.success(aid, SyncResult([item], complete=complete), expected_version=version)
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


@pytest.mark.parametrize("dated", [False, True])
def test_fresh_assistant_receive_pending_blocks_older_native_list_absence(setup, monkeypatch, dated):
    remove(setup)
    monkeypatch.setattr(storage, "now", lambda: "2026-02-04T01:02:03+00:00")
    incoming = replace(setup["receive"], pickup_code="01-02-0034")
    if dated:
        incoming = replace(incoming, updated_at="2026-02-04 08:00:00",
            events=[{"time": "2026-02-04 08:00:00", "text": "合成包裹已到合成驿站，请领取"}])
    assert setup["store"].success(setup["aid"], SyncResult([incoming], complete=False, source_scope=RECEIVE),
        expected_version=setup["version"], expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


def test_same_clock_receive_positive_is_not_treated_as_older_cache(setup):
    remove(setup)
    incoming = replace(setup["receive"], pickup_code="01-02-0034")
    assert setup["store"].success(setup["aid"], SyncResult([incoming], complete=False, source_scope=RECEIVE),
        expected_version=setup["version"], expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


def test_known_later_waiting_event_in_old_retired_cache_blocks_list_removal(setup):
    store = setup["store"]
    row = store.query("SELECT * FROM source_parcels WHERE source_scope='' ")[0]
    payload = store.decode(row["payload"])
    payload["events"] = [{"time": "2026-02-04 08:00:00", "text": "合成包裹已到合成驿站，请领取"}]
    payload["updated_at"] = payload["events"][0]["time"]
    store.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
        (store.encode(payload), setup["aid"], payload["source_id"]))
    remove(setup)
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


def test_removed_inventory_cannot_revoke_same_waybills_different_explicit_live_order(setup):
    store = setup["store"]
    for scope, order in ((PICKUP, "SYNTHETIC_REMOVED_ORDER"), (RECEIVE, "SYNTHETIC_OTHER_ORDER")):
        row = store.query("SELECT * FROM source_parcels WHERE source_scope=?", (scope,))[0]
        payload = store.decode(row["payload"])
        payload["order_id"] = order
        store.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
            (store.encode(payload), setup["aid"], payload["source_id"]))
    remove(setup)
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


@pytest.mark.parametrize("change", [{"pickup_code": "99-88-7777"}, {"status": "in_transit", "pickup_code": ""},
    {"status": "exception", "pickup_code": ""}])
def test_contradictory_code_or_active_movement_never_loses_current_instruction(setup, change):
    remove(setup)
    receive = replace(setup["receive"], **change)
    assert setup["store"].success(setup["aid"], SyncResult([receive], source_scope=RECEIVE, complete=False),
        expected_version=setup["version"], expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["pickup_verification"] is None
    if "pickup_code" in change and change["pickup_code"]:
        assert row["pickup_code"] and row["pickup_code_conflict"]


def test_reauthorized_scope_cannot_apply_previous_auths_removal(setup):
    remove(setup)
    setup["store"].save_credentials(setup["aid"], {"synthetic": "updated"})
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


def test_a_paused_scope_cannot_apply_previous_complete_removal(setup):
    remove(setup)
    assert setup["store"].configure_source_scopes(setup["aid"], [RECEIVE], expected_version=setup["version"],
        expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


def test_ordinary_old_pending_row_without_controlled_inventory_marker_is_not_a_removal_witness(setup):
    store = setup["store"]
    row = store.query("SELECT * FROM source_parcels WHERE source_scope=?", (PICKUP,))[0]
    payload = store.decode(row["payload"])
    payload.pop("_scope_inventory_observation")
    store.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
        (store.encode(payload), setup["aid"], setup["pickup"].source_id))
    remove(setup)
    row = projected(setup)
    assert row["pickup_code"] == "01-02-0034" and row["pickup_verification"] is None


def witness():
    observation = {"basis": INVENTORY_BASIS, "account_id": "SYNTHETIC_ACCOUNT", "source_id": PICKUP + ":ONE",
        "source_scope": PICKUP, "credentials_version": 3, "scope_revision": 5, "observed_at": OBSERVED,
        "pending": {"pickup_code": "01-02-0034", "location": "合成驿站", "status_raw": "合成包裹待取", "updated_at": ""}}
    row = {"provider": "pdd", "account_id": observation["account_id"], "source_id": observation["source_id"],
        "source_scope": PICKUP, "account_enabled": 1, "scope_enabled": 1, "absent": 1, "scope_status": "ready",
        "current_auth_state": "authenticated", "current_auth_version": 3, "current_credentials_version": 3,
        "scope_credentials_version": 3, "current_scope_revision": 5, "scope_success_revision": 5,
        "seen_at": OBSERVED, "scope_last_success": AFTER}
    return row, observation


@pytest.mark.parametrize("change", [
    {"account_enabled": 0}, {"scope_enabled": 0}, {"absent": 0}, {"scope_status": "partial"},
    {"scope_status": "schema"}, {"scope_status": "syncing"}, {"current_auth_state": "expired"},
    {"current_auth_version": 2}, {"current_credentials_version": 4}, {"scope_credentials_version": 2},
    {"current_scope_revision": 6}, {"current_scope_revision": 4}, {"seen_at": BEFORE},
    {"scope_success_revision": -1}, {"scope_success_revision": 4}, {"scope_success_revision": None},
    {"scope_last_success": BEFORE}, {"scope_last_success": OBSERVED}, {"scope_last_success": ""},
    {"scope_last_success": "2026-02-03"}, {"scope_last_success": "malformed"},
    {"account_id": "SYNTHETIC_OTHER_ACCOUNT"}, {"source_scope": RECEIVE}, {"provider": "fengchao"},
])
def test_removal_witness_requires_exact_current_profile_revision_and_later_successful_own_scope_clock(change):
    row, observation = witness()
    assert inventory_observation_was_removed(row, observation)
    row.update(change)
    assert not inventory_observation_was_removed(row, observation)


def test_different_offset_ordering_uses_instants_without_exposing_a_physical_collection_time():
    row, observation = witness()
    row["scope_last_success"] = "2026-02-02T09:02:04+08:00"
    assert inventory_observation_was_removed(row, observation)
    row["scope_last_success"] = "2026-02-02T09:02:03+08:00"
    assert not inventory_observation_was_removed(row, observation)


@pytest.mark.parametrize("flag", ["status_conflict", "carrier_conflict", "owner_conflict", "pickup_code_conflict",
    "manual_override_needs_review", "trace_lifecycle_conflict", "manual_collected", "absent"])
def test_projection_never_overrides_existing_conflict_or_manual_decision(flag):
    parcel = {"status": "pending", "tracking_number_complete": True, "pickup_code": "01-02-0034", flag: True}
    before = deepcopy(parcel)
    assert storage._removed_inventory_projection(parcel, [{"_current_inventory_removed": True, "absent": True}]) is None
    assert parcel == before


def test_inventory_only_absent_history_does_not_create_an_unserializable_present_receipt_warning(setup):
    store = setup["store"]
    store.write("DELETE FROM source_parcels WHERE source_scope<>?", (PICKUP,))
    remove(setup)
    row = projected(setup)
    assert row["absent"] and row["pickup_code"] == "" and row["pickup_verification"] is None


def test_historical_inventory_can_witness_removal_only_after_current_revision_has_its_own_success():
    row, observation = witness()
    row["current_scope_revision"] = row["scope_success_revision"] = 6
    assert observation["scope_revision"] == 5
    assert inventory_observation_was_removed(row, observation)
    # Historical membership never regains positive current-code permission.
    row.update(absent=0, scope_last_success=OBSERVED)
    assert not inventory_observation_is_current(row, observation)


def test_changing_another_scope_cannot_relabel_an_old_ready_clock_as_current_revision_success(setup):
    remove(setup)
    store = setup["store"]
    assert projected(setup)["pickup_code"] == ""
    revision = store.configure_source_scopes(setup["aid"], [PICKUP], expected_version=setup["version"],
        expected_scope_revision=setup["revision"])["revision"]
    scope = next(row for row in store.source_scopes(setup["aid"]) if row["source_scope"] == PICKUP)
    assert scope["status"] == "ready" and scope["success_revision"] == setup["revision"] < revision
    assert projected(setup)["pickup_code"] == "01-02-0034"
    before = deepcopy(store.query("SELECT * FROM account_source_scopes"))
    assert not store.success(setup["aid"], SyncResult([], source_scope=PICKUP), expected_version=setup["version"],
        expected_scope_revision=setup["revision"])
    assert store.query("SELECT * FROM account_source_scopes") == before
    assert store.success(setup["aid"], SyncResult([], source_scope=PICKUP), expected_version=setup["version"],
        expected_scope_revision=revision)
    assert projected(setup)["pickup_code"] == ""
    assert projected(setup)["pickup_verification"]["kind"] == "receipt_uncertain"


def test_account_pause_resume_requires_new_complete_success_but_not_reappearance_of_old_inventory(setup):
    remove(setup)
    store = setup["store"]
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (setup["aid"],))
    store.write("UPDATE accounts SET enabled=1 WHERE id=?", (setup["aid"],))
    revision = store.account(setup["aid"])["source_scope_revision"]
    assert revision == setup["revision"] + 2
    assert projected(setup)["pickup_code"] == "01-02-0034"
    assert store.success(setup["aid"], SyncResult([], source_scope=PICKUP), expected_version=setup["version"],
        expected_scope_revision=revision)
    row = projected(setup)
    assert row["pickup_code"] == "" and row["status"] == "pending" and not row["manual_collected"]
    assert row["pickup_verification"]["kind"] == "receipt_uncertain" and row["collected_at"] == ""


def test_scope_success_revision_migration_never_backfills_existing_ready_success_or_touches_history(setup):
    remove(setup)
    store = setup["store"]
    before = deepcopy(store.query("SELECT * FROM source_parcels"))
    root = store.root
    store.write("ALTER TABLE account_source_scopes DROP COLUMN success_revision")
    store.db.close()
    store = setup["store"] = Store(root)
    scopes = store.source_scopes(setup["aid"])
    assert all(row["success_revision"] == -1 for row in scopes)
    assert next(row for row in scopes if row["source_scope"] == PICKUP)["status"] == "ready"
    assert store.query("SELECT * FROM source_parcels") == before
    assert projected(setup)["pickup_code"] == "01-02-0034"
    assert store.success(setup["aid"], SyncResult([], source_scope=PICKUP), expected_version=setup["version"],
        expected_scope_revision=setup["revision"])
    assert projected(setup)["pickup_code"] == ""
    assert store.query("SELECT * FROM source_parcels") == before


def test_private_scope_success_revision_and_negative_witness_do_not_leak_to_web_or_mobile(setup):
    remove(setup)
    store = setup["store"]
    parcels, accounts = store.parcels(), store.accounts()
    assert all("success_revision" not in row for account in accounts for row in account.get("source_scopes", []))
    assert all("_current_inventory_removed" not in key for parcel in parcels for key in parcel)
    mobile = build_mobile_feed({"parcels": parcels, "accounts": accounts, "phones": []})
    assert mobile["parcels"][0]["pickup_code"] == ""
    assert mobile["parcels"][0]["pickup_verification"] == parcels[0]["pickup_verification"]
