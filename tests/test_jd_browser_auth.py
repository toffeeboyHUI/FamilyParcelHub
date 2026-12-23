"""Synthetic private RPC and public API isolation; no shopping service calls."""
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import ProviderError, SyncResult
from app.providers.jd_browser import JdBrowserAuth
from app.providers.jd import JdProvider

CID = "a" * 48
EXPORT = "b" * 48
ACCOUNT = "synthetic-jd-account"
PHONE = "19000000123"
SECRET = "thor=SYNTHETIC_PRIVATE_JD_TICKET; pin=SYNTHETIC_BUYER"
IDENTITY = {"provider_account_id": "SYNTHETIC_BUYER", "alias": "", "phone_verified_full": "", "phone_masked": "", "evidence": "account_cookie"}


def bridge(tmp_path, *, result=None, authenticated=True):
    key = tmp_path / "synthetic.key"
    key.write_bytes(b"\x01" * 32)
    calls, probes = [], []
    def handler(request):
        assert request.headers["x-parcel-browser-key"] == "01" * 32
        assert "cookie" not in request.headers and "authorization" not in request.headers
        calls.append((request.url.path, json.loads(request.content) if request.content else None))
        if request.url.path.endswith("/start"):
            return httpx.Response(200, json={"challenge_id": CID, "status": "pending", "viewport": {"width": 1280, "height": 900}, "qr_status": "ready"})
        if request.url.path.endswith(("/frame", "/qr")):
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nSYNTHETIC", headers={"content-type": "image/png"})
        if request.url.path.endswith("/poll"):
            return httpx.Response(200, json=result or {"status": "confirmed", "account_id": ACCOUNT, "export_id": EXPORT,
                                                       "credentials": {"cookie": SECRET, "query_mode": "pc"}})
        return httpx.Response(200, json={"ok": True})
    def check(credentials):
        probes.append(credentials)
        return {"authenticated": authenticated}
    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"Cookie": "SYNTHETIC_SHOULD_NOT_FORWARD"})
    auth = JdBrowserAuth(browser_url="http://parcel-browser:18767", key_file=key, check_session=check, client=client)
    return auth, calls, probes, client


def test_private_bridge_confirms_only_after_official_probe_then_acknowledges(tmp_path):
    auth, calls, probes, client = bridge(tmp_path)
    try:
        current = auth.start_browser(ACCOUNT)
        assert current["mode"] == "qr" and current["viewport"]["width"] == 1280
        assert "cookie" not in current
        assert auth.browser_qr(CID).startswith(b"\x89PNG")
        result = auth.poll_browser(CID)
        assert result == {"status": "confirmed", "account_id": ACCOUNT, "credentials": {"cookie": SECRET, "query_mode": "pc"}, "account_identity": IDENTITY}
        assert len(probes) == 1 and not any(path.endswith("/ack") for path, _ in calls)
        auth.finish_browser(CID)
        assert calls[-1] == (f"/v1/jd/auth/{CID}/ack", {"export_id": EXPORT})
        with pytest.raises(ProviderError, match="过期"):
            auth.browser_frame(CID)
    finally:
        client.close()


@pytest.mark.parametrize("changes", [
    {"account_id": "synthetic-other-account"},
    {"export_id": "not-a-valid-receipt"},
    {"credentials": {"cookie": SECRET, "query_mode": "mobile"}},
    {"credentials": {"cookie": "pt_key=SYNTHETIC; pt_pin=SYNTHETIC", "query_mode": "pc"}},
    {"credentials": {"cookie": "thor=SYNTHETIC\r\nINJECTED", "query_mode": "pc"}},
    {"credentials": {"cookie": "thor=ONE; thor=TWO", "query_mode": "pc"}},
    {"credentials": {"cookie": SECRET, "query_mode": "pc", "storage_state": {"synthetic": True}}},
    {"credentials": {"cookie": "thor=" + "X" * 65537, "query_mode": "pc"}},
])
def test_private_result_rejects_wrong_binding_or_cookie_without_ack(tmp_path, changes):
    result = {"status": "confirmed", "account_id": ACCOUNT, "export_id": EXPORT,
              "credentials": {"cookie": SECRET, "query_mode": "pc"}, **changes}
    auth, calls, probes, client = bridge(tmp_path, result=result)
    try:
        auth.start_browser(ACCOUNT)
        with pytest.raises(ProviderError):
            auth.poll_browser(CID)
        assert not probes and not any(path.endswith("/ack") for path, _ in calls)
    finally:
        client.close()


