"""Synthetic dated withdrawal resolves only a superseded RECEIVE cache."""
from copy import deepcopy
from dataclasses import replace

import pytest

import app.storage as storage
from app.providers.base import SyncResult
from app.providers.pinduoduo import transport_completion_kind
from test_removed_inventory_projection import setup, remove, projected, RECEIVE, PICKUP


WITHDRAWAL = {"time": "2026-02-02 12:00:00", "text": "合成：收件人已从代收点取出签收"}


def supplement(context, events=None, **changes):
    store = context["store"]
    source = store.add_account("cainiao", "合成只读物流补查")["id"]
    store.save_credentials(source, {"synthetic": True})
    before = projected(context)
    args = dict(parcel_id=before["id"], tracking_number=before["tracking_number"], carrier=before["carrier"],
        anchor_account_id=before["account_id"], anchor_source_id=before["source_id"], query_account_id=source,
        expected_version=store.account(source)["credentials_version"], events=[WITHDRAWAL] if events is None else events)
    args.update(changes)
    return store.save_supplemental_trace(**args)


def test_bound_dated_recipient_withdrawal_finishes_removed_inventory_despite_old_undated_receive(setup):
    remove(setup)
    before = projected(setup)
    assert before["pickup_verification"]["kind"] == "receipt_uncertain"
    sources = deepcopy(setup["store"].query("SELECT * FROM source_parcels"))
    overrides = deepcopy(setup["store"].query("SELECT * FROM overrides"))
    assert transport_completion_kind(WITHDRAWAL) == "recipient_withdrawal"
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"]
    assert row["updated_at"] == WITHDRAWAL["time"] and row["completion_origin"] == "recipient_withdrawal"
    assert row["pickup_code"] == "" and row["pickup_verification"] is None
    assert not row["manual_collected"] and not row["status_conflict"]
    assert row["status_raw"] == WITHDRAWAL["text"] and len(row["trace_sources"]) == 1
    assert setup["store"].query("SELECT * FROM source_parcels") == sources
    assert setup["store"].query("SELECT * FROM overrides") == overrides


@pytest.mark.parametrize("text", [
    "合成：代收点已投递，收件人凭取件码在合成驿站领取",
    "合成：包裹已签收", "合成：您的快件已送达", "合成：快递员已取件",
    "合成：尚未取出签收", "合成：取件失败，尚未领取",
])
def test_generic_carrier_receipt_proxy_storage_or_negated_withdrawal_never_uses_the_exception(setup, text):
    remove(setup)
    event = {**WITHDRAWAL, "text": text}
    assert transport_completion_kind(event) != "recipient_withdrawal"
    assert supplement(setup, events=[event])
    row = projected(setup)
    assert row["status"] != "collected" and row["collected_at"] == "" and not row["manual_collected"]
    if "代收点已投递" in text:
        assert row["pickup_code"] == "" and row["pickup_verification"]["kind"] == "receipt_uncertain"


@pytest.mark.parametrize("provider", ["jd", "cainiao", "fengchao"])
@pytest.mark.parametrize("complete", [False, True])
def test_another_current_positive_even_partial_platform_result_prevents_collection(setup, provider, complete):
    remove(setup)
    store = setup["store"]
    aid = store.add_account(provider, "合成另一个当前待取来源")["id"]
    store.save_credentials(aid, {"synthetic": True})
    assert store.success(aid, SyncResult([replace(setup["item"], source_id="SYNTHETIC_OTHER")], complete=complete),
        expected_version=store.account(aid)["credentials_version"])
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == "" and row["pickup_code"]


@pytest.mark.parametrize("seen", ["2026-02-02T04:00:00+00:00", "2026-02-02T05:00:00+00:00"])
def test_undated_receive_observed_at_or_after_real_collection_cannot_be_ignored(setup, monkeypatch, seen):
    remove(setup)
    monkeypatch.setattr(storage, "now", lambda: seen)
    assert setup["store"].success(setup["aid"], SyncResult([setup["receive"]], complete=False, source_scope=RECEIVE),
        expected_version=setup["version"], expected_scope_revision=setup["revision"])
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == "" and row["pickup_code"]


@pytest.mark.parametrize("date", ["2026-02-02 12:00:00", "2026-02-02 12:00:01"])
@pytest.mark.parametrize("known", [True, False])
def test_equal_or_later_real_node_in_mixed_undated_receive_history_blocks_collection(setup, date, known):
    store = setup["store"]
    raw = store.query("SELECT * FROM source_parcels WHERE source_scope=?", (RECEIVE,))[0]
    payload = store.decode(raw["payload"])
    payload["events"] = [{"time": "", "text": "合成未注明时点的站点摘要"},
        {"time": date, "text": "合成包裹已暂存合成驿站，请领取" if known else "合成未识别的运输说明"}]
    store.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
        (store.encode(payload), setup["aid"], payload["source_id"]))
    remove(setup)
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == ""
    assert row["pickup_code"] or row["pickup_verification"]["kind"] == "receipt_uncertain"


