"""Explicitly synthetic scope isolation and physical-history regressions."""
from dataclasses import asdict, replace
from pathlib import Path
import copy
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
import json
from cryptography.fernet import Fernet

import pytest

import app.storage as storage
from app.providers.base import Parcel, SyncResult
from app.storage import Store


RECEIVE = "assistant_receive"
PICKUP = "assistant_pickup"
OLD = "2026-02-03T04:05:06+00:00"
NEW = "2026-10-23T04:05:06+00:00"
WITHDRAWN = {"time": "2026-02-03 12:05:06", "text": "合成：收件人已从合成柜取走快件"}
PENDING = {"time": "2026-10-23 12:05:06", "text": "合成：快件暂存合成驿站，请凭取件码领取"}


@pytest.fixture
def hub(tmp_path):
    assert Path(storage.__file__).resolve() == Path(__file__).resolve().parents[1] / "app/storage.py"
    value = Store(tmp_path)
    yield value
    value.db.close()


def account(hub, provider="pdd"):
    aid = hub.add_account(provider, "合成账号")["id"]
    hub.save_credentials(aid, {"synthetic": True})
    return aid, hub.account(aid)["credentials_version"]


def config(hub, aid, version, scopes=("", RECEIVE, PICKUP), revision=0):
    result = hub.configure_source_scopes(aid, scopes, expected_version=version, expected_scope_revision=revision)
    assert result is not False
    return result["revision"]


def parcel(scope="", key="SOURCE", **changes):
    prefix = scope + ":" if scope else "legacy:"
    value = Parcel(prefix + key, tracking_number="SYNTHETIC_WAYBILL_" + key, carrier="中通", status="pending",
                   pickup_code="TEST-1-2345", location="合成驿站", status_raw=PENDING["text"],
                   updated_at=PENDING["time"], events=[PENDING])
    return replace(value, **changes)


def save(hub, aid, version, revision, scope, rows, complete=True):
    return hub.success(aid, SyncResult(rows, complete=complete, source_scope=scope),
                       expected_version=version, expected_scope_revision=revision)


def protected(hub):
    return {table: hub.query("SELECT * FROM " + table) for table in
            ("accounts", "account_source_scopes", "source_parcels", "overrides", "override_events", "activity")}


def test_default_has_no_public_scope_keys_and_parcel_contract_unchanged(hub):
    aid, version = account(hub, "fengchao")
    item = parcel()
    assert "source_scope" not in asdict(item)
    assert "source_scope_revision" not in hub.account(aid)
    assert "source_scopes" not in hub.accounts()[0]
    assert hub.success(aid, SyncResult([item]), expected_version=version)
    assert hub.query("SELECT source_scope FROM source_parcels") == [{"source_scope": ""}]
    assert "source_scope" not in hub.parcels()[0]
    assert hub.success(aid, SyncResult([]), expected_version=version)
    assert hub.query("SELECT absent FROM source_parcels")[0]["absent"] == 1


def test_complete_results_are_isolated_in_both_directions_and_between_assistant_scopes(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version)
    for scope, key in (("", "SHOP"), (RECEIVE, "RECV"), (PICKUP, "PICK")):
        assert save(hub, aid, version, revision, scope, [parcel(scope, key)])
    assert save(hub, aid, version, revision, "", [])
    rows = {r["source_scope"]: r["absent"] for r in hub.query("SELECT * FROM source_parcels")}
    assert rows == {"": 1, RECEIVE: 0, PICKUP: 0}
    assert save(hub, aid, version, revision, RECEIVE, [])
    rows = {r["source_scope"]: r["absent"] for r in hub.query("SELECT * FROM source_parcels")}
    assert rows == {"": 1, RECEIVE: 1, PICKUP: 0}
    assert save(hub, aid, version, revision, "", [parcel("", "SHOP")])
    assert save(hub, aid, version, revision, PICKUP, [])
    rows = {r["source_scope"]: r["absent"] for r in hub.query("SELECT * FROM source_parcels")}
    assert rows == {"": 0, RECEIVE: 1, PICKUP: 1}


