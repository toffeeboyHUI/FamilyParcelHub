"""Synthetic persisted login evidence; never performs a platform request."""
from copy import deepcopy
import json
import threading

import pytest
from fastapi.testclient import TestClient

from app.account_health import account_login_state, account_query_health
from app.main import create_app
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, ProviderError, SyncResult
from app.storage import Store


TIME = "2026-10-24T08:00:00+00:00"
PDD = "本轮观察 300 单，取得详情 2 单、运输轨迹 1 件；旧记录和已有详情已保留。；拼多多订单分页尚未完整结束。"
JD = "京东已返回订单列表，其中 2 个独立业务详情暂不支持；其他可读订单已更新，旧记录已保留，无需因此重新登录。"
SECRET = "SYNTHETIC_PRIVATE_COOKIE_NEVER_PUBLIC"


def evidence(**changes):
    return {"provider": "pdd", "status": "partial", "has_credentials": True, "enabled": True,
        "credentials_version": 3, "auth_state": "authenticated", "auth_version": 3,
        "last_attempt": TIME, "last_success": TIME, "message": PDD, **changes}


@pytest.mark.parametrize("changes,expected", [
    ({}, {"kind": "authenticated", "label": "已登录", "tone": "success"}),
    ({"has_credentials": False}, {"kind": "unconnected", "label": "未登录", "tone": "muted"}),
    ({"status": "auth_expired"}, {"kind": "expired", "label": "登录失效", "tone": "danger"}),
    ({"status": "verification_required"}, {"kind": "verification", "label": "需要验证", "tone": "warning"}),
    ({"auth_state": "unknown"}, {"kind": "unconfirmed", "label": "异常", "tone": "warning"}),
])
def test_public_login_contract_is_three_fixed_strings(changes, expected):
    account = evidence(**changes)
    account.update(credentials={"cookie": SECRET}, login_state={"kind": "authenticated", "token": SECRET})
    before = deepcopy(account)
    result = account_login_state(account)
    assert result == expected and set(result) == {"kind", "label", "tone"}
    assert account == before and SECRET not in json.dumps(result)


@pytest.mark.parametrize("status", ["network", "network_error", "upstream", "upstream_error", "schema",
    "partial", "incomplete", "pagination", "rate_limit", "syncing", "connected", "ready"])
@pytest.mark.parametrize("enabled", [True, False])
def test_query_quality_and_pause_never_replace_confirmed_login(status, enabled):
    assert account_login_state(evidence(status=status, enabled=enabled))["kind"] == "authenticated"


@pytest.mark.parametrize("changes", [
    {"auth_version": 2}, {"auth_version": "3"}, {"auth_version": True}, {"credentials_version": True},
    {"credentials_version": -1, "auth_version": -1}, {"auth_state": {"raw": SECRET}},
    {"auth_state": "unknown"}, {"auth_state": "ready"}, {"auth_version": None},
])
def test_old_generation_or_malformed_metadata_is_not_authentication(changes):
    assert account_login_state(evidence(**changes)) == {"kind": "unconfirmed", "label": "异常", "tone": "warning"}


@pytest.mark.parametrize("value", [None, "true", "false", 2, {"raw": SECRET}])
def test_missing_or_malformed_credential_flag_is_not_a_claim_of_logout(value):
    assert account_login_state(evidence(has_credentials=value))["kind"] == "unconfirmed"


@pytest.mark.parametrize("state,kind", [("expired", "expired"), ("verification", "verification")])
def test_later_network_failure_does_not_erase_last_explicit_auth_problem(state, kind):
    assert account_login_state(evidence(status="network_error", auth_state=state))["kind"] == kind


def new_account(store, provider="pdd"):
    account = store.add_account(provider, "合成家人")
    store.save_credentials(account["id"], {"cookie": SECRET})
    return account["id"]


def test_success_partial_then_network_preserves_login_and_physical_data(tmp_path):
    store = Store(tmp_path)
    identity = new_account(store)
    version = store.account(identity)["credentials_version"]
    assert account_login_state(store.account(identity))["kind"] == "unconfirmed"
    parcel = Parcel(source_id="SYNTHETIC_P", tracking_number="SYNTHETIC_WAYBILL", status="pending",
        pickup_code="SYNTHETIC_CODE", events=[{"time": TIME, "text": "合成待取节点"}])
    assert store.success(identity, SyncResult([parcel], complete=False, warnings=[PDD]), expected_version=version)
    before = store.query("SELECT payload FROM source_parcels WHERE account_id=?", (identity,))
    assert account_login_state(store.account(identity))["kind"] == "authenticated"
    assert store.begin_sync(identity, version)
    assert account_login_state(store.account(identity))["kind"] == "authenticated"
    assert store.failure(identity, "network_error", "合成网络失败", expected_version=version)
    account = store.account(identity)
    assert account_login_state(account)["label"] == "已登录"
    assert account_query_health(account)["kind"] == "network"
    assert store.query("SELECT payload FROM source_parcels WHERE account_id=?", (identity,)) == before
    store.db.close()
    restored = Store(tmp_path)
    assert account_login_state(restored.account(identity))["kind"] == "authenticated"
    restored.db.close()


