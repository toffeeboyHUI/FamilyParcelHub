"""Synthetic freshness/performance invariants; no real accounts or network."""
from copy import deepcopy
import json
import sqlite3
import threading

from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import Parcel, SyncResult
from app.storage import Store


STAMP = "2026-10-24T10:00:00+08:00"


def populated(tmp_path):
    store = Store(tmp_path / "synthetic-db")
    aid = store.add_account("cainiao", "合成查询账号", phone="19900000001")["id"]
    store.save_credentials(aid, {"synthetic": "SYNTHETIC_CREDENTIAL_NEVER_IN_PROJECTION"})
    store.success(aid, SyncResult([Parcel("SYNTHETIC-SOURCE", tracking_number="SYNTHETIC-TRACK", carrier="中通",
                                        status="pending", phone="19900000001", pickup_code="SYNTHETIC-CODE",
                                        updated_at=STAMP, events=[{"time": STAMP, "text": "合成快递到站，凭码领取"}])]))
    return store, aid


def test_repeated_projection_skips_decrypt_and_returns_independent_graphs(tmp_path, monkeypatch):
    store, _ = populated(tmp_path)
    original = store.decode
    reads = []
    monkeypatch.setattr(store, "decode", lambda blob: (reads.append(True), original(blob))[1])
    first = store.parcels()
    count = len(reads)
    assert count > 0
    second = store.parcels()
    assert first == second and len(reads) == count
    second[0]["events"][0]["text"] = "SYNTHETIC_CALLER_MUTATION"
    second[0]["sources"].clear()
    assert store.parcels() == first
    assert sum(len(blob) for blob in store._projection_cache.values()) <= store.PROJECTION_CACHE_BYTES
    store.db.close()


def test_trace_completion_invalidates_cached_pending_immediately(tmp_path):
    store, aid = populated(tmp_path)
    assert store.parcels()[0]["status"] == "pending"
    version = store.account(aid)["credentials_version"]
    assert store.save_trace(aid, "SYNTHETIC-SOURCE", [
        {"time": "2026-10-24T12:00:00+08:00", "text": "收件人已从驿站取走快递", "stage": "已取走"}
    ], version)
    current = store.parcels()[0]
    assert current["status"] == "collected" and current["pickup_code"] == ""
    assert current["manual_collected"] is False
    store.db.close()


def test_manual_phone_account_and_source_changes_invalidate_without_ttl(tmp_path):
    store, aid = populated(tmp_path)
    original = store.parcels()[0]
    assert store.set_collected(original["id"], True)
    assert store.parcels()[0]["manual_collected"] is True
    assert store.set_collected(original["id"], False)
    assert store.parcels()[0]["manual_collected"] is False
    store.import_phones([{"owner": "合成新家人归属", "phone": "19900000001"}])
    assert store.parcels()[0]["owner"] == "合成新家人归属"
    store.failure(aid, "network_error", "合成网络失败")
    assert store.parcels()[0]["pickup_code_needs_review"] is True
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    assert store.parcels() == []
    store.write("UPDATE accounts SET enabled=1,status='ready' WHERE id=?", (aid,))
    assert store.parcels()[0]["pickup_code"] == "SYNTHETIC-CODE"
    store.db.close()


def test_external_database_write_invalidates_process_projection(tmp_path):
    store, aid = populated(tmp_path)
    first = store.parcels()[0]
    row = store.query("SELECT payload FROM source_parcels WHERE account_id=?", (aid,))[0]
    payload = store.decode(row["payload"])
    payload["title"] = "合成外部维护后的标题"
    connection = sqlite3.connect(store.root / "hub.sqlite3")
    with connection:
        connection.execute("UPDATE source_parcels SET payload=? WHERE account_id=?", (store.encode(payload), aid))
    connection.close()
    second = store.parcels()[0]
    assert second["title"] != first["title"] and second["title"] == payload["title"]
    store.db.close()


def test_transactional_order_read_cannot_escape_into_cache_after_rollback(tmp_path):
    store = Store(tmp_path / "synthetic-db")
    aid = store.add_account("jd", "合成订单账号")["id"]
    store.success(aid, SyncResult([Parcel("SYNTHETIC-ORDER", record_kind="order", order_id="SYNTHETIC-ORDER-ID", title="合成旧标题")]))
    old = store.orders()
    payload = store.decode(store.query("SELECT payload FROM source_parcels")[0]["payload"])
    payload["title"] = "合成未提交标题"
    store.db.execute("BEGIN")
    store.db.execute("UPDATE source_parcels SET payload=?", (store.encode(payload),))
    assert store.orders()[0]["title"] == payload["title"]
    store.db.rollback()
    assert store.orders() == old
    store.db.close()


def test_transactional_parcel_read_keeps_parent_transaction_and_rollback_intact(tmp_path):
    store, aid = populated(tmp_path)
    old = store.parcels()
    payload = store.decode(store.query("SELECT payload FROM source_parcels WHERE account_id=?", (aid,))[0]["payload"])
    payload["title"] = "SYNTHETIC_UNCOMMITTED_TITLE"
    store.db.execute("BEGIN")
    store.db.execute("UPDATE source_parcels SET payload=? WHERE account_id=?", (store.encode(payload), aid))
    assert store.parcels()[0]["title"] == payload["title"]
    assert store.db.in_transaction is True
    store.db.rollback()
    assert store.parcels() == old
    store.db.close()