def test_rollback_to_shopping_does_not_mark_assistant_cache_absent(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version)
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE)])
    revision = config(hub, aid, version, [""], revision)
    assert save(hub, aid, version, revision, "", [])
    row = hub.query("SELECT * FROM source_parcels")[0]
    assert row["source_scope"] == RECEIVE and row["absent"] == 0
    assert hub.parcels()[0]["query_suspended"]
    # Even removal of configuration cannot turn the legacy scan accountwide.
    hub.write("DELETE FROM account_source_scopes WHERE account_id=?", (aid,))
    hub.write("UPDATE accounts SET source_scope_revision=0 WHERE id=?", (aid,))
    assert hub.success(aid, SyncResult([]), expected_version=version)
    assert hub.query("SELECT absent FROM source_parcels")[0]["absent"] == 0
    assert hub.parcels()[0]["query_suspended"]


def test_paused_shopping_does_not_borrow_active_assistant_clock_or_health(hub, monkeypatch):
    aid, version = account(hub)
    monkeypatch.setattr(storage, "now", lambda: OLD)
    assert hub.success(aid, SyncResult([parcel("", "SHOP")]), expected_version=version)
    original = copy.deepcopy(hub.query("SELECT * FROM source_parcels")[0])
    revision = config(hub, aid, version, [RECEIVE])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE, "RECV")])
    assert hub.account(aid)["last_success"] == NEW
    old = next(p for p in hub.parcels() if p["tracking_number"].endswith("SHOP"))
    assert old["query_suspended"] and old["pickup_code_needs_review"]
    assert old["seen_at"] == OLD and old["last_success"] == OLD
    assert old["sources"][0]["health"] == "paused"
    assert hub.query("SELECT * FROM source_parcels WHERE source_scope='' ")[0] == original
    scope = next(s for s in hub.source_scopes(aid) if s["source_scope"] == "")
    assert scope["last_success"] == OLD and scope["last_attempt"] == OLD
    revision = config(hub, aid, version, ["", RECEIVE], revision)
    assert next(s for s in hub.source_scopes(aid) if s["source_scope"] == "")["last_success"] == OLD
    resumed = next(p for p in hub.parcels() if p["tracking_number"].endswith("SHOP"))
    assert resumed["pickup_code_needs_review"] and not resumed["query_suspended"]
    assert "尚未取得本轮结果" in resumed["pickup_code_message"]


@pytest.mark.parametrize("complete", [False, True])
@pytest.mark.parametrize("incoming_time", ["", "2026-01-01 10:00:00", "2026-10-23 12:05:06"])
def test_no_order_assistant_withdrawal_cannot_be_revived_by_old_or_ordinary_pending(hub, complete, incoming_time):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE])
    before = parcel(RECEIVE, status="collected", pickup_code="", updated_at=WITHDRAWN["time"],
                    collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert not before.order_id
    assert save(hub, aid, version, revision, RECEIVE, [before])
    pending = replace(before, status="pending", pickup_code="TEST-OLD", collected_at="", updated_at=incoming_time,
                      status_raw=PENDING["text"], events=[{**PENDING, "time": incoming_time}])
    assert save(hub, aid, version, revision, RECEIVE, [pending], complete)
    row = hub.parcels()[0]
    assert row["status"] == "collected" and row["pickup_code"] == ""
    assert row["collected_at"] == WITHDRAWN["time"]
    assert {e["text"] for e in row["events"]} >= {WITHDRAWN["text"], PENDING["text"]}
    assert not row["order_id"]


def test_assistant_identity_does_not_cross_different_waybill_carrier_or_explicit_order(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE])
    for changes in ({"tracking_number": "SYNTHETIC_DIFFERENT_WAYBILL"}, {"carrier": "韵达"},
                    {"order_id": "SYNTHETIC_OTHER_ORDER"}):
        old = parcel(RECEIVE, status="collected", pickup_code="", updated_at=WITHDRAWN["time"],
                     collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN],
                     order_id="SYNTHETIC_FIRST_ORDER" if "order_id" in changes else "")
        assert save(hub, aid, version, revision, RECEIVE, [old])
        new = replace(parcel(RECEIVE), **changes)
        assert save(hub, aid, version, revision, RECEIVE, [new], complete=False)
        payload = hub.decode(hub.query("SELECT payload FROM source_parcels WHERE source_id=?", (old.source_id,))[0]["payload"])
        assert payload["status"] != "collected" and WITHDRAWN not in payload["events"]


def test_scope_cas_disabled_scope_and_missing_scope_revision_preserve_everything(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE])
    snapshot = protected(hub)
    assert not save(hub, aid, version + 1, revision, RECEIVE, [parcel(RECEIVE)])
    assert not save(hub, aid, version, revision + 1, RECEIVE, [parcel(RECEIVE)])
    assert not hub.success(aid, SyncResult([parcel(RECEIVE)], source_scope=RECEIVE), expected_version=version)
    assert not save(hub, aid, version, revision, PICKUP, [parcel(PICKUP)])
    assert protected(hub) == snapshot
    assert not hub.configure_source_scopes(aid, [PICKUP], expected_version=version + 1, expected_scope_revision=revision)
    assert not hub.configure_source_scopes(aid, [PICKUP], expected_version=version, expected_scope_revision=revision + 1)
    assert protected(hub) == snapshot


