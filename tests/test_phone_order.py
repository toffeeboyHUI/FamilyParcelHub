"""Synthetic shared family-order rules and durable Store regressions only.

No NAS, browser, household data, upstream login or network is used.
"""
import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.phone_order import (
    PhoneOrderConflict, PhoneOrderError, canonical_order, changed_order,
    pending_counts, sort_phones,
)
from app.providers.base import Parcel, SyncResult
from app.storage import Store


A, B, C, D, E = ("19000000010", "19000000002", "19000000003", "19000000004", "19000000005")
ROWS = [
    {"phone": A, "owner": "合成家人10"},
    {"phone": B, "owner": "合成家人2"},
    {"phone": C, "owner": "合成同名"},
    {"phone": D, "owner": "合成同名"},
]


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path / "synthetic-phone-order")
    assert instance.import_phones(copy.deepcopy(ROWS))["ok"]
    yield instance
    instance.db.close()


def phone_ids(store):
    return {row["phone"]: row["id"] for row in store.query("SELECT id,phone FROM phones")}


def displayed(store, parcels=None):
    return [phone["id"] for phone in store.family_order(parcels)["phones"]]


def save(store, mode, ids=None):
    return store.save_phone_sorting(mode, store.phone_sorting()["revision"], ids)


def test_legacy_first_order_matches_old_display_then_survives_name_change_and_restart(tmp_path):
    root = tmp_path / "synthetic-legacy"
    old = Store(root)
    old.import_phones(copy.deepcopy(ROWS))
    # An existing database before this feature has no saved sort preference.
    old.write("DELETE FROM settings WHERE key='phone_sorting'")
    expected = [row["id"] for row in old.query("SELECT id FROM phones ORDER BY owner,phone,id")]
    old.db.close()
    migrated = Store(root)
    try:
        assert displayed(migrated) == expected
        initial = migrated.phone_sorting()
        assert initial == {"mode": "manual", "revision": 0, "manual_ids": expected}
        migrated.write("UPDATE phones SET owner=? WHERE id=?", ("000 合成改称呼", expected[-1]))
        assert displayed(migrated) == expected
        assert migrated.phone_sorting() == initial
    finally:
        migrated.db.close()
    restored = Store(root)
    try:
        assert displayed(restored) == expected and restored.phone_sorting() == initial
    finally:
        restored.db.close()


def test_manual_exact_full_order_is_saved_without_rewriting_phone_rows(store):
    initial = store.phone_sorting()
    original_rows = store.query("SELECT * FROM phones ORDER BY id")
    wanted = list(reversed(initial["manual_ids"]))
    configured = store.save_phone_sorting("manual", initial["revision"], wanted)
    assert configured == {"mode": "manual", "revision": initial["revision"] + 1, "manual_ids": wanted}
    assert displayed(store) == wanted
    assert store.query("SELECT * FROM phones ORDER BY id") == original_rows
    wanted.reverse()  # The caller's mutable request cannot mutate saved settings.
    assert store.phone_sorting() == configured


@pytest.mark.parametrize("bad", ["duplicate", "subset", "superset", "unknown", "full_phone", "not_list", "non_string", "empty"])
def test_invalid_manual_membership_does_not_change_saved_order(store, bad):
    initial = store.phone_sorting()
    ids = initial["manual_ids"]
    values = {
        "duplicate": [ids[0], ids[0], *ids[2:]], "subset": ids[:-1],
        "superset": [*ids, "SYNTHETIC_EXTRA"], "unknown": [*ids[:-1], "SYNTHETIC_UNKNOWN"],
        "full_phone": [*ids[:-1], A], "not_list": tuple(ids),
        "non_string": [*ids[:-1], True], "empty": [],
    }
    with pytest.raises(PhoneOrderError):
        store.save_phone_sorting("manual", initial["revision"], values[bad])
    assert store.phone_sorting() == initial and displayed(store) == ids


