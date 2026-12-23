"""Synthetic, encrypted extra traces never create platform order coverage."""
import copy

import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store


TRACK = "SYNTHETIC-SUPPLEMENT-001"
EVENTS = [{"time": "2026-10-22 09:00:00", "text": "合成运输签收节点，不改变取件状态"}]


@pytest.fixture
def setup(tmp_path):
    store = Store(tmp_path / "synthetic-hub")
    fc = store.add_account("fengchao", "合成丰巢来源")["id"]
    cn = store.add_account("cainiao", "合成菜鸟补查来源")["id"]
    store.save_credentials(cn, {"cookies": {"cookie2": "SYNTHETIC-NOT-A-SESSION"}})
    store.success(fc, SyncResult([Parcel(
        source_id="SYNTHETIC-ANCHOR", tracking_number=TRACK, carrier="中通快递", status="pending",
        owner="合成归属", pickup_code="SYNTHETIC-PICKUP", location="合成柜机",
        updated_at="2026-10-22 08:00:00", status_raw="滞留中",
        events=[{"time": "2026-10-22 08:00:00", "text": "合成入柜"}])]))
    yield store, fc, cn, store.parcels()[0]
    store.db.close()


def save(ctx, **extra):
    store, fc, cn, parcel = ctx
    args = dict(parcel_id=parcel["id"], tracking_number=parcel["tracking_number"], carrier=parcel["carrier"],
                anchor_account_id=fc, anchor_source_id="SYNTHETIC-ANCHOR", query_account_id=cn,
                events=copy.deepcopy(EVENTS), expected_version=store.account(cn)["credentials_version"])
    args.update(extra)
    return store.save_supplemental_trace(**args)


def test_encrypted_supplement_only_adds_events_with_real_query_provenance(setup):
    store, fc, cn, before = setup
    original_rows = store.query("SELECT * FROM source_parcels")
    original_accounts = store.accounts()
    original_overrides = store.query("SELECT * FROM overrides")
    assert save(setup)
    after = store.parcels()[0]
    assert {k: v for k, v in after.items() if k not in {"events", "trace_sources"}} == {
        k: v for k, v in before.items() if k not in {"events", "trace_sources"}}
    assert after["events"][0]["text"] == EVENTS[0]["text"]
    assert after["events"][0]["sources"] == [{"provider": "cainiao", "label": "合成菜鸟补查来源"}]
    assert after["events"][1]["sources"] == [{"provider": "fengchao", "label": "合成丰巢来源"}]
    assert after["trace_sources"] == [{"provider": "cainiao", "label": "合成菜鸟补查来源", "account_id": cn,
                                       "fetched_at": store.supplemental_trace_cache(before["id"])["fetched_at"],
                                       "event_count": 1}]
    assert store.query("SELECT * FROM source_parcels") == original_rows
    assert store.accounts() == original_accounts
    assert store.query("SELECT * FROM overrides") == original_overrides
    raw = store.query("SELECT payload FROM parcel_trace_supplements")[0]["payload"]
    assert EVENTS[0]["text"] not in raw and "SYNTHETIC" not in raw
    assert store.decode(raw) == EVENTS
    assert len(after["sources"]) == 1 and after["sources"][0]["account_id"] == fc
    assert store.account(cn)["parcel_count"] == 0


def test_cache_shape_and_fresh_store_restore_do_not_return_credentials(setup):
    store, fc, cn, parcel = setup
    assert save(setup)
    fresh = Store(store.root)
    try:
        result = fresh.supplemental_trace_cache(parcel["id"])
        assert set(result) == {"events", "fetched_at", "query_account_id", "tracking_number", "carrier",
                               "anchor_account_id", "anchor_source_id"}
        assert result["events"] == EVENTS and result["query_account_id"] == cn
        assert result["anchor_account_id"] == fc and result["tracking_number"] == TRACK
        assert fresh.parcels()[0]["trace_sources"][0]["account_id"] == cn
    finally:
        fresh.db.close()