@pytest.mark.parametrize("scope", ["unknown", "../assistant_receive", None, 1, True])
def test_unknown_scope_rejected_without_writes(hub, scope):
    aid, version = account(hub)
    snapshot = protected(hub)
    with pytest.raises(ValueError):
        hub.success(aid, SyncResult([], source_scope=scope), expected_version=version)
    assert protected(hub) == snapshot


def test_cross_scope_id_collision_and_partial_wrong_prefix_are_not_writes(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version)
    item = parcel(RECEIVE)
    assert save(hub, aid, version, revision, RECEIVE, [item])
    before = protected(hub)
    with pytest.raises(ValueError):
        save(hub, aid, version, revision, "", [item])
    with pytest.raises(ValueError):
        save(hub, aid, version, revision, PICKUP, [item], complete=False)
    assert protected(hub) == before


def test_config_scoped_success_and_failure_join_outer_rollback(hub):
    aid, version = account(hub)
    snapshot = protected(hub)
    hub.db.execute("BEGIN")
    revision = config(hub, aid, version, [RECEIVE])
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE)])
    assert hub.scope_failure(aid, RECEIVE, "network_error", "合成网络错误", expected_version=version, expected_scope_revision=revision)
    assert hub.db.in_transaction
    assert hub.parcels()
    assert hub.db.in_transaction
    hub.db.rollback()
    assert protected(hub) == snapshot
    assert hub.parcels() == []


def test_exception_during_second_encode_rolls_back_absence_clocks_and_first_upsert(hub, monkeypatch):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE])
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE, "OLD")])
    original = protected(hub)
    encode = hub.encode
    calls = 0
    def fail(value):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("SYNTHETIC_ENCODE_FAILURE")
        return encode(value)
    monkeypatch.setattr(hub, "encode", fail)
    with pytest.raises(RuntimeError):
        save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE, "ONE"), parcel(RECEIVE, "TWO")])
    assert protected(hub) == original


def test_scope_state_changes_invalidate_local_and_other_connection_projection_cache(hub):
    aid, version = account(hub)
    assert hub.success(aid, SyncResult([parcel()]), expected_version=version)
    assert not hub.parcels()[0]["query_suspended"]
    other = Store(hub.root)
    try:
        revision = config(other, aid, version, [RECEIVE])
        assert hub.parcels()[0]["query_suspended"]
        assert hub.parcels()[0]["last_success"] == next(s for s in other.source_scopes(aid) if s["source_scope"] == "")["last_success"]
        revision = config(hub, aid, version, [""], revision)
        assert not hub.parcels()[0]["query_suspended"]
        assert not other.parcels()[0]["query_suspended"]
    finally:
        other.db.close()


def test_login_authentication_is_independent_and_not_queried_scope_never_ready(hub):
    aid, version = account(hub)
    assert hub.success(aid, SyncResult([]), expected_version=version)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE)])
    current = hub.account(aid)
    assert current["auth_state"] == "authenticated" and current["status"] == "partial"
    assert current["source_scope_query"]["status"] == "partial"
    assert hub.scope_failure(aid, PICKUP, "verification_required", "合成：亲友待取需要官方验证", expected_version=version, expected_scope_revision=revision)
    current = hub.account(aid)
    assert current["auth_state"] == "authenticated" and current["status"] != "ready"
    assert next(s for s in current["source_scopes"] if s["source_scope"] == PICKUP)["status"] == "verification_required"


def test_non_pdd_cannot_opt_in_and_unconfigured_assistant_result_is_rejected(hub):
    aid, version = account(hub, "cainiao")
    before = protected(hub)
    with pytest.raises(ValueError):
        config(hub, aid, version, [RECEIVE])
    with pytest.raises(ValueError):
        save(hub, aid, version, 0, RECEIVE, [parcel(RECEIVE)])
    assert protected(hub) == before


