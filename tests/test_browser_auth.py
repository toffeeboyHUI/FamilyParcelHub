"""Synthetic worker bindings and images only; never contact a shopping platform."""

import threading

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import ProviderError, SyncResult


class BrowserProvider:
    def __init__(self):
        self.started = {}
        self.inputs = []
        self.confirm = False
        self.other_account = False
        self.mode = "web"
        self.qr_status = None

    def start_browser(self, account_id):
        cid = f"{len(self.started) + 1:048x}"
        self.started[cid] = account_id
        return {"challenge_id": cid, "viewport": {"width": 390, "height": 844}, "mode": self.mode,
                "qr_status": "ready" if self.mode == "qr" else "unavailable"}

    def browser_frame(self, challenge_id):
        return b"\x89PNG\r\n\x1a\nSYNTHETIC"

    def browser_qr(self, challenge_id):
        return b"\x89PNG\r\n\x1a\nSYNTHETIC_OFFICIAL_QR"

    def browser_input(self, challenge_id, body):
        self.inputs.append(body)

    def poll_browser(self, challenge_id):
        return {"status": "confirmed" if self.confirm else "pending", "account_id": self.started[challenge_id], "qr_status": self.qr_status, "credentials": {
            "account_id": "SYNTHETIC_WRONG_ACCOUNT" if self.other_account else self.started[challenge_id],
            "generation": 1,
            "cookies": {"SYNTHETIC_SECRET_COOKIE": "SYNTHETIC_SECRET_VALUE"},
        }}

    def sync(self, credentials):
        return SyncResult([], credentials=credentials)


@pytest.fixture
def hub(tmp_path):
    provider = BrowserProvider()
    app = create_app(tmp_path, providers={"pdd": provider}, scheduler=False)
    app.state.store.import_phones([{"owner": "合成家人", "phone": "19900000000"}])
    account = app.state.store.add_account("pdd", "合成拼多多", "合成家人", "19900000000")
    with TestClient(app) as client:
        assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
        yield app, client, provider, account
    # A confirmed login starts a real background sync even with the scheduler
    # disabled. Join only this app's sync workers before closing their SQLite
    # connection; otherwise teardown can race a final Store.success/log write.
    for worker in threading.enumerate():
        if getattr(worker, "_target", None) is app.state.sync_one:
            worker.join(timeout=5)
            assert not worker.is_alive(), "synthetic account sync did not finish"
    app.state.store.db.close()


def start(client, account):
    response = client.post(f"/api/accounts/{account['id']}/browser", json={})
    assert response.status_code == 200
    return response.json()


def confirm_identity(client, challenge_id):
    phones = client.get("/api/dashboard").json()["phones"]
    return client.post(f"/api/auth/{challenge_id}/confirm-identity", json={
        "phone_id": phones[0]["id"], "acknowledge_unverified": True})


def test_browser_auth_is_protected_and_old_challenge_invalidates(hub):
    app, client, provider, account = hub
    first = start(client, account)
    second = start(client, account)
    assert client.get(first["image_url"]).status_code == 410
    assert client.get(second["image_url"]).headers["content-type"] == "image/png"
    client.cookies.clear()
    assert client.get(second["image_url"]).status_code == 401
    assert client.post(f"/api/accounts/{account['id']}/browser", json={}).status_code == 401


def test_official_qr_uses_same_authorization_expiry_and_no_cache(hub):
    app, client, provider, account = hub
    provider.mode = "qr"
    first = start(client, account)
    assert first["mode"] == "qr" and first["qr_status"] == "ready"
    response = client.get(first["qr_image_url"])
    assert response.status_code == 200 and response.content.endswith(b"SYNTHETIC_OFFICIAL_QR")
    assert response.headers["content-type"] == "image/png" and response.headers["cache-control"] == "no-store"
    second = start(client, account)
    assert client.get(first["qr_image_url"]).status_code == 410
    app.state.store.save_credentials(account["id"], {"generation": "SYNTHETIC_NEWER"})
    assert client.get(second["qr_image_url"]).status_code == 410
    third = start(client, account)
    client.cookies.clear()
    assert client.get(third["qr_image_url"]).status_code == 401


def test_confirmed_qr_is_closed_and_not_ready_error_is_typed(hub):
    app, client, provider, account = hub
    current = start(client, account)
    original = provider.browser_qr
    def fail(_):
        raise ProviderError("qr_not_ready", "合成二维码未就绪")
    provider.browser_qr = fail
    response = client.get(current["qr_image_url"])
    assert response.status_code == 409 and response.json()["kind"] == "qr_not_ready"
    provider.browser_qr = original
    provider.confirm = True
    assert client.post(f"/api/browser-auth/{current['challenge_id']}/poll", json={}).json()["status"] == "identity_required"
    assert confirm_identity(client, current["challenge_id"]).json()["status"] == "confirmed"
    assert client.get(current["qr_image_url"]).status_code == 410