@pytest.mark.parametrize("mode", ["SYNTHETIC_UNKNOWN", "", None, True, [], {}])
def test_unknown_sort_modes_are_rejected_without_state_change(store, mode):
    initial = store.phone_sorting()
    with pytest.raises(PhoneOrderError):
        store.save_phone_sorting(mode, initial["revision"])
    assert store.phone_sorting() == initial


@pytest.mark.parametrize("revision", [True, False, -1, "1", None, 1.0])
def test_revision_must_be_exact_integer_cas_token(store, revision):
    initial = store.phone_sorting()
    with pytest.raises(PhoneOrderConflict):
        store.save_phone_sorting("name_asc", revision)
    assert store.phone_sorting() == initial


def test_concurrent_same_revision_has_exactly_one_winner_and_loser_keeps_winner(store):
    initial = store.phone_sorting()
    ready = threading.Barrier(2)
    first = list(reversed(initial["manual_ids"]))
    second = initial["manual_ids"][1:] + initial["manual_ids"][:1]
    def update(ids):
        ready.wait(timeout=5)
        try:
            return ("saved", store.save_phone_sorting("manual", initial["revision"], ids))
        except PhoneOrderConflict:
            return ("conflict", None)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(update, [first, second]))
    assert sorted(result[0] for result in results) == ["conflict", "saved"]
    winner = next(result[1] for result in results if result[0] == "saved")
    assert winner["revision"] == initial["revision"] + 1
    assert store.phone_sorting() == winner and displayed(store) == winner["manual_ids"]
    with pytest.raises(PhoneOrderConflict):
        store.save_phone_sorting("phone_asc", initial["revision"])
    assert store.phone_sorting() == winner


def test_sqlite_cas_also_serializes_two_store_connections_for_the_same_database(store):
    initial = store.phone_sorting()
    other = Store(store.root)
    ready = threading.Barrier(2)
    orders = [list(reversed(initial["manual_ids"])), initial["manual_ids"][1:] + initial["manual_ids"][:1]]
    def attempt(item):
        instance, ids = item
        ready.wait(timeout=5)
        try:
            return instance.save_phone_sorting("manual", initial["revision"], ids)
        except PhoneOrderConflict:
            return None
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, [(store, orders[0]), (other, orders[1])]))
        assert sum(result is not None for result in results) == 1
        winner = next(result for result in results if result is not None)
        assert winner["revision"] == initial["revision"] + 1
        assert store.phone_sorting() == other.phone_sorting() == winner
    finally:
        other.db.close()


@pytest.mark.parametrize("mode", ["name_asc", "phone_asc", "pending_desc"])
def test_switching_to_automatic_and_back_keeps_manual_order_and_stable_ties(store, mode):
    manual = list(reversed(store.phone_sorting()["manual_ids"]))
    configured = save(store, "manual", manual)
    automatic = save(store, mode)
    assert automatic["manual_ids"] == manual and automatic["revision"] == configured["revision"] + 1
    if mode == "pending_desc":
        assert displayed(store, []) == manual
    with pytest.raises(PhoneOrderError):
        store.save_phone_sorting(mode, automatic["revision"], manual)
    assert store.phone_sorting() == automatic
    resumed = save(store, "manual")
    assert resumed["manual_ids"] == manual and displayed(store) == manual


def test_natural_name_sort_puts_two_before_ten_and_uses_manual_ties():
    phones = [{"id": "ten", "owner": "合成家人10"}, {"id": "two", "owner": "合成家人2"},
              {"id": "wide", "owner": " 合成家人２ "}, {"id": "one", "owner": "合成家人1"}]
    original = copy.deepcopy(phones)
    configuration = {"mode": "name_asc", "revision": 5, "manual_ids": ["wide", "ten", "two", "one"]}
    assert [phone["id"] for phone in sort_phones(phones, configuration)] == ["one", "wide", "two", "ten"]
    assert phones == original


