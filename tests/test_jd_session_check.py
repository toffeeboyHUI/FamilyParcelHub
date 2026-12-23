"""One explicitly requested, NAS-local JD session read; no real platform calls."""

from concurrent.futures import ThreadPoolExecutor
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.mobile_access import readonly_key
from app.providers.base import Parcel, ProviderError, SyncResult


class SessionProvider:
    def __init__(self):
        self.calls = 0
        self.result = {"authenticated": True, "status": "authenticated"}
        self.sync_result = SyncResult([])

    def check_session(self, credentials):
        self.calls += 1
        assert credentials == {"cookie": "thor=SYNTHETIC_SECRET", "query_mode": "pc"}
        if isinstance(self.result, Exception):
            raise self.result
        return self.result() if callable(self.result) else self.result

    def sync(self, credentials):
        return self.sync_result() if callable(self.sync_result) else self.sync_result


@pytest.fixture
def hub(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN",
                "HUB_TRUSTED_LAN_CIDRS", "HUB_TRUSTED_LAN_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    provider = SessionProvider()
    app = create_app(tmp_path, {"jd": provider}, scheduler=False)
    store = app.state.store
    account = store.add_account("jd", "SYNTHETIC_ACCOUNT")["id"]
    store.save_credentials(account, {"cookie": "thor=SYNTHETIC_SECRET", "query_mode": "pc"})
    store.success(account, SyncResult([Parcel("SYNTHETIC_SOURCE", "SYNTHETIC_TRACK", "京东", "pending",
                                            pickup_code="SYNTHETIC_PICKUP")]))
    store.failure(account, "upstream", "SYNTHETIC_BUSINESS_ERROR")
    with TestClient(app) as client:
        assert client.post("/api/session", json={"code": store.access_code}).status_code == 200
        yield app, store, client, provider, account
    store.db.close()


def url(account):
    return f"/api/accounts/{account}/session-check"


@pytest.mark.parametrize("authenticated", [True, False])
def test_official_boolean_is_only_evidence_and_diagnostic_never_changes_saved_state(hub, authenticated):
    app, store, client, provider, account = hub
    provider.result = {"authenticated": authenticated, "status": "SYNTHETIC_IGNORED_STATUS",
                       "message": "SYNTHETIC_SECRET", "credentials": {"cookie": "SYNTHETIC_SECRET"},
                       "Identity": {"nickName": "SYNTHETIC_PRIVATE"}}
    before = store.account(account, secret=True), store.parcels(), store.query("SELECT * FROM activity")
    response = client.post(url(account), json={})
    assert response.status_code == 200
    data = response.json()
    assert data["authenticated"] is authenticated
    assert data["status"] == ("authenticated" if authenticated else "expired")
    assert set(data) == {"authenticated", "status", "message"}
    assert "SYNTHETIC" not in response.text
    assert (store.account(account, secret=True), store.parcels(), store.query("SELECT * FROM activity")) == before
    assert provider.calls == 1


@pytest.mark.parametrize("result", [None, {}, [], {"authenticated": 1}, {"authenticated": "true"},
                                    {"authenticated": None}, {"Identity": {"IsAuthenticated": True}}])
def test_unknown_shape_never_confirms_or_invalidates_the_account(hub, result):
    app, store, client, provider, account = hub
    provider.result = result
    before = store.account(account, secret=True)
    response = client.post(url(account), json={})
    assert response.status_code == 502
    assert response.json()["authenticated"] is None and response.json()["status"] == "unknown"
    assert store.account(account, secret=True) == before


@pytest.mark.parametrize("error", [
    ProviderError("schema", "SYNTHETIC_PRIVATE_RESPONSE"),
    ProviderError("network", "SYNTHETIC_PRIVATE_RESPONSE"),
    ProviderError("auth", "SYNTHETIC_PRIVATE_RESPONSE"),
    ProviderError("verification", "SYNTHETIC_PRIVATE_RESPONSE"),
    ProviderError("rate_limit", "SYNTHETIC_PRIVATE_RESPONSE"),
    httpx.ConnectError("SYNTHETIC_PRIVATE_REQUEST"),
    OSError("SYNTHETIC_PRIVATE_PATH"),
    RuntimeError("SYNTHETIC_PRIVATE_COOKIE"),
])
def test_error_is_fixed_unknown_without_raw_details_or_state_changes(hub, error):
    app, store, client, provider, account = hub
    provider.result = error
    before = store.account(account, secret=True)
    response = client.post(url(account), json={})
    assert response.status_code == 502 and response.json()["status"] == "unknown"
    assert response.json()["authenticated"] is None and "SYNTHETIC" not in response.text
    assert store.account(account, secret=True) == before


def test_success_or_failure_both_charge_one_minute_per_account(hub):
    app, store, client, provider, account = hub
    provider.result = ProviderError("network", "SYNTHETIC_PRIVATE")
    assert client.post(url(account), json={}).status_code == 502
    assert client.post(url(account), json={}).status_code == 429
    assert provider.calls == 1


def test_other_platform_missing_disabled_or_unconnected_account_makes_no_request(hub):
    app, store, client, provider, account = hub
    other = store.add_account("fengchao", "SYNTHETIC_OTHER")["id"]
    assert client.post(url(other), json={}).status_code == 400
    assert client.post(url("SYNTHETIC_MISSING"), json={}).status_code == 404
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (account,))
    assert client.post(url(account), json={}).status_code == 409
    store.write("UPDATE accounts SET enabled=1,credentials='' WHERE id=?", (account,))
    assert client.post(url(account), json={}).status_code == 409
    assert provider.calls == 0