def test_default_duplicate_source_upserts_keep_legacy_last_value_semantics(hub):
    aid, version = account(hub, "fengchao")
    old = parcel(title="SYNTHETIC_FIRST")
    new = replace(old, title="SYNTHETIC_LAST")
    assert hub.success(aid, SyncResult([old, new]), expected_version=version)
    rows = hub.query("SELECT payload FROM source_parcels")
    assert len(rows) == 1 and hub.decode(rows[0]["payload"])["title"] == "SYNTHETIC_LAST"


@pytest.mark.parametrize("confirmed,payload", [(True, {"synthetic": "new"}), (False, {"synthetic": "unconfirmed"}), (False, {})])
def test_new_authorization_generation_never_inherits_scope_ready_code(hub, monkeypatch, confirmed, payload):
    aid, version = account(hub)
    revision = config(hub, aid, version, [PICKUP])
    monkeypatch.setattr(storage, "now", lambda: OLD)
    assert save(hub, aid, version, revision, PICKUP, [parcel(PICKUP)])
    assert not hub.parcels()[0]["pickup_code_needs_review"]
    monkeypatch.setattr(storage, "now", lambda: NEW)
    assert hub.save_credentials(aid, payload, expected_version=version, confirmed=confirmed)
    current = hub.account(aid)
    assert current["credentials_version"] == version + 1
    assert current["source_scope_query"]["status"] != "ready"
    state = next(s for s in current["source_scopes"] if s["source_scope"] == PICKUP)
    assert state["status"] == "not_queried" and state["last_success"] == OLD
    row = hub.parcels()[0]
    assert row["seen_at"] == OLD and row["last_success"] == OLD
    assert row["pickup_code_needs_review"] and row["sources"][0]["health"] == "not_queried"


@pytest.mark.parametrize("kind,auth_state", [("auth_expired", "expired"), ("verification_required", "verification"), ("upstream_error", "authenticated")])
def test_global_query_failure_overrides_old_scope_ready_without_losing_clock(hub, monkeypatch, kind, auth_state):
    aid, version = account(hub)
    revision = config(hub, aid, version, [PICKUP])
    monkeypatch.setattr(storage, "now", lambda: OLD)
    assert save(hub, aid, version, revision, PICKUP, [parcel(PICKUP)])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    assert hub.failure(aid, kind, "合成全局查询失败", expected_version=version,
                       credentials_update={"synthetic": "rotated_same_generation"})
    current = hub.account(aid)
    assert current["auth_state"] == auth_state
    assert current["source_scope_query"]["status"] != "ready"
    row = hub.parcels()[0]
    assert row["pickup_code_needs_review"] and row["sources"][0]["health"] == kind
    assert row["seen_at"] == OLD and row["last_success"] == OLD
    assert all(s["last_success"] is None for s in hub.source_scopes(aid) if s["source_scope"] != PICKUP)


def test_one_scope_recovery_cannot_revive_another_after_global_failure(hub, monkeypatch):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    monkeypatch.setattr(storage, "now", lambda: OLD)
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE, "RECV")])
    assert save(hub, aid, version, revision, PICKUP, [parcel(PICKUP, "PICK")])
    assert hub.failure(aid, "auth_expired", "合成全局登录失效", expected_version=version)
    monkeypatch.setattr(storage, "now", lambda: NEW)
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE, "RECV")])
    current = hub.account(aid)
    assert current["auth_state"] == "authenticated" and current["status"] == "partial"
    state = next(s for s in current["source_scopes"] if s["source_scope"] == PICKUP)
    assert state["status"] == "not_queried" and state["last_success"] == OLD
    stale = next(p for p in hub.parcels() if p["tracking_number"].endswith("PICK"))
    assert stale["pickup_code_needs_review"] and stale["sources"][0]["health"] == "not_queried"


def test_module_auth_error_does_not_become_global_login_failure(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE])
    assert save(hub, aid, version, revision, RECEIVE, [parcel(RECEIVE)])
    assert hub.scope_failure(aid, RECEIVE, "auth_expired", "合成模块需要授权", expected_version=version, expected_scope_revision=revision)
    current = hub.account(aid)
    assert current["status"] == "partial" and current["auth_state"] == "authenticated"
    assert next(s for s in current["source_scopes"] if s["source_scope"] == RECEIVE)["status"] == "auth_expired"


