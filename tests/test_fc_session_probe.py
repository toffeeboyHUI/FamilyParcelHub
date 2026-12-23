"""Synthetic session-probe fixtures; never load a real account or use network."""

import base64
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from app.storage import Store
from app.providers.base import SyncResult


def script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "fc_session_probe.py"
    spec = importlib.util.spec_from_file_location("synthetic_fc_session_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def jwt(payload):
    encode = lambda value: base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    return encode({"alg": "HS256", "kid": "SYNTHETIC_PRIVATE_KEY_ID"}) + "." + encode(payload) + ".SYNTHETIC_SIGNATURE"


def test_unsigned_jwt_exp_is_metadata_and_other_claims_are_never_returned():
    probe = script()
    private = "SYNTHETIC_PRIVATE_CLAIM_NEVER_RETURNED"
    token = jwt({"exp": 1800000000, "sub": private, "phone": "19900000000", "uid": private})
    result = probe.token_metadata("Bearer " + token)
    assert result["shape"] == "jwt_like" and result["unverified_exp_epoch_seconds"] == 1800000000
    assert result["jwt_signature_verified"] is False and result["jwt_exp_is_authorization_evidence"] is False
    output = json.dumps(result)
    assert all(value not in output for value in (token, private, "19900000000", "SYNTHETIC_PRIVATE_KEY_ID"))


@pytest.mark.parametrize("value", [True, "19900000000", float("inf"), 10 ** 1000, "SYNTHETIC_SECRET_EXPIRY"])
def test_unusable_or_phone_like_expiry_values_expose_only_type(value):
    probe = script()
    result = probe.expiry_fields({"expireTime": value, "expires_in": value})
    assert result["expireTime"]["safe_numeric_value"] is None
    assert result["expires_in"]["safe_numeric_value"] is None
    assert str(value) not in json.dumps(result) if not isinstance(value, bool) else True


@pytest.mark.parametrize("incoming,exists,changed", [
    (None, False, False), ("SYNTHETIC_ORIGINAL_TOKEN", True, False), ("SYNTHETIC_ROTATED_TOKEN", True, True),
])
def test_response_reports_rotation_without_returning_or_saving_tokens(incoming, exists, changed):
    probe = script()
    private = "SYNTHETIC_PRIVATE_RESPONSE_BODY"
    original = "SYNTHETIC_ORIGINAL_TOKEN"
    response = httpx.Response(200, json={
        "success": True, "code": "030100000", "msg": private,
        "data": {"cabinets": [{"address": private}], "expires_in": 1800,
                 "refresh_token": private, "expiresAt": 1800000000000},
    }, headers={"Authorization": incoming} if incoming else {})
    result = probe.summarize(response, {"authorization": original, "phone": "19900000000", "refreshToken": private})
    assert result["response_authorization_present"] is exists
    assert result["response_authorization_changed"] is changed
    assert result["response_expiry_fields"]["data"]["expiresAt"]["safe_numeric_value"] == 1800000000
    assert result["response_expiry_fields"]["data"]["expires_in"]["safe_numeric_value"] == 1800
    assert result["response_secret_field_presence"]["data"]["refresh_token"] == {"present": True, "type": "str"}
    assert result["credentials_saved"] is False and result["renewal_request_sent"] is False
    output = json.dumps(result)
    assert all(value not in output for value in (original, private, "19900000000"))
    assert incoming is None or incoming not in output


def ready(store, *, label="合成本人账号", owner="本人", enabled=True, state="ready", token="SYNTHETIC_OWN_TOKEN", device="SYNTHETIC_OWN_DEVICE"):
    account_id = store.add_account("fengchao", label, owner=owner, phone="19900000000")["id"]
    store.save_credentials(account_id, {"authorization": token, "device_id": device})
    store.success(account_id, SyncResult([]))
    store.write("UPDATE accounts SET status=?,enabled=? WHERE id=?", (state, int(enabled), account_id))
    return account_id


def test_default_selects_only_explicit_self_ready_session_and_does_exactly_one_get(tmp_path, monkeypatch):
    probe = script(); store = Store(tmp_path)
    mine = ready(store)
    ready(store, owner="合成家人", token="SYNTHETIC_RELATIVE_TOKEN")
    ready(store, label="合成未成功本人", state="upstream_error", token="SYNTHETIC_ERROR_TOKEN")
    ready(store, label="合成已暂停本人", enabled=False, token="SYNTHETIC_DISABLED_TOKEN")
    before = store.account(mine, secret=True)
    calls = []

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["verify"] is True and kwargs["follow_redirects"] is False
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url, **kwargs):
            calls.append(url)
            assert url == "https://consumer.fcbox.com/post/mobilePick/queryWaitPick"
            assert kwargs["params"] == {"channelCode": "ANDROID_FC_APP"}
            assert kwargs["headers"]["Authorization"] == "SYNTHETIC_OWN_TOKEN"
            assert "SYNTHETIC_OWN_DEVICE" in kwargs["headers"]["User-Agent"]
            return httpx.Response(200, json={"success": True, "data": {"cabinets": None, "total": 0}},
                                  headers={"Authorization": "SYNTHETIC_NEW_NOT_SAVED_TOKEN"})

    monkeypatch.setenv("HUB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(probe.httpx, "Client", Client)
    try:
        result = probe.run()
        assert result["probe_performed"] and result["query_envelope_success"]
        assert result["response_authorization_changed"] and len(calls) == 1
        assert store.account(mine, secret=True) == before
        assert mine not in json.dumps(result) and "SYNTHETIC_NEW_NOT_SAVED_TOKEN" not in json.dumps(result)
    finally:
        store.db.close()


def test_ambiguous_owner_or_nonready_account_never_makes_a_request(tmp_path, monkeypatch):
    probe = script(); store = Store(tmp_path)
    first = ready(store)
    ready(store)
    not_ready = ready(store, state="auth_expired")
    monkeypatch.setenv("HUB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(probe.httpx, "Client", lambda **kwargs: pytest.fail("Ambiguous/nonready selection must not request a platform"))
    try:
        assert probe.run()["account_selection_required"]
        assert probe.run(account_id=not_ready)["probe_performed"] is False
        assert probe.run(account_id="SYNTHETIC_NONEXISTENT_ACCOUNT")["probe_performed"] is False
    finally:
        store.db.close()


def test_explicit_selected_ready_id_and_missing_owned_device_do_not_guess_identity(tmp_path, monkeypatch):
    probe = script(); store = Store(tmp_path)
    selected = ready(store, owner="合成家人", device="")
    monkeypatch.setenv("HUB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(probe.httpx, "Client", lambda **kwargs: pytest.fail("A missing owned device must not be replaced or requested"))
    try:
        assert probe.run()["account_selection_required"]
        assert probe.run(account_id=selected) == {"probe_performed": False, "owned_device_unavailable": True}
    finally:
        store.db.close()


def test_oldest_ready_selects_one_by_creation_order_not_owner_or_insert_order(tmp_path, monkeypatch):
    probe = script(); store = Store(tmp_path)
    newer = ready(store, owner="合成家人甲", token="SYNTHETIC_NEWER_TOKEN")
    oldest = ready(store, owner="合成家人乙", token="SYNTHETIC_OLDEST_TOKEN")
    disabled = ready(store, owner="合成家人丙", enabled=False)
    expired = ready(store, owner="合成家人丁", state="auth_expired")
    for identifier, created in ((newer, "2026-10-20T00:00:00Z"), (oldest, "2026-10-10T00:00:00Z"),
                                (disabled, "2026-10-01T00:00:00Z"), (expired, "2026-10-01T00:00:00Z")):
        store.write("UPDATE accounts SET created_at=? WHERE id=?", (created, identifier))
    calls = []

    class Client:
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url, **kwargs):
            calls.append(url)
            assert kwargs["headers"]["Authorization"] == "SYNTHETIC_OLDEST_TOKEN"
            return httpx.Response(200, json={"success": True, "code": "030100000", "data": {"cabinets": None, "total": 0}})

    monkeypatch.setenv("HUB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(probe.httpx, "Client", Client)
    try:
        result = probe.run(oldest_ready=True)
        assert result["probe_performed"] and len(calls) == 1
        assert all(identifier not in json.dumps(result) for identifier in (newer, oldest, disabled, expired))
    finally:
        store.db.close()
