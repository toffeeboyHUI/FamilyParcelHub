"""Light maintenance status never reads parcels or starts platform work."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import pytest
from fastapi.testclient import TestClient

from app.main import VERSION, create_app
from app.mobile_access import READ_PATHS, readonly_key
from app.providers.base import SyncResult

ORIGIN = "http://192.168.88.74:18766"


class BlockingProvider:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def sync(self, credentials):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(4), "Synthetic query was not released"
        return SyncResult([])


@pytest.fixture
def hub(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN", "HUB_SYNC_INTERVAL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "0")
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    provider = BlockingProvider()
    app = create_app(tmp_path / "synthetic-db", {"fengchao": provider}, scheduler=False)
    yield app, provider
    provider.release.set()
    app.state.store.db.close()


def home(app):
    return TestClient(app, base_url=ORIGIN, client=("192.168.88.20", 50100))


def forbid_store_reads(monkeypatch, store):
    def forbidden(*args, **kwargs):
        raise AssertionError("Light status must not read Store")
    for name in ("parcels", "orders", "account", "accounts", "query", "decode", "credentials"):
        if hasattr(store, name):
            monkeypatch.setattr(store, name, forbidden)


def test_idle_status_is_small_safe_and_works_without_any_store_read(hub, monkeypatch):
    app, provider = hub
    forbid_store_reads(monkeypatch, app.state.store)
    response = home(app).get("/api/query-status")
    assert response.status_code == 200
    result = response.json()
    assert set(result) == {"version", "running", "querying", "refresh"}
    assert result["version"] == VERSION
    assert result["running"] is False and result["querying"] is False
    assert result["refresh"]["state"] == "idle" and provider.calls == 0
    assert len(response.content) < 2048 and "accounts" not in json.dumps(result)
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("batch", [False, True])
def test_reports_individual_query_even_when_batch_gate_is_idle(hub, monkeypatch, batch):
    app, provider = hub
    account = app.state.store.add_account("fengchao", "合成维护查询")
    app.state.store.save_credentials(account["id"], {"private": "SYNTHETIC_NEVER_RETURN"})
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = (pool.submit(app.state.sync_all, manual=True) if batch
                else pool.submit(app.state.sync_one, account["id"]))
        try:
            assert provider.entered.wait(2)
            with monkeypatch.context() as patch:
                forbid_store_reads(patch, app.state.store)
                response = home(app).get("/api/query-status")
            assert response.status_code == 200
            result = response.json()
            assert result["running"] is batch and result["querying"] is True
            assert provider.calls == 1 and "SYNTHETIC_NEVER_RETURN" not in response.text
        finally:
            provider.release.set()
            task.result(timeout=3)
    result = home(app).get("/api/query-status").json()
    assert not result["running"] and not result["querying"] and provider.calls == 1


def test_route_is_protected_and_does_not_expand_mobile_readonly_scope(hub):
    app, provider = hub
    outsider = TestClient(app, base_url="https://synthetic-public.example", client=("203.0.113.25", 50101))
    key = readonly_key(app.state.store.root, create=True)
    assert "/api/query-status" not in READ_PATHS
    assert outsider.get("/api/query-status").status_code == 401
    assert outsider.get("/api/query-status", headers={"Authorization": "Bearer " + key}).status_code == 401
    assert outsider.get("/api/query-status", headers={"X-Forwarded-For": "192.168.88.20"}).status_code == 401
    assert outsider.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
    assert outsider.get("/api/query-status").status_code == 200
    assert provider.calls == 0


def test_refresh_snapshot_is_observed_without_starting_or_advancing_it(hub, monkeypatch):
    app, provider = hub
    accepted = app.state.refresh_jobs.request(queued=True)
    identity = accepted["refresh"]["id"]
    before = app.state.refresh_jobs.snapshot()
    forbid_store_reads(monkeypatch, app.state.store)
    result = home(app).get("/api/query-status").json()
    assert result["refresh"] == before and result["refresh"]["id"] == identity
    assert result["refresh"]["state"] == "queued"
    assert app.state.refresh_jobs.snapshot() == before and provider.calls == 0