@pytest.mark.parametrize("change", ["version", "disabled", "no_credentials", "not_cainiao"])
def test_save_requires_same_enabled_authorized_cainiao_generation(setup, change):
    store, _, cn, _ = setup
    version = store.account(cn)["credentials_version"]
    if change == "version":
        store.save_credentials(cn, {"cookies": {"cookie2": "SYNTHETIC-NEW-GENERATION"}})
    elif change == "disabled":
        store.write("UPDATE accounts SET enabled=0 WHERE id=?", (cn,))
    elif change == "no_credentials":
        store.write("UPDATE accounts SET credentials=NULL WHERE id=?", (cn,))
    else:
        store.write("UPDATE accounts SET provider='jd' WHERE id=?", (cn,))
    assert not save(setup, expected_version=version)
    assert store.query("SELECT * FROM parcel_trace_supplements") == []


@pytest.mark.parametrize("args", [
    {"parcel_id": "SYNTHETIC-WRONG-ID"}, {"tracking_number": "SYNTHETIC-WRONG-TRACK"},
    {"tracking_number": "123***456"}, {"carrier": "韵达"}, {"carrier": ""},
    {"anchor_source_id": "SYNTHETIC-WRONG-SOURCE"}, {"anchor_account_id": "SYNTHETIC-WRONG-ACCOUNT"},
    {"expected_version": True}, {"query_account_id": None},
])
def test_save_rejects_wrong_or_incomplete_physical_identity(setup, args):
    assert not save(setup, **args)
    assert setup[0].query("SELECT * FROM parcel_trace_supplements") == []


@pytest.mark.parametrize("change", ["superseded", "tracking", "carrier", "anchor_disabled"])
def test_changed_anchor_invalidates_existing_cache_and_cannot_accept_an_old_job(setup, change):
    store, fc, _, parcel = setup
    assert save(setup)
    if change == "superseded":
        store.write("UPDATE source_parcels SET superseded=1 WHERE account_id=?", (fc,))
    elif change == "anchor_disabled":
        store.write("UPDATE accounts SET enabled=0 WHERE id=?", (fc,))
    else:
        row = store.query("SELECT payload FROM source_parcels WHERE account_id=?", (fc,))[0]
        payload = store.decode(row["payload"])
        payload["tracking_number" if change == "tracking" else "carrier"] = (
            "SYNTHETIC-NEW-TRACK" if change == "tracking" else "韵达")
        store.write("UPDATE source_parcels SET payload=? WHERE account_id=?", (store.encode(payload), fc))
    assert store.supplemental_trace_cache(parcel["id"]) is None
    assert all(not p["trace_sources"] for p in store.parcels())
    assert not save(setup)


def test_two_known_carriers_for_same_waybill_are_ambiguous_even_without_local_conflict_flag(setup):
    store, _, _, parcel = setup
    assert save(setup)
    other = store.add_account("jd", "合成冲突承运商")["id"]
    store.success(other, SyncResult([Parcel(source_id="SYNTHETIC-OTHER", tracking_number=TRACK,
                                           carrier="韵达", status="in_transit")]))
    assert len(store.parcels()) == 2
    assert store.supplemental_trace_cache(parcel["id"]) is None
    assert not save(setup)
    assert all(not p["trace_sources"] for p in store.parcels())


def test_query_reauthorization_disabled_or_failure_preserves_a_valid_historical_trace(setup):
    store, _, cn, parcel = setup
    assert save(setup)
    store.save_credentials(cn, {"cookies": {"cookie2": "SYNTHETIC-NEW-AUTH"}})
    store.write("UPDATE accounts SET enabled=0,status='auth_expired',credentials=NULL WHERE id=?", (cn,))
    assert store.supplemental_trace_cache(parcel["id"])["events"] == EVENTS
    assert store.parcels()[0]["trace_sources"][0]["account_id"] == cn
    store.write("UPDATE accounts SET provider='jd' WHERE id=?", (cn,))
    assert store.supplemental_trace_cache(parcel["id"]) is None
    assert store.parcels()[0]["trace_sources"] == []


def test_no_new_source_is_created_and_manual_collection_remains_authoritative(setup):
    store, _, _, parcel = setup
    assert store.set_collected(parcel["id"], True)
    overrides = store.query("SELECT * FROM overrides")
    assert save(setup)
    result = store.parcels()[0]
    assert result["manual_collected"] and result["status"] == "collected" and not result["pickup_code"]
    assert result["pickup_attention"] is None and result["pickup_attention_sources"] == []
    assert store.query("SELECT * FROM overrides") == overrides
    assert len(store.query("SELECT * FROM source_parcels")) == 1