def test_old_credentials_cas_failure_keeps_cached_projection_true(tmp_path):
    store, aid = populated(tmp_path)
    version = store.account(aid)["credentials_version"]
    old = store.parcels()
    store.save_credentials(aid, {"synthetic": "SYNTHETIC_NEW_GENERATION"})
    assert store.success(aid, SyncResult([]), expected_version=version) is False
    assert store.parcels()[0]["id"] == old[0]["id"]
    assert store.parcels()[0]["absent"] is False
    store.db.close()


def test_accounts_are_two_batch_reads_and_keep_exact_safe_contract(tmp_path):
    store, _ = populated(tmp_path)
    for n in range(9):
        store.add_account("fengchao", f"合成账号{n}")
    expected = [store.account(row["id"]) for row in store.query("SELECT id FROM accounts ORDER BY created_at")]
    statements = []
    store.db.set_trace_callback(statements.append)
    actual = store.accounts()
    store.db.set_trace_callback(None)
    assert actual == expected
    assert len([sql for sql in statements if sql.startswith("SELECT")]) == 2
    assert "SYNTHETIC_CREDENTIAL_NEVER_IN_PROJECTION" not in json.dumps(actual)
    assert all("credentials" not in row for row in actual)
    store.db.close()


def test_disabled_account_history_only_decodes_its_own_sources_and_never_writes(tmp_path, monkeypatch):
    store, aid = populated(tmp_path)
    other = store.add_account("cainiao", "合成其他账号")["id"]
    store.success(other, SyncResult([Parcel("SYNTHETIC-OTHER", tracking_number="SYNTHETIC-OTHER-TRACK", carrier="中通", title="不应出现在单账号历史")]))
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    assert all(row["account_id"] != aid for row in store.parcels())
    other_payload = store.query("SELECT payload FROM source_parcels WHERE account_id=?", (other,))[0]["payload"]
    original = store.decode
    reads = []
    monkeypatch.setattr(store, "decode", lambda blob: (reads.append(blob), original(blob))[1])
    before_changes = store.db.total_changes
    history = store.account_history(aid)
    assert store.db.total_changes == before_changes
    assert other_payload not in reads
    assert history["history_only"] and history["account_id"] == aid
    assert len(history["parcels"]) == 1 and history["orders"] == []
    row = history["parcels"][0]
    assert row["history_only"] is True and row["current_pickup"] is False
    assert row["pickup_code"] == "SYNTHETIC-CODE" and row["updated_at"] == STAMP
    assert all(not s["eligible"] and not s["fallback_eligible"] for s in row["pickup_code_sources"])
    assert "SYNTHETIC_CREDENTIAL_NEVER_IN_PROJECTION" not in json.dumps(history)
    assert store.parcels()[0]["account_id"] == other
    store.db.close()


def test_history_endpoint_is_protected_read_only_and_does_not_query_provider(tmp_path):
    class NoQuery:
        def sync(self, credentials):
            raise AssertionError("History must never contact a platform")
    app = create_app(tmp_path / "synthetic-db", {"cainiao": NoQuery()}, scheduler=False)
    store = app.state.store
    aid = store.add_account("cainiao", "合成历史账号")["id"]
    store.success(aid, SyncResult([Parcel("SYNTHETIC-HISTORY", title="合成原始标题")]))
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    with TestClient(app) as client:
        route = f"/api/accounts/{aid}/history"
        assert client.get(route).status_code == 401
        assert client.post("/api/session", json={"code": store.access_code}).status_code == 200
        changes = store.db.total_changes
        response = client.get(route)
        assert response.status_code == 200 and response.json()["history_only"] is True
        assert store.db.total_changes == changes
        assert client.get("/api/accounts/SYNTHETIC-MISSING/history").status_code == 404
    store.db.close()


def test_not_due_and_disabled_background_accounts_do_not_export_or_query(tmp_path, monkeypatch):
    class NoQuery:
        def sync(self, credentials):
            raise AssertionError("A skipped scheduler task must not contact a platform")
    app = create_app(tmp_path / "synthetic-db", {"cainiao": NoQuery()}, scheduler=False)
    store = app.state.store
    aid = store.add_account("cainiao", "合成无需查询账号")["id"]
    store.save_credentials(aid, {"synthetic": "SYNTHETIC"})
    store.success(aid, SyncResult([]))
    exports = []
    exporter = app.state.refresh_mobile_report.__self__
    monkeypatch.setattr(exporter, "request", lambda: exports.append(True))
    assert app.state.sync_one(aid, manual=False) == "skipped"
    assert exports == []
    app.state.sync_all(manual=False)
    assert exports == []
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    assert app.state.sync_one(aid, manual=False) == "skipped" and exports == []
    store.db.close()