def test_late_scope_failure_cannot_touch_disabled_parent_or_global_auth_error(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE])
    hub.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    before = protected(hub)
    assert not hub.scope_failure(aid, RECEIVE, "schema", "合成迟到错误", expected_version=version, expected_scope_revision=revision)
    assert protected(hub) == before
    hub.write("UPDATE accounts SET enabled=1 WHERE id=?", (aid,))
    assert hub.failure(aid, "auth_expired", "合成真实全局失效", expected_version=version)
    before = protected(hub)
    assert not hub.scope_failure(aid, RECEIVE, "schema", "合成迟到错误", expected_version=version, expected_scope_revision=revision)
    assert protected(hub) == before
    for value in (True, False, "1", 1.0):
        with pytest.raises(ValueError):
            hub.scope_failure(aid, RECEIVE, "schema", "合成错误", expected_version=value, expected_scope_revision=revision)


def test_connected_initial_scope_is_waiting_not_fake_error(hub):
    aid, version = account(hub)
    config(hub, aid, version, [""])
    current = hub.account(aid)
    assert current["source_scopes"][0]["status"] == "not_queried"
    assert "异常" not in current["source_scope_query"]["message"]


def test_two_connections_serialize_configuration_cas_before_first_read(hub):
    aid, version = account(hub)
    other = Store(hub.root)
    first_read = threading.Event()
    second_started = threading.Event()
    second_done = threading.Event()
    actual = hub.db
    class Cursor:
        def __init__(self, cursor): self.cursor = cursor
        def fetchone(self):
            row = self.cursor.fetchone()
            first_read.set()
            assert second_started.wait(3)
            # An old read-before-BEGIN implementation lets the other writer
            # finish here and then overwrites its same revision with stale CAS.
            second_done.wait(.25)
            return row
    class Connection:
        armed = True
        def __getattr__(self, key): return getattr(actual, key)
        def execute(self, sql, params=()):
            cursor = actual.execute(sql, params)
            if self.armed and sql == "SELECT * FROM accounts WHERE id=?":
                self.armed = False
                return Cursor(cursor)
            return cursor
    hub.db = Connection()
    def first(): return hub.configure_source_scopes(aid, [RECEIVE], expected_version=version, expected_scope_revision=0)
    def second():
        second_started.set()
        try: return other.configure_source_scopes(aid, [PICKUP], expected_version=version, expected_scope_revision=0)
        finally: second_done.set()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(first)
            assert first_read.wait(3)
            two = pool.submit(second)
            assert one.result(timeout=5) == {"revision": 1, "active_scopes": [RECEIVE]}
            assert two.result(timeout=5) is False
        assert {s["source_scope"] for s in other.source_scopes(aid) if s["enabled"]} == {RECEIVE}
        assert other.account(aid)["source_scope_revision"] == 1
    finally:
        hub.db = actual
        other.db.close()


def test_accounts_metadata_remains_batched_and_secret_free(hub):
    ids = [account(hub)[0] for _ in range(15)]
    for aid in ids[:2]:
        config(hub, aid, hub.account(aid)["credentials_version"], [RECEIVE])
    query = hub.query
    calls = []
    def counted(sql, params=()):
        calls.append(sql)
        return query(sql, params)
    hub.query = counted
    values = hub.accounts()
    assert len(calls) == 3 and len(values) == 15
    assert all("credentials" not in value for value in values)
    assert sum("source_scopes" in value for value in values) == 2


def test_merged_sources_keep_scope_specific_clock_health_and_fresh_code(hub, monkeypatch):
    aid, version = account(hub)
    monkeypatch.setattr(storage, "now", lambda: OLD)
    original = parcel("", "SHARED", title="SYNTHETIC_PRODUCT", pickup_code="TEST-CACHED")
    assert hub.success(aid, SyncResult([original]), expected_version=version)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    receive = replace(original, source_id=RECEIVE + ":SHARED", title="", pickup_code="")
    pickup = replace(original, source_id=PICKUP + ":SHARED", title="", pickup_code="TEST-FRESH")
    assert save(hub, aid, version, revision, RECEIVE, [receive])
    assert save(hub, aid, version, revision, PICKUP, [pickup])
    records = hub.parcels()
    assert len(records) == 1 and records[0]["pickup_code"] == "TEST-FRESH"
    assert records[0]["title"] == "SYNTHETIC_PRODUCT" and not records[0]["query_suspended"]
    assert not records[0]["pickup_code_needs_review"]
    sources = {s["source_scope"]: s for s in records[0]["sources"]}
    assert sources[""]["source_scope_enabled"] is False and sources[""]["last_success"] == OLD
    assert sources[""]["health"] == "paused"
    assert sources[RECEIVE]["source_scope_enabled"] and sources[RECEIVE]["last_success"] == NEW
    assert sources[PICKUP]["source_scope_enabled"] and sources[PICKUP]["last_success"] == NEW
    codes = {s["source_scope"]: s for s in records[0]["pickup_code_sources"]}
    assert not codes[""]["eligible"] and codes[PICKUP]["eligible"]