def test_equal_events_keep_both_original_and_supplement_provenance(setup):
    store, _, _, _ = setup
    assert save(setup, events=[{"time": "2026-10-22 08:00:00", "text": "合成入柜"}])
    events = store.parcels()[0]["events"]
    assert len(events) == 1
    assert {source["provider"] for source in events[0]["sources"]} == {"cainiao", "fengchao"}


def test_event_extra_fields_are_not_saved_and_repeated_nodes_are_deduplicated(setup):
    store, _, _, parcel = setup
    events = [{**EVENTS[0], "cookies": "SYNTHETIC-SHOULD-NOT-PERSIST"}, EVENTS[0]]
    assert save(setup, events=events)
    assert store.supplemental_trace_cache(parcel["id"])["events"] == EVENTS
    assert "SYNTHETIC-SHOULD-NOT-PERSIST" not in str(store.decode(store.query(
        "SELECT payload FROM parcel_trace_supplements")[0]["payload"]))


def test_shorter_later_response_preserves_real_nodes_for_the_same_binding(setup):
    store, _, _, parcel = setup
    older = {"time": "2026-10-21 08:00:00", "text": "合成较早运输节点"}
    assert save(setup, events=[older, *EVENTS])
    assert save(setup, events=EVENTS)
    assert store.supplemental_trace_cache(parcel["id"])["events"] == [older, *EVENTS]
    assert store.parcels()[0]["trace_sources"][0]["event_count"] == 2


def test_a_different_query_binding_does_not_mislabel_the_first_accounts_nodes(setup):
    store, _, _, parcel = setup
    assert save(setup)
    other = store.add_account("cainiao", "合成另一个查询来源")["id"]
    store.save_credentials(other, {"cookies": {"cookie2": "SYNTHETIC-OTHER-AUTH"}})
    different = [{"time": "2026-10-22 10:00:00", "text": "合成不同查询来源节点"}]
    assert save(setup, query_account_id=other, expected_version=store.account(other)["credentials_version"], events=different)
    assert store.supplemental_trace_cache(parcel["id"])["events"] == different
    assert store.parcels()[0]["trace_sources"][0]["label"] == "合成另一个查询来源"


@pytest.mark.parametrize("events", [[], None, [{"text": "missing time"}], [{"time": "", "text": "missing time"}],
                                    [{"time": True, "text": "bad time"}], [{"time": "2026-10-22", "text": ""}],
                                    [{"time": "x" * 121, "text": "over limit"}], EVENTS * 2001])
def test_invalid_supplements_do_not_erase_old_valid_events(setup, events):
    store, _, _, parcel = setup
    assert save(setup)
    with pytest.raises(ValueError, match="Invalid supplemental trace events"):
        save(setup, events=events)
    assert store.supplemental_trace_cache(parcel["id"])["events"] == EVENTS


def test_invalid_encrypted_cache_is_ignored_without_breaking_original_parcels(setup):
    store, _, _, parcel = setup
    assert save(setup)
    store.write("UPDATE parcel_trace_supplements SET payload='SYNTHETIC-CORRUPTED'")
    assert store.supplemental_trace_cache(parcel["id"]) is None
    result = store.parcels()[0]
    assert result["trace_sources"] == [] and len(result["events"]) == 1


def test_supplement_transaction_does_not_run_or_commit_override_maintenance(setup, monkeypatch):
    store, _, _, _ = setup
    def unexpected(*args):
        raise AssertionError("Read-only binding checks must not maintain the manual ledger")
    monkeypatch.setattr(store, "_override_history", unexpected)
    assert save(setup)
    assert not store.db.in_transaction


def test_binding_check_holds_sqlite_write_reservation_before_querying_accounts(setup):
    store, _, _, _ = setup
    statements = []
    store.db.set_trace_callback(statements.append)
    try:
        assert save(setup)
    finally:
        store.db.set_trace_callback(None)
    begin = next(i for i, sql in enumerate(statements) if sql == "BEGIN IMMEDIATE")
    query = next(i for i, sql in enumerate(statements) if sql.startswith("SELECT * FROM accounts WHERE id="))
    # save() reads its synthetic expected generation before invoking the method;
    # the private write method repeats that read after reserving the transaction.
    assert any(i > begin and sql.startswith("SELECT * FROM accounts WHERE id=") for i, sql in enumerate(statements))
    assert statements[-1] == "COMMIT"