def test_store_name_and_phone_automatic_orders_use_actual_fields(store):
    ids = phone_ids(store)
    manual = [ids[D], ids[C], ids[A], ids[B]]
    save(store, "manual", manual)
    save(store, "name_asc")
    ordered = displayed(store)
    assert ordered.index(ids[B]) < ordered.index(ids[A])
    assert ordered.index(ids[D]) < ordered.index(ids[C])  # Equal names retain saved manual order.
    save(store, "phone_asc")
    assert displayed(store) == [ids[number] for number in sorted(ids)]


def test_pending_counts_deduplicate_entity_and_require_explicit_recipient_ids():
    parcels = [
        {"id": "SYNTHETIC_MERGED", "status": "pending", "recipient_phone_ids": ["A", "A", "B"], "sources": [{"account_id": "x"}, {"account_id": "y"}]},
        {"id": "SYNTHETIC_MERGED", "status": "pending", "recipient_phone_ids": ["A", "B"]},
        {"id": "SYNTHETIC_OWNER_ONLY", "status": "pending", "owner": "A", "phone": "190****0010", "account_id": "A"},
        {"id": "SYNTHETIC_ORDER", "status": "pending", "record_kind": "order", "recipient_phone_ids": ["A"]},
        {"id": "SYNTHETIC_MANUAL", "status": "pending", "manual_collected": True, "recipient_phone_ids": ["A"]},
        {"id": "SYNTHETIC_TRANSIT", "status": "in_transit", "recipient_phone_ids": ["A"]},
        {"id": "SYNTHETIC_COLLECTED", "status": "collected", "recipient_phone_ids": ["A"]},
        {"id": "SYNTHETIC_BAD_IDS", "status": "pending", "recipient_phone_ids": "A"},
    ]
    before = copy.deepcopy(parcels)
    assert pending_counts(parcels) == {"A": 1, "B": 1}
    assert parcels == before


def test_pending_store_order_counts_one_merged_shared_parcel_not_login_owner_or_privacy_phone(store):
    ids = phone_ids(store)
    shared = store.add_account("fengchao", "合成共享丰巢", "合成家人10", C)["id"]
    recipient = store.add_account("fengchao", "合成收件丰巢", "合成同名", D)["id"]
    cn = store.add_account("cainiao", "合成隐私号菜鸟", "合成家人10", A)["id"]
    track = "SYNTHETIC_PHONE_SORT_SHARED_001"
    store.success(shared, SyncResult([Parcel("shared", track, "ZTO", "pending", owner="合成家人10", phone=C, phone_origin="account", pickup_code="SYNTHETIC-CODE")]))
    store.success(recipient, SyncResult([Parcel("actual", track, "中通快递", "pending", owner="合成同名", phone=B, phone_origin="recipient", pickup_code="SYNTHETIC-CODE")]))
    store.success(cn, SyncResult([Parcel("privacy", track, "中通速递", "pending", owner="合成家人10", phone="190****0002")]))
    parcels = store.parcels()
    assert len(parcels) == 1 and len(parcels[0]["sources"]) == 3
    assert parcels[0]["recipient_phone_ids"] == [ids[B]]
    assert pending_counts(parcels) == {ids[B]: 1}
    save(store, "manual", [ids[A], ids[C], ids[D], ids[B]])
    save(store, "pending_desc")
    assert displayed(store) == [ids[B], ids[A], ids[C], ids[D]]
    assert store.set_collected(parcels[0]["id"], True)
    assert pending_counts(store.parcels()) == {}
    assert displayed(store) == [ids[A], ids[C], ids[D], ids[B]]


def test_new_phone_appends_to_manual_and_invalidates_old_revision_without_resetting_mode(store):
    ids = phone_ids(store)
    manual = [ids[D], ids[A], ids[C], ids[B]]
    save(store, "manual", manual)
    automatic = save(store, "name_asc")
    assert store.import_phones([{"phone": E, "owner": "000 合成新增"}])["created"] == 1
    extra = phone_ids(store)[E]
    reconciled = store.phone_sorting()
    assert reconciled["mode"] == "name_asc"
    assert reconciled["revision"] == automatic["revision"] + 1
    assert reconciled["manual_ids"] == manual + [extra]
    assert store.phone_sorting() == reconciled  # Reads do not keep incrementing.
    assert displayed(store)[0] == extra  # Current automatic view is independent.
    with pytest.raises(PhoneOrderConflict):
        store.save_phone_sorting("manual", automatic["revision"], manual)
    save(store, "manual")
    assert displayed(store) == manual + [extra]