def test_cookie_presence_without_official_authentication_is_rejected(tmp_path):
    auth, calls, probes, client = bridge(tmp_path, authenticated=False)
    try:
        auth.start_browser(ACCOUNT)
        with pytest.raises(ProviderError) as failure:
            auth.poll_browser(CID)
        assert failure.value.kind == "auth_expired" and len(probes) == 1
        assert not any(path.endswith("/ack") for path, _ in calls)
    finally:
        client.close()


@pytest.mark.parametrize("reason", ["blocked_navigation", "unsupported_document"])
def test_pending_service_navigation_exports_only_fixed_public_problem(tmp_path, reason):
    result = {
        "status": "pending", "qr_status": "unavailable", "phase": "verifying",
        "navigation": {"reason": reason, "host": "SYNTHETIC_PRIVATE_HOST",
                       "path": "/SYNTHETIC_PRIVATE_PATH", "query": "SYNTHETIC_PRIVATE_QUERY",
                       "credentials": SECRET},
        "message": "SYNTHETIC_PRIVATE_MESSAGE", "login_problem": "SYNTHETIC_UNTRUSTED_ENUM",
    }
    auth, calls, probes, client = bridge(tmp_path, result=result)
    try:
        auth.start_browser(ACCOUNT)
        pending = auth.poll_browser(CID)
        assert pending == {"status": "pending", "qr_status": "unavailable", "phase": "verifying",
                           "login_problem": "service_navigation"}
        assert "SYNTHETIC" not in json.dumps(pending)
        assert not probes and not any(path.endswith("/ack") for path, _ in calls)
    finally:
        client.close()


@pytest.mark.parametrize("status,navigation", [
    ("verification_required", {"reason": "blocked_navigation"}),
    ("expired", {"reason": "unsupported_document"}),
    ("pending", {"reason": "SYNTHETIC_UNKNOWN_REASON"}),
    ("pending", {"host": "SYNTHETIC_PRIVATE_HOST"}),
    ("pending", ["blocked_navigation"]),
    ("pending", None),
])
def test_service_navigation_marker_does_not_override_other_login_states(tmp_path, status, navigation):
    auth, _, probes, client = bridge(tmp_path, result={
        "status": status, "navigation": navigation, "login_problem": "service_navigation"})
    try:
        auth.start_browser(ACCOUNT)
        assert auth.poll_browser(CID) == {"status": status}
        assert not probes
    finally:
        client.close()


def test_confirmed_service_navigation_still_requires_official_authentication(tmp_path):
    result = {"status": "confirmed", "account_id": ACCOUNT, "export_id": EXPORT,
              "credentials": {"cookie": SECRET, "query_mode": "pc"},
              "navigation": {"reason": "blocked_navigation", "host": "SYNTHETIC_PRIVATE_HOST"}}
    auth, _, probes, client = bridge(tmp_path, result=result)
    try:
        auth.start_browser(ACCOUNT)
        confirmed = auth.poll_browser(CID)
        assert confirmed == {"status": "confirmed", "account_id": ACCOUNT,
                             "credentials": {"cookie": SECRET, "query_mode": "pc"}, "account_identity": IDENTITY}
        assert len(probes) == 1 and "navigation" not in confirmed and "login_problem" not in confirmed
        auth._check_session = lambda _: {"authenticated": False}
        with pytest.raises(ProviderError) as failure:
            auth.poll_browser(CID)
        assert failure.value.kind == "auth_expired"
    finally:
        client.close()