@pytest.mark.parametrize("scope", [RECEIVE, PICKUP])
@pytest.mark.parametrize("other_code,conflict", [("01-02-0034", False), ("1-2-34", True), ("99-88-7777", True)])
def test_cached_assistant_display_code_normalization_preserves_payload_and_real_code_conflicts(hub, monkeypatch, scope, other_code, conflict):
    aid, version = account(hub)
    monkeypatch.setattr(storage, "now", lambda: OLD)
    original = parcel("", "SHARED", pickup_code=other_code)
    assert hub.success(aid, SyncResult([original]), expected_version=version)
    revision = config(hub, aid, version, [scope])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    assistant = replace(original, source_id=scope + ":SHARED", pickup_code="取件码 01-02-0034")
    # Deliberately write an older-format typed assistant observation. Read
    # projection, including its inventory marker, must not rewrite the DB.
    result = SyncResult([assistant], source_scope=scope, complete=True,
        current_inventory_source_ids=(assistant.source_id,) if scope == PICKUP else ())
    assert hub.success(aid, result, expected_version=version, expected_scope_revision=revision)
    before = copy.deepcopy(hub.query("SELECT * FROM source_parcels"))
    # Failed/current-scope health makes both old instructions eligible for
    # comparison; otherwise the live inventory wins the paused cache.
    assert hub.scope_failure(aid, scope, "schema", "合成结构异常", expected_version=version,
        expected_scope_revision=revision)
    row = hub.parcels()[0]
    sources = {s.get("source_scope", ""): s for s in row["pickup_code_sources"]}
    assert sources[scope]["pickup_code"] == "01-02-0034"
    assert sources[""]["pickup_code"] == other_code
    assert row["pickup_code_conflict"] is conflict
    assert row["status"] == "pending" and not row["manual_collected"]
    assert hub.query("SELECT * FROM source_parcels") == before
    stored = next(source for source in before if source["source_scope"] == scope)
    assert hub.decode(stored["payload"])["pickup_code"] == "取件码 01-02-0034"


def test_legacy_shopping_pickup_code_does_not_use_assistant_normalization(hub):
    aid, version = account(hub)
    assert hub.success(aid, SyncResult([parcel("", pickup_code="取件码 01-02-0034")]), expected_version=version)
    row = hub.parcels()[0]
    assert row["pickup_code"] == "取件码 01-02-0034"
    assert row["pickup_code_sources"][0]["pickup_code"] == "取件码 01-02-0034"


def test_global_failure_is_atomic_with_scope_freshness_and_outer_rollback(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version, [PICKUP])
    assert save(hub, aid, version, revision, PICKUP, [parcel(PICKUP)])
    before = protected(hub)
    assert not hub.parcels()[0]["pickup_code_needs_review"]
    hub.db.execute("BEGIN")
    assert hub.failure(aid, "auth_expired", "合成全局失败", expected_version=version)
    assert hub.db.in_transaction and hub.parcels()[0]["pickup_code_needs_review"]
    hub.db.rollback()
    assert protected(hub) == before
    assert not hub.parcels()[0]["pickup_code_needs_review"]