def test_failed_official_qr_status_reaches_ui_without_confirming_account(hub):
    app, client, provider, account = hub
    provider.mode = "qr"
    current = start(client, account)
    provider.qr_status = "failed"
    result = client.post(f"/api/browser-auth/{current['challenge_id']}/poll", json={})
    assert result.status_code == 200
    assert result.json()["status"] == "pending" and result.json()["qr_status"] == "failed"
    assert not app.state.store.account(account["id"])["has_credentials"]
    provider.confirm = True
    assert client.post(f"/api/browser-auth/{current['challenge_id']}/poll", json={}).json()["status"] == "identity_required"
    assert confirm_identity(client, current["challenge_id"]).json()["status"] == "confirmed"


def test_jd_service_navigation_marker_is_not_accepted_from_pdd(hub):
    _, client, provider, account = hub
    current = start(client, account)
    provider.poll_browser = lambda _: {"status": "pending", "login_problem": "service_navigation",
                                      "navigation": {"host": "SYNTHETIC_PRIVATE_HOST"}}
    response = client.post(f"/api/browser-auth/{current['challenge_id']}/poll", json={})
    assert response.status_code == 200 and response.json()["status"] == "pending"
    assert "login_problem" not in response.json() and "SYNTHETIC" not in response.text


def test_login_confirms_once_saves_only_opaque_binding_and_never_exposes_cookie(hub):
    app, client, provider, account = hub
    current = start(client, account)
    url = f"/api/browser-auth/{current['challenge_id']}/poll"
    assert client.post(url, json={}).json()["status"] == "pending"
    provider.confirm = True
    result = client.post(url, json={})
    assert result.json()["status"] == "identity_required"
    assert not app.state.store.account(account["id"])["has_credentials"]
    result = confirm_identity(client, current["challenge_id"])
    assert result.json()["status"] == "confirmed"
    assert "generation" not in result.text and "SECRET" not in result.text
    saved = app.state.store.account(account["id"], secret=True)
    assert saved["credentials"] == {"account_id": account["id"], "generation": 1,
                                    "owner": "合成家人", "phone": "19900000000"}
    version = saved["credentials_version"]
    assert client.post(url, json={}).json()["status"] == "confirmed"
    assert app.state.store.account(account["id"])["credentials_version"] == version
    assert client.get(current["image_url"]).status_code == 410


def test_confirm_rejects_wrong_account_and_stale_login_generation(hub):
    app, client, provider, account = hub
    current = start(client, account)
    url = f"/api/browser-auth/{current['challenge_id']}/poll"
    provider.confirm = True
    provider.other_account = True
    assert client.post(url, json={}).status_code == 502
    assert not app.state.store.account(account["id"])["has_credentials"]
    provider.other_account = False
    app.state.store.save_credentials(account["id"], {"generation": "SYNTHETIC_LATER_LOGIN"})
    assert client.post(url, json={}).status_code == 410
    assert app.state.store.account(account["id"], secret=True)["credentials"]["generation"] == "SYNTHETIC_LATER_LOGIN"


@pytest.mark.parametrize("body,status", [
    ({"kind": "click", "x": 12, "y": 20}, 200),
    ({"kind": "drag", "from": {"x": 10, "y": 20}, "to": {"x": 80, "y": 20}}, 200),
    ({"kind": "type", "text": "SYNTHETIC"}, 200),
    ({"kind": "key", "key": "Enter"}, 200),
    ({"kind": "click", "x": 12}, 400),
    ({"kind": "click", "x": -1, "y": 20}, 422),
    ({"kind": "click", "x": 12, "y": 20, "text": "SYNTHETIC"}, 400),
    ({"kind": "key", "key": "Control+L"}, 422),
    ({"kind": "type", "text": "S" * 257}, 422),
    ({"kind": "evaluate", "script": "SYNTHETIC"}, 422),
    ({"kind": "navigate", "url": "https://example.invalid/"}, 422),
])
def test_only_bounded_official_page_input_is_forwarded(hub, body, status):
    app, client, provider, account = hub
    current = start(client, account)
    response = client.post(f"/api/browser-auth/{current['challenge_id']}/input", json=body)
    assert response.status_code == status
    assert len(provider.inputs) == (1 if status == 200 else 0)


def test_pdd_cookie_import_is_rejected(hub):
    app, client, provider, account = hub
    response = client.post(f"/api/accounts/{account['id']}/credentials", json={"content": "SYNTHETIC=SECRET"})
    assert response.status_code == 400
    assert not app.state.store.account(account["id"])["has_credentials"]


@pytest.mark.parametrize("kind,status", [("expired", 410), ("rate_limited", 429), ("upstream_error", 400)])
def test_browser_typed_failures_reach_ui_without_repeated_login_loop(hub, kind, status):
    app, client, provider, account = hub
    current = start(client, account)
    def fail(_):
        raise ProviderError(kind, "合成受控提示")
    provider.poll_browser = fail
    response = client.post(f"/api/browser-auth/{current['challenge_id']}/poll", json={})
    assert response.status_code == status and response.json()["kind"] == kind