def test_import_resets_old_evidence_and_stale_cas_cannot_restore_or_expire_new_login(tmp_path):
    store = Store(tmp_path)
    identity = new_account(store, "jd")
    old = store.account(identity)["credentials_version"]
    store.success(identity, SyncResult([]), expected_version=old)
    last_success = store.account(identity)["last_success"]
    assert store.save_credentials(identity, {"cookie": "SYNTHETIC_NEW_IMPORT"}, expected_version=old)
    current = store.account(identity)
    assert current["last_success"] == last_success and current["credentials_version"] == old + 1
    assert account_login_state(current)["kind"] == "unconfirmed"
    assert not store.success(identity, SyncResult([]), expected_version=old)
    assert not store.failure(identity, "auth_expired", "旧授权失效", expected_version=old)
    assert not store.save_credentials(identity, {"cookie": "SYNTHETIC_STALE"}, expected_version=old, confirmed=True)
    assert store.account(identity) == current
    assert store.save_credentials(identity, {"cookie": "SYNTHETIC_CONFIRMED"}, expected_version=old + 1, confirmed=True)
    assert account_login_state(store.account(identity))["kind"] == "authenticated"
    store.db.close()


@pytest.mark.parametrize("kind,expected", [("auth", "expired"), ("auth_expired", "expired"),
    ("verification", "verification"), ("verification_required", "verification")])
def test_auth_failure_is_persisted_for_its_generation_until_success(tmp_path, kind, expected):
    store = Store(tmp_path)
    identity = new_account(store)
    version = store.account(identity)["credentials_version"]
    store.success(identity, SyncResult([]), expected_version=version)
    store.failure(identity, kind, "合成明确认证结果", expected_version=version)
    store.failure(identity, "upstream_error", "合成后续业务错误", expected_version=version)
    assert account_login_state(store.account(identity))["kind"] == expected
    store.success(identity, SyncResult([], complete=False), expected_version=version)
    assert account_login_state(store.account(identity))["kind"] == "authenticated"
    store.db.close()


def test_passive_rotation_on_failure_does_not_create_login_proof(tmp_path):
    store = Store(tmp_path)
    identity = new_account(store, "fengchao")
    version = store.account(identity)["credentials_version"]
    store.failure(identity, "network_error", "合成后段失败", expected_version=version,
        credentials_update={"authorization": "SYNTHETIC_ROTATED"})
    assert account_login_state(store.account(identity))["kind"] == "unconfirmed"
    store.success(identity, SyncResult([], credentials={"authorization": "SYNTHETIC_SUCCESS_ROTATED"}), expected_version=version)
    assert account_login_state(store.account(identity))["kind"] == "authenticated"
    assert store.account(identity)["credentials_version"] == version
    store.db.close()


@pytest.mark.parametrize("provider,status,message,attempted,succeeded,expected", [
    ("cainiao", "ready", "合成成功", TIME, TIME, "authenticated"),
    ("fengchao", "ready", "合成成功", TIME, TIME, "authenticated"),
    ("pdd", "partial", PDD, TIME, TIME, "authenticated"),
    ("jd", "partial", JD, TIME, TIME, "authenticated"),
    ("jd", "partial", "普通部分失败不能证明登录", TIME, TIME, "unconfirmed"),
    ("pdd", "partial", PDD, "2026-10-24T08:01:00+00:00", TIME, "unconfirmed"),
    ("pdd", "partial", PDD, "yesterday", "yesterday", "unconfirmed"),
    ("jd", "connected", "手工导入后有旧成功时间", TIME, TIME, "unconfirmed"),
    ("jd", "network_error", "有旧成功时间不能迁移", TIME, TIME, "unconfirmed"),
    ("jd", "auth_expired", "明确失效", TIME, TIME, "expired"),
    ("jd", "verification_required", "明确要求验证", TIME, TIME, "verification"),
])
def test_old_schema_migrates_only_supported_current_evidence_without_touching_secrets(tmp_path, provider,
    status, message, attempted, succeeded, expected):
    store = Store(tmp_path)
    identity = new_account(store, provider)
    store.db.execute("UPDATE accounts SET status=?,message=?,last_attempt=?,last_success=? WHERE id=?",
        (status, message, attempted, succeeded, identity))
    store.db.execute("ALTER TABLE accounts DROP COLUMN auth_state")
    store.db.execute("ALTER TABLE accounts DROP COLUMN auth_version")
    store.db.commit()
    secret_before = store.query("SELECT credentials,credentials_version FROM accounts WHERE id=?", (identity,))
    key_before = (tmp_path / "encryption.key").read_bytes()
    store.db.close()
    migrated = Store(tmp_path)
    account = migrated.account(identity)
    assert account_login_state(account)["kind"] == expected
    assert migrated.query("SELECT credentials,credentials_version FROM accounts WHERE id=?", (identity,)) == secret_before
    assert (tmp_path / "encryption.key").read_bytes() == key_before
    metadata = (account["auth_state"], account["auth_version"])
    migrated.db.close()
    restored = Store(tmp_path)
    assert (restored.account(identity)["auth_state"], restored.account(identity)["auth_version"]) == metadata
    restored.db.close()