def test_guest_readonly_capability_and_cross_origin_cannot_trigger_diagnostic(hub):
    app, store, client, provider, account = hub
    with TestClient(app, base_url="https://synthetic-outside.example") as guest:
        assert guest.post(url(account), json={}).status_code == 401
        token = readonly_key(store.root, create=True)
        assert guest.post(url(account), headers={"Authorization": "Bearer " + token}, json={}).status_code == 401
    assert client.post(url(account), headers={"Origin": "https://synthetic-cross-origin.example"}, json={}).status_code == 403
    assert provider.calls == 0


def test_trusted_lan_can_check_without_creating_portable_session(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    provider = SessionProvider()
    app = create_app(tmp_path, {"jd": provider}, scheduler=False)
    store = app.state.store
    account = store.add_account("jd", "SYNTHETIC_LAN_ACCOUNT")["id"]
    store.save_credentials(account, {"cookie": "thor=SYNTHETIC_SECRET", "query_mode": "pc"})
    try:
        with TestClient(app, base_url="http://192.168.88.74:18766", client=("192.168.88.123", 12345)) as client:
            response = client.post(url(account), json={})
            assert response.status_code == 200 and "set-cookie" not in response.headers
            assert client.post(url(account), headers={"X-Forwarded-For": "192.168.88.123"}, json={}).status_code == 401
        assert provider.calls == 1
    finally:
        store.db.close()


def test_concurrent_checks_do_not_duplicate_or_overlap_other_accounts(hub):
    app, store, client, provider, account = hub
    other = store.add_account("jd", "SYNTHETIC_OTHER")["id"]
    store.save_credentials(other, {"cookie": "thor=SYNTHETIC_SECRET", "query_mode": "pc"})
    entered, release = threading.Event(), threading.Event()
    def block():
        entered.set()
        assert release.wait(5)
        return {"authenticated": True}
    provider.result = block
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.post, url(account), json={})
        try:
            assert entered.wait(5)
            assert client.post(url(account), json={}).status_code == 429
            assert client.post(url(other), json={}).status_code == 409
            assert provider.calls == 1
        finally:
            release.set()
        assert first.result(5).status_code == 200


def test_existing_query_gate_blocks_check_without_sending_or_charging(hub):
    app, store, client, provider, account = hub
    other = store.add_account("jd", "SYNTHETIC_OTHER")["id"]
    store.save_credentials(other, {"cookie": "thor=SYNTHETIC_SECRET", "query_mode": "pc"})
    entered, release = threading.Event(), threading.Event()
    def block():
        entered.set()
        assert release.wait(5)
        return SyncResult([])
    provider.sync_result = block
    with ThreadPoolExecutor(max_workers=1) as pool:
        active = pool.submit(app.state.sync_one, account)
        try:
            assert entered.wait(5)
            assert client.post(url(account), json={}).status_code == 409
            assert client.post(url(other), json={}).status_code == 409
            assert provider.calls == 0
        finally:
            release.set()
        assert active.result(5) == "succeeded"
    assert client.post(url(other), json={}).status_code == 200


def test_reauthorization_during_check_discards_old_result_without_overwrite(hub):
    app, store, client, provider, account = hub
    def reauthorize():
        store.save_credentials(account, {"cookie": "thor=SYNTHETIC_NEW_SECRET", "query_mode": "pc"})
        return {"authenticated": True}
    provider.result = reauthorize
    response = client.post(url(account), json={})
    assert response.status_code == 409
    assert store.account(account, secret=True)["credentials"]["cookie"] == "thor=SYNTHETIC_NEW_SECRET"
    assert "SYNTHETIC" not in response.text