def test_automatic_pending_view_can_change_with_evidence_without_rewriting_saved_preference(store):
    ids = phone_ids(store)
    manual = [ids[A], ids[C], ids[D], ids[B]]
    save(store, "manual", manual)
    preference = save(store, "pending_desc")
    parcels = [{"id": "SYNTHETIC_MOVING_COUNT", "status": "pending", "recipient_phone_ids": [ids[B]]}]
    assert displayed(store, parcels) == [ids[B], ids[A], ids[C], ids[D]]
    parcels[0]["status"] = "collected"
    assert displayed(store, parcels) == manual
    assert store.phone_sorting() == preference


def test_repeat_import_and_noop_save_do_not_invalidate_an_editor(store):
    initial = store.phone_sorting()
    assert store.import_phones(copy.deepcopy(ROWS))["unchanged"] == len(ROWS)
    assert store.save_phone_sorting("manual", initial["revision"], initial["manual_ids"]) == initial
    assert store.phone_sorting() == initial


def test_restart_retains_selected_mode_manual_membership_and_revision(store):
    manual = list(reversed(store.phone_sorting()["manual_ids"]))
    save(store, "manual", manual)
    expected = save(store, "pending_desc")
    other = Store(store.root)
    try:
        assert other.phone_sorting() == expected and displayed(other) == manual
    finally:
        other.db.close()


def test_sort_preferences_never_rewrite_credentials_sources_parcels_or_manual_ledger(store):
    ids = phone_ids(store)
    account = store.add_account("fengchao", "合成已授权", "合成家人2", B)["id"]
    store.save_credentials(account, {"authorization": "SYNTHETIC_PRIVATE_AUTH", "device_id": "SYNTHETIC_STABLE_DEVICE"}, confirmed=True)
    store.success(account, SyncResult([Parcel("synthetic-source", "SYNTHETIC_PRESERVE_001", "中通", "pending", phone=B, pickup_code="SYNTHETIC-CODE")]))
    parcel = store.parcels()[0]
    store.set_collected(parcel["id"], True)
    tables = {table: store.query(f"SELECT * FROM {table} ORDER BY rowid")
              for table in ("accounts", "source_parcels", "overrides", "override_events", "phones")}
    projection = copy.deepcopy(store.parcels())
    for mode in ("name_asc", "phone_asc", "pending_desc", "manual"):
        save(store, mode)
        assert set(displayed(store)) == set(ids.values())
    save(store, "manual", list(reversed(store.phone_sorting()["manual_ids"])))
    assert store.parcels() == projection
    assert store.parcels()[0]["manual_collected"] and store.parcels()[0]["pickup_code"] == ""
    assert {table: store.query(f"SELECT * FROM {table} ORDER BY rowid") for table in tables} == tables
    assert "SYNTHETIC_PRIVATE_AUTH" not in json.dumps(store.family_order())


def test_canonical_membership_discards_stale_duplicates_and_appends_only_real_ids():
    configured = {"mode": "manual", "revision": 6, "manual_ids": ["B", "SYNTHETIC_REMOVED", "B", False, "A"]}
    original = copy.deepcopy(configured)
    assert canonical_order(configured, ["A", "B", "C"]) == {"mode": "manual", "revision": 6, "manual_ids": ["B", "A", "C"]}
    assert configured == original


def test_pure_changes_do_not_mutate_the_original_editor_snapshot():
    current = {"mode": "manual", "revision": 2, "manual_ids": ["A", "B"]}
    original = copy.deepcopy(current)
    updated = changed_order(current, "manual", 2, ["B", "A"])
    assert updated == {"mode": "manual", "revision": 3, "manual_ids": ["B", "A"]} and current == original