def test_mobile_feed_recomputes_fixed_login_object_and_drops_raw_metadata_and_secrets():
    account = evidence(id="SYNTHETIC_ID", credentials={"cookie": SECRET},
        login_state={"kind": "expired", "password": SECRET})
    snapshot = {"phones": [], "accounts": [account], "parcels": []}
    before = deepcopy(snapshot)
    entry = build_mobile_feed(snapshot)["accounts"][0]
    assert entry["login_state"] == account_login_state(account)
    assert entry["query_health"]["kind"] == "partial"
    assert not {"auth_state", "auth_version", "credentials", "credentials_version"} & entry.keys()
    assert SECRET not in json.dumps(entry) and snapshot == before


@pytest.mark.parametrize("provider", ["pdd", "jd", "cainiao", "fengchao"])
def test_dashboard_mobile_keep_login_independent_after_partial_and_later_network_failure(tmp_path, provider):
    class SyntheticProvider:
        fail = False
        def sync(self, credentials):
            if self.fail:
                raise ProviderError("network_error", "合成网络连接失败，旧记录保留")
            return SyncResult([], complete=False, warnings=[JD if provider == "jd" else PDD])
    adapter = SyntheticProvider()
    app = create_app(tmp_path, {provider: adapter}, scheduler=False)
    with TestClient(app) as client:
        client.post("/api/session", json={"code": app.state.store.access_code})
        identity = new_account(app.state.store, provider)
        app.state.sync_one(identity)
        dashboard = client.get("/api/dashboard").json()["accounts"][0]
        feed = client.get("/api/mobile-feed").json()["accounts"][0]
        assert dashboard["login_state"] == feed["login_state"] == {"kind": "authenticated", "label": "已登录", "tone": "success"}
        assert dashboard["query_health"]["kind"] == "partial"
        adapter.fail = True
        app.state.sync_one(identity)
        dashboard = client.get("/api/dashboard").json()["accounts"][0]
        feed = client.get("/api/mobile-feed").json()["accounts"][0]
        assert dashboard["login_state"] == feed["login_state"] and feed["login_state"]["kind"] == "authenticated"
        assert feed["query_health"]["kind"] == "network" and SECRET not in json.dumps([dashboard, feed])
    app.state.store.db.close()


@pytest.mark.parametrize("flow", ["browser_jd", "browser_pdd", "qr", "sms", "import"])
def test_official_confirmed_flows_create_login_proof_but_import_does_not(tmp_path, flow):
    provider_name = {"browser_jd": "jd", "browser_pdd": "pdd", "qr": "cainiao", "sms": "fengchao", "import": "jd"}[flow]
    class SyntheticLogin:
        identity = None
        def start_browser(self, account_id):
            self.identity = account_id
            return {"challenge_id": "a" * 48, "viewport": {"width": 390, "height": 844}, "mode": "web"}
        def poll_browser(self, challenge_id):
            credentials = ({"cookie": "thor=" + SECRET, "query_mode": "pc"} if provider_name == "jd" else
                {"account_id": self.identity, "generation": 1})
            return {"status": "confirmed", "account_id": self.identity, "credentials": credentials}
        def finish_browser(self, challenge_id):
            return None
        def start_qr(self):
            return {"challenge_id": "synthetic_qr", "qr_content": "https://synthetic.invalid/qr"}
        def poll_qr(self, challenge_id):
            return {"status": "confirmed", "credentials": {"cookie": SECRET}}
        def start_sms(self, *args, **kwargs):
            return {"challenge_id": "synthetic_sms", "status": "pending"}
        def complete_sms(self, challenge_id, code):
            assert code == "123456"
            return {"authorization": SECRET}
        def sync(self, credentials):
            raise ProviderError("network_error", "合成联网失败")
    adapter = SyntheticLogin()
    app = create_app(tmp_path, {provider_name: adapter}, scheduler=False)
    with TestClient(app) as client:
        client.post("/api/session", json={"code": app.state.store.access_code})
        app.state.store.import_phones([{"owner": "合成家人", "phone": "19900000000"}])
        phone_id = app.state.store.query("SELECT id FROM phones")[0]["id"]
        account = app.state.store.add_account(provider_name, "合成官方授权", phone="19900000000")
        identity = account["id"]
        if flow.startswith("browser"):
            start = client.post(f"/api/accounts/{identity}/browser", json={})
            assert start.status_code == 200
            response = client.post("/api/browser-auth/" + start.json()["challenge_id"] + "/poll")
        elif flow == "qr":
            assert client.post(f"/api/accounts/{identity}/qr").status_code == 200
            response = client.post("/api/auth/synthetic_qr/poll")
        elif flow == "sms":
            assert client.post(f"/api/accounts/{identity}/sms", json={"phone": "19900000000"}).status_code == 200
            response = client.post("/api/auth/synthetic_sms/sms", json={"code": "123456"})
        else:
            response = client.post(f"/api/accounts/{identity}/credentials", json={"content": "thor=" + SECRET})
        assert response.status_code == 200
        if response.json().get("status") == "identity_required":
            challenge_id = start.json()["challenge_id"] if flow.startswith("browser") else "synthetic_qr" if flow == "qr" else "synthetic_sms"
            response = client.post(f"/api/auth/{challenge_id}/confirm-identity", json={
                "phone_id": phone_id, "acknowledge_unverified": True})
            assert response.status_code == 200 and response.json()["status"] == "confirmed"
        for worker in threading.enumerate():
            if getattr(worker, "_target", None) is app.state.sync_one:
                worker.join(timeout=5)
                assert not worker.is_alive()
        account = app.state.store.account(identity)
        assert account["status"] == "network_error"
        expected = "unconfirmed" if flow == "import" else "authenticated"
        assert account_login_state(account)["kind"] == expected
        assert client.get("/api/dashboard").json()["accounts"][0]["login_state"]["kind"] == expected
    app.state.store.db.close()