@pytest.mark.parametrize("failure", ["schema", "upstream_error", "auth_expired", "verification_required", "network_error"])
def test_a_later_scope_failure_cannot_resurrect_a_proven_dated_withdrawal(setup, failure):
    remove(setup)
    assert supplement(setup)
    assert projected(setup)["status"] == "collected"
    assert setup["store"].scope_failure(setup["aid"], PICKUP, failure, "合成失败", expected_version=setup["version"],
        expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"] and row["pickup_code"] == ""


def test_current_native_pickup_reappearance_prevents_collection(setup, monkeypatch):
    remove(setup)
    monkeypatch.setattr(storage, "now", lambda: "2026-02-04T01:02:03+00:00")
    item = setup["pickup"]
    assert setup["store"].success(setup["aid"], SyncResult([item], source_scope=PICKUP,
        current_inventory_source_ids=(item.source_id,)), expected_version=setup["version"], expected_scope_revision=setup["revision"])
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == "" and row["pickup_code"]


def test_different_explicit_live_order_cannot_use_another_orders_removed_list_witness(setup):
    store = setup["store"]
    for scope, order in ((PICKUP, "SYNTHETIC_REMOVED_ORDER"), (RECEIVE, "SYNTHETIC_OTHER_ORDER")):
        raw = store.query("SELECT * FROM source_parcels WHERE source_scope=?", (scope,))[0]
        payload = store.decode(raw["payload"]); payload["order_id"] = order
        store.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
            (store.encode(payload), setup["aid"], payload["source_id"]))
    remove(setup)
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == "" and row["pickup_code"]


@pytest.mark.parametrize("change", [{"tracking_number": "SYNTHETIC_UNRELATED_WAYBILL"}, {"carrier": "韵达"},
                                    {"anchor_source_id": "SYNTHETIC_UNRELATED_SOURCE"}])
def test_unbound_or_wrong_physical_supplement_never_supplies_collection_evidence(setup, change):
    remove(setup)
    assert not supplement(setup, **change)
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == ""
    assert row["pickup_verification"]["kind"] == "receipt_uncertain"


def test_trace_provenance_title_without_bound_event_does_not_grant_the_exception(setup, monkeypatch):
    remove(setup)
    assert supplement(setup)
    original = storage._reconcile_transport_completion
    def discard_bound_events(parcel, parts, **kwargs):
        assert kwargs["bound_trace_events"] and parcel["trace_sources"]
        kwargs["bound_trace_events"] = ()
        return original(parcel, parts, **kwargs)
    monkeypatch.setattr(storage, "_reconcile_transport_completion", discard_bound_events)
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == "" and row["pickup_code"]


@pytest.mark.parametrize("flag", ["status_conflict", "carrier_conflict", "owner_conflict", "pickup_code_conflict",
    "manual_override_needs_review", "trace_lifecycle_conflict", "manual_collected"])
def test_the_same_ambiguity_guards_protect_withdrawal_resolution(flag):
    def example():
        parcel = {"status": "pending", "tracking_number_complete": True, "absent": False,
            "pickup_code": "01-02-0034", "events": [WITHDRAWAL], "collected_at": ""}
        receive = {"provider": "pdd", "account_id": "SYNTHETIC_ACCOUNT", "source_id": RECEIVE + ":ONE",
            "source_scope": RECEIVE, "status": "pending", "absent": False, "query_suspended": False,
            "seen_at": "2026-02-01T01:02:03+00:00", "events": [], "updated_at": "", "status_raw": "合成旧待取",
            "order_id": ""}
        removed = {**receive, "source_id": PICKUP + ":ONE", "source_scope": PICKUP, "absent": True,
            "_current_inventory_removed": True, "_current_inventory_removed_at": "2026-02-03T01:02:03+00:00",
            "_historical_inventory_removed": True}
        return parcel, [receive, removed]
    parcel, parts = example()
    storage._reconcile_transport_completion(parcel, parts, bound_trace_events=[WITHDRAWAL])
    assert parcel["status"] == "collected"
    parcel, parts = example(); parcel[flag] = True
    storage._reconcile_transport_completion(parcel, parts, bound_trace_events=[WITHDRAWAL])
    assert parcel["status"] == "pending" and parcel["collected_at"] == ""


@pytest.mark.parametrize("failure", ["schema", "network_error", "auth_expired", "verification_required"])
def test_account_failure_preserves_proven_physical_collection_without_current_inventory_permission(setup, failure):
    remove(setup); assert supplement(setup)
    assert projected(setup)["status"] == "collected"
    assert setup["store"].failure(setup["aid"], failure, "合成账号失败", expected_version=setup["version"])
    row = projected(setup)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"] and not row["pickup_code"]


@pytest.mark.parametrize("scopes", [[PICKUP], [RECEIVE]])
def test_configuration_changes_or_scope_pauses_do_not_revive_an_already_proven_collection(setup, scopes):
    remove(setup); assert supplement(setup)
    assert projected(setup)["status"] == "collected"
    assert setup["store"].configure_source_scopes(setup["aid"], scopes, expected_version=setup["version"],
        expected_scope_revision=setup["revision"])
    row = projected(setup)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"] and not row["pickup_code"]