def test_legacy_schema_migration_preserves_credentials_payload_and_default_api(tmp_path):
    directory = tmp_path / "synthetic_legacy_database"
    directory.mkdir()
    key = Fernet.generate_key()
    (directory / "encryption.key").write_bytes(key)
    (directory / "household-access.key").write_text("SYNTHETIC_ACCESS_ONLY", "utf-8")
    cipher = Fernet(key)
    credentials = cipher.encrypt(json.dumps({"synthetic": "legacy_private"}).encode()).decode()
    item = parcel()
    payload = cipher.encrypt(json.dumps(asdict(item)).encode()).decode()
    db = sqlite3.connect(directory / "hub.sqlite3")
    db.executescript("""
      CREATE TABLE accounts(id TEXT PRIMARY KEY,provider TEXT NOT NULL,label TEXT NOT NULL,owner TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '',credentials TEXT,credentials_version INTEGER NOT NULL DEFAULT 0,
        auth_state TEXT NOT NULL DEFAULT 'unknown',auth_version INTEGER NOT NULL DEFAULT -1,enabled INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'not_connected',message TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,last_attempt TEXT,
        last_success TEXT,parcel_count INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE source_parcels(account_id TEXT NOT NULL REFERENCES accounts(id),source_id TEXT NOT NULL,payload TEXT NOT NULL,
        seen_at TEXT NOT NULL,absent INTEGER NOT NULL DEFAULT 0,superseded INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(account_id,source_id));
    """)
    db.execute("INSERT INTO accounts(id,provider,label,credentials,credentials_version,auth_state,auth_version,status,created_at,last_success) VALUES(?,?,?,?,?,?,?,?,?,?)",
               ("SYNTHETIC_ACCOUNT", "pdd", "合成旧账号", credentials, 1, "authenticated", 1, "ready", OLD, OLD))
    db.execute("INSERT INTO source_parcels(account_id,source_id,payload,seen_at) VALUES(?,?,?,?)",
               ("SYNTHETIC_ACCOUNT", item.source_id, payload, OLD))
    db.commit()
    db.close()
    migrated = Store(directory)
    try:
        assert migrated.query("SELECT credentials FROM accounts")[0]["credentials"] == credentials
        source = migrated.query("SELECT payload,source_scope,seen_at FROM source_parcels")[0]
        assert source == {"payload": payload, "source_scope": "", "seen_at": OLD}
        assert "source_scopes" not in migrated.account("SYNTHETIC_ACCOUNT")
        assert migrated.parcels()[0]["pickup_code"] == item.pickup_code
        assert migrated.success("SYNTHETIC_ACCOUNT", SyncResult([]), expected_version=1)
        assert migrated.query("SELECT absent FROM source_parcels")[0]["absent"] == 1
    finally:
        migrated.db.close()