def test_private_probe_preserves_normal_server_cookie_rotation_without_public_leak():
    def handler(request):
        assert request.url.host == "passport.jd.com"
        return httpx.Response(200, text='familyParcelSession({"Identity":{"IsAuthenticated":true}})',
                              headers={"set-cookie": "thor=SYNTHETIC_ROTATED; Domain=.jd.com; Path=/; Secure; HttpOnly"})
    provider = JdProvider(transport=httpx.MockTransport(handler))
    checked = provider._check_browser_session({"cookie": SECRET, "query_mode": "pc"})
    assert checked["authenticated"] is True
    assert "thor=SYNTHETIC_ROTATED" in checked["credentials"]["cookie"]
    assert "SYNTHETIC_PRIVATE_JD_TICKET" not in checked["credentials"]["cookie"]
    public = provider.check_session({"cookie": SECRET, "query_mode": "pc"})
    assert public["authenticated"] is True and "credentials" not in public
    assert "SYNTHETIC_ROTATED" not in json.dumps(public)


def test_bridge_saves_final_probe_cookie_instead_of_pre_probe_ticket(tmp_path):
    auth, _, _, client = bridge(tmp_path)
    try:
        auth._check_session = lambda _: {"authenticated": True, "credentials": {"cookie": "thor=SYNTHETIC_ROTATED", "query_mode": "pc"}}
        auth.start_browser(ACCOUNT)
        assert auth.poll_browser(CID)["credentials"]["cookie"] == "thor=SYNTHETIC_ROTATED"
    finally:
        client.close()


def test_jd_identity_uses_final_authenticated_principal_and_alias_without_inferred_phone(tmp_path):
    auth, calls, probes, client = bridge(tmp_path)
    try:
        auth._check_session = lambda _: {"authenticated": True, "credentials": {
            "cookie": "thor=SYNTHETIC_ROTATED; pin=19000000123; pt_pin=SYNTHETIC_OTHER; unick=%E5%90%88%E6%88%90%E6%98%B5%E7%A7%B0; phone=19000000999", "query_mode": "pc"}}
        auth.start_browser(ACCOUNT)
        result = auth.poll_browser(CID)
        assert result["account_identity"] == {"provider_account_id": "19000000123", "alias": "合成昵称",
                                               "phone_verified_full": "", "phone_masked": "", "evidence": "account_cookie"}
        assert not any(path.endswith("/ack") for path, _ in calls)
    finally:
        client.close()


@pytest.mark.parametrize("cookie,principal,alias", [
    ("thor=SYNTHETIC; pt_pin=SYNTHETIC_FALLBACK; unick=Name%20Plus%2B", "SYNTHETIC_FALLBACK", "Name Plus+"),
    ("thor=SYNTHETIC; pin=%FF; pt_pin=SYNTHETIC_FALLBACK; unick=%0A", "SYNTHETIC_FALLBACK", ""),
    ("thor=SYNTHETIC; pinId=SYNTHETIC_UNPROVEN_ID; phone=19000000123", "", ""),
    ("thor=SYNTHETIC; pin=%ZZ; unick=" + "A" * 101, "", ""),
])
def test_jd_identity_is_bounded_and_only_known_account_fields_are_used(tmp_path, cookie, principal, alias):
    auth, _, _, client = bridge(tmp_path)
    try:
        auth._check_session = lambda _: {"authenticated": True, "credentials": {"cookie": cookie, "query_mode": "pc"}}
        auth.start_browser(ACCOUNT)
        identity = auth.poll_browser(CID)["account_identity"]
        assert identity == {"provider_account_id": principal, "alias": alias, "phone_verified_full": "", "phone_masked": "",
                            "evidence": "account_cookie" if principal else "authenticated_session"}
    finally:
        client.close()


def test_jd_frame_input_uses_real_desktop_viewport_and_exact_command_shape(tmp_path):
    auth, calls, _, client = bridge(tmp_path)
    try:
        auth.start_browser(ACCOUNT)
        auth.browser_input(CID, {"kind": "click", "x": 1200, "y": 899})
        assert calls[-1][1] == {"kind": "click", "x": 1200, "y": 899}
        for value in ({"kind": "click", "x": 1280, "y": 1}, {"kind": "click", "x": True, "y": 1},
                      {"kind": "type", "text": "synthetic", "extra": True}):
            with pytest.raises(ProviderError):
                auth.browser_input(CID, value)
    finally:
        client.close()