@pytest.mark.parametrize("flow", ["qr", "sms"])
@pytest.mark.parametrize("replacement_when", ["before_finish", "during_platform_reply"])
def test_old_qr_sms_challenge_cannot_overwrite_new_authorization_or_start_sync(tmp_path, flow, replacement_when):
    provider_name = "cainiao" if flow == "qr" else "fengchao"
    class SyntheticLogin:
        finish_calls = 0
        sync_calls = 0
        replace = None
        def start_qr(self):
            return {"challenge_id": "synthetic_old_qr", "qr_content": "https://synthetic.invalid/qr"}
        def poll_qr(self, challenge_id):
            self.finish_calls += 1
            if self.replace:
                self.replace()
            return {"status": "confirmed", "credentials": {"cookie": "SYNTHETIC_OLD_RESPONSE"}}
        def start_sms(self, *args, **kwargs):
            return {"challenge_id": "synthetic_old_sms", "status": "pending"}
        def complete_sms(self, challenge_id, code):
            self.finish_calls += 1
            if self.replace:
                self.replace()
            return {"authorization": "SYNTHETIC_OLD_RESPONSE"}
        def sync(self, credentials):
            self.sync_calls += 1
            return SyncResult([])
    adapter = SyntheticLogin()
    app = create_app(tmp_path, {provider_name: adapter}, scheduler=False)
    with TestClient(app) as client:
        client.post("/api/session", json={"code": app.state.store.access_code})
        identity = app.state.store.add_account(provider_name, "合成逆序授权")["id"]
        if flow == "qr":
            assert client.post(f"/api/accounts/{identity}/qr").status_code == 200
            endpoint, body = "/api/auth/synthetic_old_qr/poll", None
        else:
            assert client.post(f"/api/accounts/{identity}/sms", json={"phone": "19900000000"}).status_code == 200
            endpoint, body = "/api/auth/synthetic_old_sms/sms", {"code": "123456"}
        saved = []
        def replace():
            assert app.state.store.save_credentials(identity, {"token": "SYNTHETIC_NEW_AUTH"}, confirmed=True)
            saved.append(app.state.store.account(identity, secret=True))
        if replacement_when == "before_finish":
            replace()
        else:
            adapter.replace = replace
        response = client.post(endpoint, json=body)
        assert response.status_code == 410
        assert app.state.store.account(identity, secret=True) == saved[-1]
        assert account_login_state(saved[-1])["kind"] == "authenticated"
        assert adapter.sync_calls == 0
        expected_calls = 0 if replacement_when == "before_finish" else 1
        assert adapter.finish_calls == expected_calls
        # Re-polling must not report the discarded challenge as confirmed or
        # issue another platform request. The accepted newer session survives.
        again = client.post(endpoint, json=body)
        assert again.status_code == 410 and adapter.finish_calls == expected_calls and adapter.sync_calls == 0
        assert app.state.store.account(identity, secret=True) == saved[-1]
        assert "SYNTHETIC_NEW_AUTH" not in response.text + again.text
    app.state.store.db.close()
