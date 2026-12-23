"""Derived pickup permissions must be recomputed, never loaded from payloads."""
from copy import deepcopy

import pytest

import app.storage as storage
from app.providers.base import SyncResult
from app.storage import Store
from app.source_scopes import INVENTORY_MARKER
from test_pickup_action_integration import hub, account, item, scoped_account, scoped_sync, PICKUP, RECEIVE
from test_removed_inventory_projection import setup
from test_fc_native_receipt_hints import prepare, PICKED


DERIVED = {
    "_current_inventory": True,
    "_scope_text_conflict": True,
    "_historical_inventory_removed": True,
    "_inventory_historical_taken": True,
    "_current_inventory_removed": True,
    "_current_inventory_removed_at": "2026-02-03T01:02:03+00:00",
}


def rewrite_payload(store, account_id, source_id, values, *, remove_marker=False):
    raw = store.query("SELECT * FROM source_parcels WHERE account_id=? AND source_id=?", (account_id, source_id))[0]
    payload = store.decode(raw["payload"])
    if remove_marker:
        payload.pop(INVENTORY_MARKER, None)
    payload.update(values)
    store.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
                (store.encode(payload), account_id, source_id))
    return payload


def capture_parts(monkeypatch):
    found = []
    original = storage.build_pickup_action
    def capture(parcel, parts):
        found.extend(deepcopy(parts))
        return original(parcel, parts)
    monkeypatch.setattr(storage, "build_pickup_action", capture)
    return found


@pytest.mark.parametrize("flag", list(DERIVED))
def test_unmarked_payload_cannot_inject_any_derived_pickup_permission(hub, monkeypatch, flag):
    aid, version, revision = scoped_account(hub)
    row = item(source_id=PICKUP + ":SYNTHETIC_UNMARKED")
    assert hub.success(aid, SyncResult([row], complete=True, source_scope=PICKUP),
                       expected_version=version, expected_scope_revision=revision)
    payload = rewrite_payload(hub, aid, row.source_id, {flag: DERIVED[flag]})
    assert INVENTORY_MARKER not in payload
    encrypted_before = hub.query("SELECT payload FROM source_parcels")
    parts = capture_parts(monkeypatch)
    projected = hub.parcels()[0]
    assert projected["pickup_action"]["kind"] == "review" and projected["status"] == "pending"
    assert projected["pickup_code"] == row.pickup_code and not projected["manual_collected"]
    assert parts and not any(key in part for part in parts for key in DERIVED)
    assert not any(key in projected for key in DERIVED)
    assert hub.query("SELECT payload FROM source_parcels") == encrypted_before


@pytest.mark.parametrize("flag", list(DERIVED))
def test_unmarked_historical_payload_cannot_fake_fengchao_native_closure(setup, monkeypatch, flag):
    context = prepare(setup, monkeypatch)
    store = context["store"]
    source = context["pickup"].source_id
    rewrite_payload(store, context["aid"], source, {flag: DERIVED[flag]}, remove_marker=True)
    original = store.query("SELECT * FROM source_parcels")
    row = next(row for row in store.parcels() if row["tracking_number"] == context["item"].tracking_number)
    assert row["status"] == "pending" and row["collected_at"] == ""
    assert not row["manual_collected"] and row["pickup_code"]
    assert store.query("SELECT * FROM source_parcels") == original


def test_valid_marker_recomputes_current_inventory_despite_injected_false_flags(hub, monkeypatch):
    aid, version, revision = scoped_account(hub)
    row = item(source_id=PICKUP + ":SYNTHETIC_VALID")
    assert scoped_sync(hub, aid, version, revision, [row])
    rewrite_payload(hub, aid, row.source_id, {key: False for key in DERIVED})
    parts = capture_parts(monkeypatch)
    projected = hub.parcels()[0]
    assert projected["pickup_action"]["kind"] == "ready" and projected["pickup_code"] == row.pickup_code
    assert any(part.get("_current_inventory") is True for part in parts)
    assert not any(key in projected for key in DERIVED)


def test_derived_payload_flags_stay_untrusted_through_retired_warm_and_cold_normalization(hub, monkeypatch):
    aid, version, revision = scoped_account(hub)
    row = item(source_id=PICKUP + ":SYNTHETIC_RETIRED")
    assert hub.success(aid, SyncResult([row], complete=True, source_scope=PICKUP),
                       expected_version=version, expected_scope_revision=revision)
    rewrite_payload(hub, aid, row.source_id, DERIVED)
    assert hub.configure_source_scopes(aid, [RECEIVE], expected_version=version, expected_scope_revision=revision)
    parts = capture_parts(monkeypatch)
    for _ in range(2):
        view = hub._records("parcel")[0]
        assert view["pickup_action"]["kind"] == "review" and view["status"] == "pending"
    assert hub._retired_source_cache
    assert not any(key in part for part in parts for key in DERIVED)
    original = hub.query("SELECT * FROM source_parcels")
    other = Store(hub.root)
    try:
        view = other.parcels()[0]
        assert view["pickup_action"]["kind"] == "review" and view["status"] == "pending"
        assert other.query("SELECT * FROM source_parcels") == original
    finally:
        other.db.close()


def test_legitimate_historical_marker_still_resolves_fengchao_after_false_payload_flags(setup, monkeypatch):
    context = prepare(setup, monkeypatch)
    store = context["store"]
    rewrite_payload(store, context["aid"], context["pickup"].source_id, {key: False for key in DERIVED})
    original = store.query("SELECT * FROM source_parcels")
    view = next(row for row in store.parcels() if row["tracking_number"] == context["item"].tracking_number)
    assert view["status"] == "collected" and view["collected_at"] == PICKED
    assert not view["manual_collected"] and not view["pickup_code"]
    assert store.query("SELECT * FROM source_parcels") == original