class JdBrowserStub:
    confirmed = False
    wrong_account = False
    ack_error = False
    def __init__(self):
        self.account = None
        self.acks = 0
        self.synced = []
    def start_browser(self, account_id):
        self.account = account_id
        return {"challenge_id": CID, "viewport": {"width": 1280, "height": 900}, "mode": "qr", "qr_status": "ready"}
    def browser_qr(self, _):
        return b"\x89PNG\r\n\x1a\nSYNTHETIC"
    browser_frame = browser_qr
    def poll_browser(self, _):
        return {"status": "confirmed" if self.confirmed else "pending", "account_id": "wrong" if self.wrong_account else self.account,
                "credentials": {"cookie": SECRET, "query_mode": "pc"}}
    def finish_browser(self, _):
        self.acks += 1
        if self.ack_error:
            raise ProviderError("upstream_error", "synthetic ack unavailable")
    def sync(self, credentials):
        self.synced.append(credentials)
        return SyncResult([], credentials=credentials)


@pytest.fixture
def hub(tmp_path):
    provider = JdBrowserStub()
    app = create_app(tmp_path, providers={"jd": provider}, scheduler=False)
    app.state.store.import_phones([{"phone": PHONE, "owner": "合成家人"}])
    account = app.state.store.add_account("jd", "合成京东", "合成家人", PHONE)
    app.state.store.save_credentials(account["id"], {"cookie": "thor=SYNTHETIC_OLD_SESSION", "query_mode": "pc"})
    with TestClient(app) as client:
        client.post("/api/session", json={"code": app.state.store.access_code})
        yield app, client, provider, account
    for worker in threading.enumerate():
        if getattr(worker, "_target", None) is app.state.sync_one:
            worker.join(timeout=5)
            assert not worker.is_alive()
    app.state.store.db.close()


def confirm_identity(app, client):
    phone_id = app.state.store.query("SELECT id FROM phones")[0]["id"]
    return client.post(f"/api/auth/{CID}/confirm-identity", json={"phone_id": phone_id, "acknowledge_unverified": True})


def test_public_jd_login_never_exposes_private_cookie_and_preserves_old_until_confirmed(hub):
    app, client, provider, account = hub
    current = client.post(f"/api/accounts/{account['id']}/browser", json={})
    assert current.status_code == 200 and "京东" in current.json()["message"]
    assert "cookie" not in current.text and "SYNTHETIC_OLD_SESSION" not in current.text
    poll = f"/api/browser-auth/{CID}/poll"
    assert client.post(poll, json={}).json()["status"] == "pending"
    assert app.state.store.account(account["id"], secret=True)["credentials"]["cookie"].endswith("SYNTHETIC_OLD_SESSION")
    provider.confirmed = True
    staged = client.post(poll, json={})
    assert staged.status_code == 200 and staged.json()["status"] == "identity_required"
    assert provider.acks == 0 and not provider.synced
    assert app.state.store.account(account["id"], secret=True)["credentials"]["cookie"].endswith("SYNTHETIC_OLD_SESSION")
    result = confirm_identity(app, client)
    assert result.status_code == 200 and result.json()["status"] == "confirmed"
    assert "SYNTHETIC_PRIVATE" not in result.text and "cookie" not in result.text
    assert provider.acks == 1
    saved = app.state.store.account(account["id"], secret=True)["credentials"]
    assert saved == {"cookie": SECRET, "query_mode": "pc", "owner": "合成家人", "phone": PHONE}
    assert "SYNTHETIC_PRIVATE" not in client.get("/api/dashboard").text
    assert client.get(current.json()["qr_image_url"]).status_code == 410
    assert client.post(poll, json={}).json()["status"] == "confirmed" and provider.acks == 1


def test_wrong_jd_account_and_newer_authorization_cannot_overwrite_old_session(hub):
    app, client, provider, account = hub
    client.post(f"/api/accounts/{account['id']}/browser", json={})
    provider.confirmed = provider.wrong_account = True
    assert client.post(f"/api/browser-auth/{CID}/poll", json={}).status_code == 502
    assert provider.acks == 0
    assert app.state.store.account(account["id"], secret=True)["credentials"]["cookie"].endswith("SYNTHETIC_OLD_SESSION")
    app.state.store.save_credentials(account["id"], {"cookie": "thor=SYNTHETIC_NEWER"})
    provider.wrong_account = False
    assert client.post(f"/api/browser-auth/{CID}/poll", json={}).status_code == 410
    assert provider.acks == 0