def test_account_pause_resume_without_any_new_waiting_record_keeps_real_collection(setup):
    remove(setup); assert supplement(setup)
    assert projected(setup)["status"] == "collected"
    store = setup["store"]
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (setup["aid"],))
    store.write("UPDATE accounts SET enabled=1 WHERE id=?", (setup["aid"],))
    row = projected(setup)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"] and not row["pickup_code"]


def test_reauthorization_then_new_generation_failure_and_cold_restart_do_not_erase_physical_collection(setup):
    from app.storage import Store
    remove(setup); assert supplement(setup)
    assert projected(setup)["status"] == "collected"
    store = setup["store"]
    assert store.save_credentials(setup["aid"], {"synthetic": "reauthorized"})
    current = store.account(setup["aid"])
    assert store.scope_failure(setup["aid"], PICKUP, "network_error", "合成新授权后查询失败",
        expected_version=current["credentials_version"], expected_scope_revision=current["source_scope_revision"])
    assert projected(setup)["status"] == "collected"
    root = store.root; store.db.close(); setup["store"] = Store(root)
    row = projected(setup)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"] and not row["pickup_code"]
    assert not row["manual_collected"] and not any(key.startswith("_historical_inventory") for key in row)


@pytest.mark.parametrize("scope", [PICKUP, RECEIVE])
@pytest.mark.parametrize("reauthorize", [False, True])
def test_unrelated_partial_success_cannot_overwrite_a_parcels_historical_removal_evidence(setup, scope, reauthorize):
    remove(setup); assert supplement(setup)
    store = setup["store"]
    if reauthorize:
        assert store.save_credentials(setup["aid"], {"synthetic": "new-generation"})
    current = store.account(setup["aid"])
    other = replace(setup["receive"], source_id=scope + ":SYNTHETIC_OTHER", tracking_number="SYNTHETIC_OTHER_WAYBILL")
    assert store.success(setup["aid"], SyncResult([other], complete=False, source_scope=scope),
        expected_version=current["credentials_version"], expected_scope_revision=current["source_scope_revision"])
    row = next(row for row in store.parcels() if row["tracking_number"] == setup["item"].tracking_number)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"] and not row["pickup_code"]


@pytest.mark.parametrize("change", ["marker_missing", "marker_wrong_source", "marker_wrong_account", "seen_mismatch", "not_absent"])
def test_historical_role_requires_a_valid_exact_source_controlled_inventory_then_actual_absence(setup, change):
    remove(setup)
    store = setup["store"]
    raw = store.query("SELECT * FROM source_parcels WHERE source_scope=?", (PICKUP,))[0]
    payload = store.decode(raw["payload"])
    marker = payload["_scope_inventory_observation"]
    if change == "marker_missing": payload.pop("_scope_inventory_observation")
    elif change == "marker_wrong_source": marker["source_id"] = PICKUP + ":SYNTHETIC_UNRELATED"
    elif change == "marker_wrong_account": marker["account_id"] = "SYNTHETIC_UNRELATED_ACCOUNT"
    store.write("UPDATE source_parcels SET payload=?,seen_at=?,absent=? WHERE account_id=? AND source_id=?",
        (store.encode(payload), "2026-02-01T00:00:00+00:00" if change == "seen_mismatch" else raw["seen_at"],
         0 if change == "not_absent" else 1, setup["aid"], raw["source_id"]))
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] != "collected" and row["collected_at"] == ""


def test_historical_removal_role_does_not_grant_current_fold_or_close_a_generic_receipt(setup):
    remove(setup)
    store = setup["store"]
    assert store.scope_failure(setup["aid"], PICKUP, "schema", "合成失败", expected_version=setup["version"],
        expected_scope_revision=setup["revision"])
    assert supplement(setup, events=[{**WITHDRAWAL, "text": "合成：包裹已签收"}])
    row = projected(setup)
    assert row["status"] == "pending" and row["collected_at"] == "" and row["pickup_code"]
    assert row["pickup_verification"] is None


def test_retired_normalization_cache_tracks_absence_changes_without_payload_rewrites(setup):
    store = setup["store"]
    revision = store.configure_source_scopes(setup["aid"], [RECEIVE], expected_version=setup["version"],
        expected_scope_revision=setup["revision"])["revision"]
    projected(setup)  # Populate retired PU normalization with absent=false.
    revision = store.configure_source_scopes(setup["aid"], [RECEIVE, PICKUP], expected_version=setup["version"],
        expected_scope_revision=revision)["revision"]
    assert store.success(setup["aid"], SyncResult([], source_scope=PICKUP), expected_version=setup["version"],
        expected_scope_revision=revision)
    assert store.configure_source_scopes(setup["aid"], [RECEIVE], expected_version=setup["version"],
        expected_scope_revision=revision)
    assert supplement(setup)
    row = projected(setup)
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWAL["time"] and not row["pickup_code"]
