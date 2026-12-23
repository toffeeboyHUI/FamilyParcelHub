"""Synthetic persisted in-flight query recovery, without real network calls."""
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import Parcel, SyncResult


def test_startup_recovers_abandoned_sync_without_losing_login_or_last_records(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN",
                "HUB_TRUSTED_LAN_CIDRS", "HUB_TRUSTED_LAN_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    app = create_app(tmp_path, {}, scheduler=False)
    store = app.state.store
    account = store.add_account("pdd", "SYNTHETIC_RESTART_ACCOUNT")["id"]
    store.save_credentials(account, {"token": "SYNTHETIC_PRIVATE_RESTART"})
    store.success(account, SyncResult([Parcel("SYNTHETIC_SOURCE", status="pending", pickup_code="TEST-ONLY")]))
    before = store.account(account, secret=True)
    assert store.begin_sync(account, before["credentials_version"])
    attempt = store.account(account)["last_attempt"]
    paused = store.add_account("cainiao", "SYNTHETIC_AUTH_BLOCKED")["id"]
    store.write("UPDATE accounts SET status='auth_expired' WHERE id=?", (paused,))
    with TestClient(app):
        after = store.account(account, secret=True)
        assert after["status"] == "network_error" and "服务重启中断" in after["message"]
        for key in ("credentials", "credentials_version", "last_success", "parcel_count"):
            assert after[key] == before[key]
        assert after["last_attempt"] == attempt
        assert store.parcels()[0]["status"] == "pending"
        assert store.account(paused)["status"] == "auth_expired"
        assert not app.state.sync_policy.info(after)["auto_paused"]
    store.db.close()
