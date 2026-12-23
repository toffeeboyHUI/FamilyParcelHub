"""Synthetic sessions only: a rotated credential must survive partial failures."""

from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import Parcel, ProviderError, SyncResult
from app.storage import Store


def test_failed_page_keeps_parcels_and_rotated_session_encrypted(tmp_path):
    store = Store(tmp_path)
    try:
        aid = store.add_account("fengchao", "合成账号")["id"]
        store.save_credentials(aid, {"authorization": "SYNTHETIC-OLD"})
        store.success(aid, SyncResult([Parcel("SYNTHETIC", status="pending")]))
        old = store.account(aid, secret=True)
        assert store.failure(aid, "network_error", "合成后续页失败",
                             expected_version=old["credentials_version"],
                             credentials_update={"authorization": "SYNTHETIC-ROTATED"})
        current = store.account(aid, secret=True)
        assert current["credentials"] == {"authorization": "SYNTHETIC-ROTATED"}
        assert current["credentials_version"] == old["credentials_version"]
        assert current["status"] == "network_error"
        assert current["last_success"] == old["last_success"]
        assert store.parcels()[0]["status"] == "pending"
        raw = store.query("SELECT credentials FROM accounts WHERE id=?", (aid,))[0]["credentials"]
        assert "SYNTHETIC-ROTATED" not in raw
        assert "ROTATED" not in str(store.query("SELECT * FROM activity"))
    finally:
        store.db.close()


def test_old_generation_cannot_replace_fresh_login_or_error_status(tmp_path):
    store = Store(tmp_path)
    try:
        aid = store.add_account("fengchao", "合成账号")["id"]
        store.save_credentials(aid, {"authorization": "SYNTHETIC-OLD"})
        version = store.account(aid)["credentials_version"]
        store.save_credentials(aid, {"authorization": "SYNTHETIC-NEW-LOGIN"})
        assert not store.failure(aid, "network_error", "合成旧查询失败", expected_version=version,
                                 credentials_update={"authorization": "SYNTHETIC-OLD-ROTATED"})
        current = store.account(aid, secret=True)
        assert current["credentials"]["authorization"] == "SYNTHETIC-NEW-LOGIN"
        assert current["status"] == "connected"
    finally:
        store.db.close()


def test_sync_failure_passes_rotated_session_to_store_without_exposing_it(tmp_path):
    class Provider:
        def sync(self, credentials):
            error = ProviderError("network_error", "合成后续页失败，已保留结果")
            error.credentials_update = {"authorization": "SYNTHETIC-ROTATED"}
            raise error

    app = create_app(tmp_path, providers={"fengchao": Provider()}, scheduler=False)
    store = app.state.store
    aid = store.add_account("fengchao", "合成账号")["id"]
    store.save_credentials(aid, {"authorization": "SYNTHETIC-OLD"})
    app.state.sync_one(aid)
    assert store.account(aid, secret=True)["credentials"] == {"authorization": "SYNTHETIC-ROTATED"}
    assert store.account(aid)["status"] == "network_error"
    with TestClient(app) as client:
        code = store.access_code
        response = client.post("/api/session", json={"code": code})
        assert response.status_code == 200
        dashboard = client.get("/api/dashboard")
        assert dashboard.status_code == 200
        assert "SYNTHETIC-ROTATED" not in dashboard.text
    store.db.close()
