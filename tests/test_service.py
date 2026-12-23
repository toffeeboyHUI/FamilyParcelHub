from fastapi.testclient import TestClient
import threading

import pytest

from app.main import create_app
from app.providers.base import Parcel, ProviderError, SyncResult


class FakeProvider:
    def __init__(self):
        self.error = False

    def sync(self, credentials):
        if self.error:
            raise ProviderError("auth_expired", "登录已失效，请重新授权")
        return SyncResult([Parcel("synthetic-parcel", "SYNTHETIC001", "合成承运商", "pending", pickup_code="TEST-ONLY")])


def test_authentication_and_credentials_never_returned(tmp_path):
    fake = FakeProvider()
    app = create_app(tmp_path, {"cainiao": fake}, scheduler=False)
    client = TestClient(app)
    assert client.get("/api/dashboard").status_code == 401
    assert client.post("/api/session", json={"code": "错误的访问码"}).status_code == 401
    assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
    account = client.post("/api/accounts", json={"provider": "cainiao", "label": "合成测试账号"}).json()
    app.state.store.save_credentials(account["id"], {"cookies": {"synthetic": "DO_NOT_EXPOSE"}})
    app.state.sync_one(account["id"])
    result = client.get("/api/dashboard")
    assert "DO_NOT_EXPOSE" not in result.text
    assert result.json()["counts"]["pending"] == 1
    fake.error = True
    app.state.sync_one(account["id"])
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["counts"]["pending"] == 1
    assert dashboard["accounts"][0]["status"] == "auth_expired"


def test_local_session_rejects_rebinding_host(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "1")
    app = create_app(tmp_path, {}, scheduler=False)
    hostile = TestClient(app, base_url="http://attacker.invalid", client=("127.0.0.1", 50001))
    assert hostile.post("/api/local-session").status_code == 403
    local = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50001))
    assert local.post("/api/local-session").status_code == 200


def test_cross_origin_mutations_rejected(tmp_path):
    app = create_app(tmp_path, {}, scheduler=False)
    client = TestClient(app)
    assert client.post("/api/session", json={"code": app.state.store.access_code}, headers={"Origin": "https://evil.invalid"}).status_code == 403


class BlockingSessionProvider:
    """Deterministic synthetic HTTP boundary for reauthorization races."""

    def __init__(self, outcome="success", blocked_tag="old"):
        self.outcome = outcome
        self.blocked_tag = blocked_tag
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = []
        self.blocked_once = False
        self.guard = threading.Lock()
        self.active = 0
        self.max_active = 0

    def sync(self, credentials):
        tag = credentials["synthetic_session"]
        with self.guard:
            self.calls.append(tag)
            block = tag == self.blocked_tag and not self.blocked_once
            if block:
                self.blocked_once = True
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if block:
                self.entered.set()
                if not self.release.wait(5):
                    raise RuntimeError("Synthetic test synchronization timed out")
                if self.outcome == "auth_error":
                    raise ProviderError("auth_expired", "合成旧会话错误")
                if self.outcome == "schema_error":
                    raise KeyError("synthetic-missing-field")
            return SyncResult([Parcel(source_id=f"SYNTHETIC-{tag}", status="pending")],
                              credentials={**credentials, "synthetic_refreshed": tag})
        finally:
            with self.guard:
                self.active -= 1


@pytest.mark.parametrize("outcome", ["success", "auth_error", "schema_error"])
@pytest.mark.parametrize("request_followup", [False, True])
def test_reauthorization_during_sync_discards_old_results_and_runs_new_session(tmp_path, outcome, request_followup):
    fake = BlockingSessionProvider(outcome)
    app = create_app(tmp_path, {"cainiao": fake}, scheduler=False)
    store = app.state.store
    account = store.add_account("cainiao", "合成并发账号")["id"]
    store.save_credentials(account, {"synthetic_session": "old"})
    worker = threading.Thread(target=app.state.sync_one, args=(account,), daemon=True)
    try:
        worker.start()
        assert fake.entered.wait(2)
        # This save must complete while the old network request is still blocked.
        store.save_credentials(account, {"synthetic_session": "new"})
        new_version = store.account(account)["credentials_version"]
        if request_followup:
            app.state.sync_one(account)  # Coalesced follow-up; must not be dropped.
        assert fake.calls == ["old"]
        fake.release.set()
        worker.join(3)
        assert not worker.is_alive()
        assert fake.calls == ["old", "new"]
        assert fake.max_active == 1
        current = store.account(account, secret=True)
        assert current["status"] == "ready"
        assert current["credentials_version"] == new_version
        assert current["credentials"]["synthetic_session"] == "new"
        assert current["credentials"]["synthetic_refreshed"] == "new"
        assert [p["source_id"] for p in store.parcels()] == ["SYNTHETIC-new"]
        assert not any(r["message"] == "合成旧会话错误" for r in store.query("SELECT message FROM activity"))
    finally:
        fake.release.set()
        worker.join(6)
        store.db.close()


def test_busy_refresh_is_queued_even_without_new_authorization(tmp_path):
    fake = BlockingSessionProvider(blocked_tag="same")
    app = create_app(tmp_path, {"cainiao": fake}, scheduler=False)
    store = app.state.store
    account = store.add_account("cainiao", "合成排队账号")["id"]
    store.save_credentials(account, {"synthetic_session": "same"})
    worker = threading.Thread(target=app.state.sync_one, args=(account,), daemon=True)
    try:
        worker.start()
        assert fake.entered.wait(2)
        app.state.sync_one(account)
        app.state.sync_one(account)  # Multiple clicks coalesce into one rerun.
        fake.release.set()
        worker.join(3)
        assert not worker.is_alive()
        assert fake.calls == ["same", "same"]
    finally:
        fake.release.set()
        worker.join(6)
        store.db.close()


def test_family_accounts_queue_network_queries_without_losing_other_sync(tmp_path):
    fake = BlockingSessionProvider()
    app = create_app(tmp_path, {"cainiao": fake}, scheduler=False)
    store = app.state.store
    first = store.add_account("cainiao", "合成账号甲")["id"]
    second = store.add_account("cainiao", "合成账号乙")["id"]
    store.save_credentials(first, {"synthetic_session": "old"})
    store.save_credentials(second, {"synthetic_session": "other"})
    worker = threading.Thread(target=app.state.sync_one, args=(first,), daemon=True)
    other = threading.Thread(target=app.state.sync_one, args=(second,), daemon=True)
    try:
        worker.start()
        assert fake.entered.wait(2)
        other.start()
        assert not fake.release.is_set()
        assert store.account(second)["status"] == "connected"
        assert store.account(first)["status"] == "syncing"
        assert fake.calls == ["old"]
        fake.release.set()
        worker.join(6)
        other.join(6)
        assert store.account(second)["status"] == "ready"
        assert fake.calls == ["old", "other"]
    finally:
        fake.release.set()
        worker.join(6)
        other.join(6)
        store.db.close()