def test_ack_failure_after_save_does_not_force_another_login(hub):
    app, client, provider, account = hub
    client.post(f"/api/accounts/{account['id']}/browser", json={})
    provider.confirmed = provider.ack_error = True
    assert client.post(f"/api/browser-auth/{CID}/poll", json={}).json()["status"] == "identity_required"
    assert provider.acks == 0
    result = confirm_identity(app, client)
    assert result.status_code == 200 and result.json()["status"] == "confirmed"
    assert app.state.store.account(account["id"], secret=True)["credentials"]["cookie"] == SECRET
    assert "SYNTHETIC_PRIVATE" not in client.get("/api/activity").text


def test_public_pending_jd_exports_only_navigation_problem_enum(hub):
    app, client, provider, account = hub
    client.post(f"/api/accounts/{account['id']}/browser", json={})
    provider.poll_browser = lambda _: {
        "status": "pending", "phase": "verifying", "qr_status": "unavailable",
        "login_problem": "service_navigation",
        "navigation": {"reason": "blocked_navigation", "host": "SYNTHETIC_PRIVATE_HOST",
                       "path": "/SYNTHETIC_PRIVATE_PATH", "query": "SYNTHETIC_PRIVATE_QUERY"},
        "credentials": {"cookie": SECRET}, "message": "SYNTHETIC_PRIVATE_MESSAGE",
    }
    result = client.post(f"/api/browser-auth/{CID}/poll", json={})
    assert result.status_code == 200
    assert result.json() == {"status": "pending", "phase": "verifying", "qr_status": "unavailable",
                             "login_problem": "service_navigation",
                             "message": "请在官方画面完成登录，验证码和手机号只填在画面中"}
    assert "SYNTHETIC" not in result.text and "navigation" not in result.json()
    assert provider.acks == 0
    assert app.state.store.account(account["id"], secret=True)["credentials"]["cookie"].endswith("SYNTHETIC_OLD_SESSION")


@pytest.mark.parametrize("status,problem", [
    ("verification_required", "service_navigation"), ("expired", "service_navigation"),
    ("pending", "SYNTHETIC_UNRECOGNISED"), ("pending", {"unsafe": "service_navigation"}),
])
def test_public_jd_navigation_problem_is_exact_and_pending_only(hub, status, problem):
    _, client, provider, account = hub
    client.post(f"/api/accounts/{account['id']}/browser", json={})
    provider.poll_browser = lambda _: {"status": status, "login_problem": problem}
    result = client.post(f"/api/browser-auth/{CID}/poll", json={})
    assert result.status_code == 200 and result.json()["status"] == status
    assert "login_problem" not in result.json()


def test_public_jd_confirmation_wins_over_stale_navigation_problem(hub):
    app, client, provider, account = hub
    client.post(f"/api/accounts/{account['id']}/browser", json={})
    original = provider.poll_browser
    provider.confirmed = True
    provider.poll_browser = lambda challenge: {**original(challenge), "login_problem": "service_navigation",
                                               "navigation": {"host": "SYNTHETIC_PRIVATE_HOST"}}
    result = client.post(f"/api/browser-auth/{CID}/poll", json={})
    assert result.status_code == 200 and result.json()["status"] == "identity_required"
    assert "login_problem" not in result.json() and "SYNTHETIC" not in result.text
    assert provider.acks == 0
    result = confirm_identity(app, client)
    assert result.json()["status"] == "confirmed"
    assert provider.acks == 1 and app.state.store.account(account["id"])["has_credentials"]