@pytest.mark.parametrize("old_scope,new_scope", [(RECEIVE, PICKUP), (PICKUP, RECEIVE), ("", RECEIVE)])
@pytest.mark.parametrize("incoming_time", ["", "2026-01-01 10:00:00", "QUERY_ONLY"])
def test_cross_scope_old_or_undated_pending_cannot_revive_explicit_pickup(hub, monkeypatch, old_scope, new_scope, incoming_time):
    aid, version = account(hub)
    revision = config(hub, aid, version, ["", RECEIVE, PICKUP])
    taken = parcel(old_scope, "TAKEN", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK", status="collected", pickup_code="",
                   updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert save(hub, aid, version, revision, old_scope, [taken])
    if old_scope == "":
        revision = config(hub, aid, version, [new_scope], revision)
    monkeypatch.setattr(storage, "now", lambda: NEW)
    events = [] if incoming_time == "QUERY_ONLY" else [{**PENDING, "time": incoming_time}]
    pending = parcel(new_scope, "PENDING", tracking_number=taken.tracking_number,
                     updated_at=NEW if incoming_time == "QUERY_ONLY" else incoming_time, events=events)
    assert save(hub, aid, version, revision, new_scope, [pending])
    records = hub.parcels()
    assert len(records) == 1
    row = records[0]
    assert row["status"] == "collected" and row["collected_at"] == WITHDRAWN["time"]
    assert row["pickup_code"] == "" and not row["manual_collected"]
    assert all(not source["eligible"] for source in row["pickup_code_sources"])
    assert len(row["sources"]) == 2
    assert any(event["text"] == WITHDRAWN["text"] for event in row["events"])


@pytest.mark.parametrize("when,text", [
    (WITHDRAWN["time"], PENDING["text"]),
    (PENDING["time"], PENDING["text"]),
    (PENDING["time"], "合成：撤回原签收，快件重新派送中"),
])
def test_cross_scope_real_equal_later_activity_or_explicit_redelivery_is_not_hidden(hub, when, text):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    taken = parcel(RECEIVE, "TAKEN", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK", status="collected", pickup_code="",
                   updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert save(hub, aid, version, revision, RECEIVE, [taken])
    pending = parcel(PICKUP, "PENDING", tracking_number=taken.tracking_number, updated_at=when,
                     status_raw=text, events=[{"time": when, "text": text}])
    assert save(hub, aid, version, revision, PICKUP, [pending])
    row = hub.parcels()[0]
    assert row["status"] in {"pending", "in_transit", "exception"}
    assert row["collected_at"] == "" and row["status_conflict"]


def test_scope_guard_does_not_hide_other_account_or_current_provider_inventory(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE])
    taken = parcel(RECEIVE, "TAKEN", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK", status="collected", pickup_code="",
                   updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert save(hub, aid, version, revision, RECEIVE, [taken])
    other, other_version = account(hub)
    other_revision = config(hub, other, other_version, [PICKUP])
    waiting = parcel(PICKUP, "PENDING", tracking_number=taken.tracking_number, updated_at="", events=[{**PENDING, "time": ""}])
    assert save(hub, other, other_version, other_revision, PICKUP, [waiting])
    assert hub.parcels()[0]["status"] == "pending"
    locker, locker_version = account(hub, "fengchao")
    assert hub.success(locker, SyncResult([replace(waiting, source_id="SYNTHETIC_NATIVE_STOCK")]), expected_version=locker_version)
    assert hub.parcels()[0]["status"] == "pending"


def test_undated_native_terminal_never_hides_dated_actual_pending(hub, monkeypatch):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    waiting = parcel(PICKUP, "PENDING", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK")
    assert save(hub, aid, version, revision, PICKUP, [waiting])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    undated = parcel(RECEIVE, "NATIVE", tracking_number=waiting.tracking_number, status="collected", pickup_code="",
                     completion_basis="native_pickup", updated_at="", collected_at="", status_raw="合成：已取走", events=[])
    assert save(hub, aid, version, revision, RECEIVE, [undated])
    assert hub.parcels()[0]["status"] == "pending"


def test_unconfigured_legacy_merge_does_not_get_new_scope_priority(hub):
    aid, version = account(hub)
    taken = parcel("", "TAKEN", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK", status="collected", pickup_code="",
                   updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert hub.success(aid, SyncResult([taken]), expected_version=version)
    waiting = parcel("", "PENDING", tracking_number=taken.tracking_number, updated_at="", events=[{**PENDING, "time": ""}])
    assert hub.success(aid, SyncResult([waiting], complete=False), expected_version=version)
    assert hub.parcels()[0]["status"] == "pending"


def test_cross_scope_explicit_different_orders_keep_existing_conflict_path(hub):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    taken = parcel(RECEIVE, "TAKEN", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK", order_id="SYNTHETIC_ORDER_A",
                   status="collected", pickup_code="", updated_at=WITHDRAWN["time"],
                   collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert save(hub, aid, version, revision, RECEIVE, [taken])
    waiting = parcel(PICKUP, "WAITING", tracking_number=taken.tracking_number, order_id="SYNTHETIC_ORDER_B",
                     updated_at="", events=[{**PENDING, "time": ""}])
    assert save(hub, aid, version, revision, PICKUP, [waiting])
    row = hub.parcels()[0]
    assert row["status"] == "pending" and row["status_conflict"]
    assert row["collected_at"] == "" and len(row["sources"]) == 2


@pytest.mark.parametrize("when", [WITHDRAWN["time"], PENDING["time"]])
@pytest.mark.parametrize("typed_status", ["pending", "in_transit", "exception"])
def test_cross_scope_typed_actual_activity_with_unrecognized_text_is_not_hidden(hub, when, typed_status):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    taken = parcel(RECEIVE, "TAKEN", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK", status="collected", pickup_code="",
                   updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert save(hub, aid, version, revision, RECEIVE, [taken])
    text = "合成：快件派送异常，等待联系处理" if typed_status == "exception" else "合成：包裹物理节点补充"
    active = parcel(PICKUP, "ACTIVE", tracking_number=taken.tracking_number, status=typed_status,
                    updated_at=when, status_raw=text, events=[{"time": when, "text": text}])
    assert save(hub, aid, version, revision, PICKUP, [active])
    row = hub.parcels()[0]
    assert row["status"] != "collected" and row["collected_at"] == "" and row["status_conflict"]


@pytest.mark.parametrize("when", [WITHDRAWN["time"], PENDING["time"]])
def test_cross_scope_known_dated_activity_survives_an_undated_neutral_tail(hub, when):
    aid, version = account(hub)
    revision = config(hub, aid, version, [RECEIVE, PICKUP])
    taken = parcel(RECEIVE, "TAKEN", tracking_number="SYNTHETIC_SHARED_SCOPE_TRACK", status="collected", pickup_code="",
                   updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"], status_raw=WITHDRAWN["text"], events=[WITHDRAWN])
    assert save(hub, aid, version, revision, RECEIVE, [taken])
    active = parcel(PICKUP, "ACTIVE", tracking_number=taken.tracking_number, updated_at=when,
                    events=[{**PENDING, "time": when}, {"time": "", "text": "合成：客服提示补充"}])
    assert save(hub, aid, version, revision, PICKUP, [active])
    assert hub.parcels()[0]["status"] != "collected"