@pytest.mark.parametrize("first_probe_false", [False, True])
def test_aq_manual_actions_to_official_rotation_encrypted_save_and_ack_same_candidate(tmp_path, first_probe_false):
    """Actual main + JD bridge + HTTPX CookieJar, entirely synthetic transports.

    In particular, an AQ view, successful typing and a worker-side candidate do
    not overwrite the old account. Only strict fresh official proof can save.
    """
    key = tmp_path / "synthetic-rpc.key"
    key.write_bytes(b"\x01" * 32)
    state = {"account_id": None, "verified": False, "official_alive": not first_probe_false,
             "inputs": [], "acks": 0, "probes": 0, "syncs": 0}
    private_calls = []
    app = None

    def private_rpc(request):
        assert request.url.host == "parcel-browser"
        assert request.headers["x-parcel-browser-key"] == "01" * 32
        assert "cookie" not in request.headers and "authorization" not in request.headers
        body = json.loads(request.content) if request.content else None
        private_calls.append(request.url.path)
        if request.url.path.endswith("/start"):
            state["account_id"] = body["account_id"]
            return httpx.Response(200, json={"challenge_id": CID, "status": "pending",
                "viewport": {"width": 1280, "height": 900}, "qr_status": "ready"})
        if request.url.path.endswith("/frame"):
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nSYNTHETIC_AQ_FRAME",
                                  headers={"content-type": "image/png"})
        if request.url.path.endswith("/input"):
            state["inputs"].append(body)
            # The synthetic official page accepts only a person-initiated
            # click/type/click sequence; the service never sends an SMS.
            if body == {"kind": "click", "x": 700.0, "y": 600.0}:
                assert state["inputs"] == [
                    {"kind": "click", "x": 400.0, "y": 350.0},
                    {"kind": "type", "text": "SYNTHETIC_HUMAN_INPUT"},
                    {"kind": "click", "x": 700.0, "y": 600.0},
                ]
                state["verified"] = True
            return httpx.Response(200, json={"ok": True, "status": "pending"})
        if request.url.path.endswith("/poll"):
            if not state["verified"]:
                return httpx.Response(200, json={"status": "verification_required",
                    "phase": "verification_required", "qr_status": "unavailable",
                    "navigation": {"host": "aq.jd.com", "path": "/certified/index",
                                   "reason": "current_document", "query": "SYNTHETIC_PRIVATE_QUERY"}})
            return httpx.Response(200, json={"status": "confirmed", "account_id": state["account_id"],
                "export_id": EXPORT, "credentials": {"cookie": SECRET, "query_mode": "pc"}})
        assert request.url.path.endswith("/ack") and body == {"export_id": EXPORT}
        # The real public route must commit the rotated session before ACK.
        saved = app.state.store.account(state["account_id"], secret=True)
        assert "thor=SYNTHETIC_ROTATED_AFTER_AQ" in saved["credentials"]["cookie"]
        assert saved["credentials_version"] == 2
        state["acks"] += 1
        return httpx.Response(200, json={"ok": True})

    def official_session(request):
        assert request.url.host == "passport.jd.com" and request.url.path == "/loginservice.aspx"
        assert request.url.params["method"] == "Login"
        assert request.headers["referer"] == "https://www.jd.com/"
        assert "thor=SYNTHETIC_PRIVATE_JD_TICKET" in request.headers["cookie"]
        assert "x-parcel-browser-key" not in request.headers
        state["probes"] += 1
        return httpx.Response(200,
            text="familyParcelSession(" + json.dumps({"Identity": {"IsAuthenticated": state["official_alive"]}}) + ");",
            headers={"set-cookie": "thor=SYNTHETIC_ROTATED_AFTER_AQ; Domain=.jd.com; Path=/; Secure; HttpOnly"})

    session_provider = JdProvider(transport=httpx.MockTransport(official_session), request_interval=0)
    rpc_client = httpx.Client(transport=httpx.MockTransport(private_rpc))
    auth = JdBrowserAuth(browser_url="http://parcel-browser:18767", key_file=key,
                         check_session=session_provider._check_browser_session, client=rpc_client)

    class IsolatedSyntheticProvider:
        def __getattr__(self, name):
            return getattr(auth, name)
        def sync(self, credentials):
            assert "thor=SYNTHETIC_ROTATED_AFTER_AQ" in credentials["cookie"]
            state["syncs"] += 1
            return SyncResult([], credentials=credentials)

    app = create_app(tmp_path / "synthetic-hub", providers={"jd": IsolatedSyntheticProvider()}, scheduler=False)
    app.state.store.import_phones([{"phone": PHONE, "owner": "合成家人"}])
    account = app.state.store.add_account("jd", "合成京东验证", "合成家人", PHONE)
    app.state.store.save_credentials(account["id"], {"cookie": "thor=SYNTHETIC_OLD_SESSION", "query_mode": "pc"})
    old = app.state.store.account(account["id"], secret=True)
    try:
        with TestClient(app) as client:
            client.post("/api/session", json={"code": app.state.store.access_code})
            current = client.post(f"/api/accounts/{account['id']}/browser", json={}).json()
            poll_url, input_url = f"/api/browser-auth/{CID}/poll", f"/api/browser-auth/{CID}/input"
            assert current["challenge_id"] == CID and current["mode"] == "qr"
            assert client.get(current["image_url"]).status_code == 200
            pending = client.post(poll_url, json={})
            assert pending.json()["status"] == "verification_required"
            assert "aq.jd.com" not in pending.text and "SYNTHETIC" not in pending.text
            for command in ({"kind": "click", "x": 400, "y": 350}, {"kind": "type", "text": "SYNTHETIC_HUMAN_INPUT"}):
                assert client.post(input_url, json=command).json() == {"ok": True}
            assert client.post(poll_url, json={}).json()["status"] == "verification_required"
            retained = app.state.store.account(account["id"], secret=True)
            assert retained["credentials"] == old["credentials"] and retained["credentials_version"] == 1
            assert state["probes"] == state["acks"] == state["syncs"] == 0
            assert client.post(input_url, json={"kind": "click", "x": 700, "y": 600}).json() == {"ok": True}
            if first_probe_false:
                failed = client.post(poll_url, json={})
                assert failed.status_code == 400 and failed.json()["kind"] == "auth_expired"
                retained = app.state.store.account(account["id"], secret=True)
                assert retained["credentials"] == old["credentials"] and retained["credentials_version"] == 1
                assert state["acks"] == state["syncs"] == 0
                state["official_alive"] = True  # A later strict probe may finish this same candidate.
            staged = client.post(poll_url, json={})
            assert staged.status_code == 200 and staged.json()["status"] == "identity_required"
            assert state["acks"] == state["syncs"] == 0
            assert app.state.store.account(account["id"], secret=True)["credentials"] == old["credentials"]
            completed = confirm_identity(app, client)
            assert completed.status_code == 200 and completed.json()["status"] == "confirmed"
            saved = app.state.store.account(account["id"], secret=True)
            assert "thor=SYNTHETIC_ROTATED_AFTER_AQ" in saved["credentials"]["cookie"]
            assert "SYNTHETIC_PRIVATE_JD_TICKET" not in saved["credentials"]["cookie"]
            assert any(cookie["name"] == "thor" and cookie["secure"]
                       and cookie["value"] == "SYNTHETIC_ROTATED_AFTER_AQ"
                       for cookie in saved["credentials"]["cookie_jar"])
            assert saved["credentials_version"] == 2 and state["acks"] == 1
            assert client.post(poll_url, json={}).json()["status"] == "confirmed"
            assert state["acks"] == 1 and state["probes"] == (2 if first_probe_false else 1)
            public = completed.text + client.get("/api/dashboard").text + client.get("/api/activity").text
            for secret in ("SYNTHETIC_HUMAN_INPUT", "SYNTHETIC_PRIVATE_QUERY", "SYNTHETIC_ROTATED_AFTER_AQ", "SYNTHETIC_OLD_SESSION", SECRET):
                assert secret not in public
            assert client.get(current["image_url"]).status_code == 410
            assert sum(path.endswith("/start") for path in private_calls) == 1
            assert sum(path.endswith("/input") for path in private_calls) == 3
            assert not any("sms" in path for path in private_calls)
    finally:
        for worker in threading.enumerate():
            if getattr(worker, "_target", None) is app.state.sync_one:
                worker.join(timeout=5)
                assert not worker.is_alive()
        auth.close()
        rpc_client.close()
        app.state.store.db.close()
