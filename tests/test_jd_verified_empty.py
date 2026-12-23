"""Synthetic fixed-scope page proof. Never contacts a shopping account."""
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from app.providers.base import Parcel, ProviderError, SyncResult
from app.providers.jd import JdProvider, _pc_empty_candidate
from app.providers.jd_browser import JdBrowserAuth

SCOPE = "pc_recent_3_months"
COOKIE = "thor=SYNTHETIC_TICKET; pin=SYNTHETIC_BUYER"
CREDS = {"cookie": COOKIE, "query_mode": "pc", "owner": "合成成员"}


def candidate():
    return {"revision": 2, "success": True, "traceId": "SYNTHETIC_TRACE", "requestId": "SYNTHETIC_REQUEST", "recycleType": 0}


def proof():
    return {"schema_version": 1, "status": "verified_empty", "scope": SCOPE,
            "evidence": {key: True for key in ("authenticated", "official_empty_component", "natural_list_empty", "matched_filters", "one_list_request", "same_principal")},
            "credentials": {"cookie": "thor=SYNTHETIC_ROLLED; pin=SYNTHETIC_BUYER", "query_mode": "pc"}}


def bridge(tmp_path, result=None):
    key = tmp_path / "synthetic.key"
    key.write_bytes(b"\x01" * 32)
    calls = []
    def handler(request):
        assert request.url.path == "/v1/jd/orders/verify-empty"
        assert request.headers["x-parcel-browser-key"] == "01" * 32
        assert "cookie" not in request.headers and "authorization" not in request.headers
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=proof() if result is None else result)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return JdBrowserAuth(browser_url="http://parcel-browser:18767", key_file=key,
                         check_session=lambda _: pytest.fail("no extra platform probe"), client=client), calls


def test_bridge_exports_only_valid_scope_and_same_principal(tmp_path):
    auth, calls = bridge(tmp_path)
    try:
        result = auth.verify_empty(CREDS)
        assert result == {"scope": SCOPE, "credentials": proof()["credentials"]}
        assert calls == [{"cookie": COOKIE, "scope": SCOPE}]
        assert auth._challenges == {}
    finally:
        auth.close()


@pytest.mark.parametrize("change", [
    lambda value: value.update(status="pending"),
    lambda value: value.update(scope="all_history"),
    lambda value: value.update(schema_version=True),
    lambda value: value.update(evidence={}),
    lambda value: value["evidence"].update(authenticated=1),
    lambda value: value["evidence"].update(official_empty_component=False),
    lambda value: value["evidence"].update(same_principal=None),
    lambda value: value.update(raw_payload="SYNTHETIC_PRIVATE"),
    lambda value: value["credentials"].update(cookie="thor=SYNTHETIC; pin=OTHER"),
    lambda value: value["credentials"].update(cookie="thor=SYNTHETIC"),
    lambda value: value["credentials"].update(cookie=COOKIE + "; pin=OTHER"),
    lambda value: value["credentials"].update(cookie=COOKIE + "\nInjected=header"),
    lambda value: value["credentials"].update(query_mode="wq"),
    lambda value: value["credentials"].update(url="https://evil.example"),
])
def test_bridge_unproven_empty_or_wrong_account_cannot_be_success(tmp_path, change):
    value = proof()
    change(value)
    auth, _ = bridge(tmp_path, value)
    try:
        with pytest.raises(ProviderError) as raised:
            auth.verify_empty(CREDS)
        assert raised.value.kind == "schema"
        assert "SYNTHETIC_PRIVATE" not in str(raised.value)
    finally:
        auth.close()


def provider(raw=None, *, checked=None, enabled=True):
    calls, verifications = [], []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=candidate() if raw is None else raw)
    adapter = JdProvider(transport=httpx.MockTransport(handler), request_interval=0,
                         browser_url="http://parcel-browser:18767" if enabled else "")
    class FakeBrowser:
        def verify_empty(self, credentials):
            verifications.append(credentials)
            if isinstance(checked, Exception):
                raise checked
            return checked or {"scope": SCOPE, "credentials": proof()["credentials"]}
    adapter._browser_auth = FakeBrowser()
    return adapter, calls, verifications


@pytest.mark.parametrize("existing,complete", [(False, True), (True, False)])
def test_positive_empty_can_be_complete_only_without_any_existing_source(existing, complete):
    adapter, calls, checks = provider()
    result = adapter.sync_with_context(CREDS, has_existing_records=existing)
    assert result.parcels == [] and result.complete is complete
    assert result.credentials["query_scope"] == SCOPE
    assert result.credentials["owner"] == "合成成员"
    assert result.credentials["cookie"].startswith("thor=SYNTHETIC_ROLLED")
    assert any("近三个月" in note for note in result.warnings)
    assert any("已有历史记录" in note for note in result.warnings) is existing
    assert len(calls) == len(checks) == 1
    assert result.account_identity["provider_account_id"] == "SYNTHETIC_BUYER"


def test_ordinary_sync_is_conservative_and_context_resets_after_every_call():
    adapter, _, _ = provider()
    assert adapter.sync(CREDS).complete is False
    assert adapter.sync_with_context(CREDS, has_existing_records=False).complete is True
    assert adapter.sync(CREDS).complete is False
    with pytest.raises(ProviderError):
        adapter.sync_with_context(CREDS, has_existing_records=0)


def test_context_does_not_leak_between_parallel_accounts():
    adapter, _, _ = provider()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda old: adapter.sync_with_context(CREDS, has_existing_records=old).complete, [True, False] * 8))
    assert results == [False, True] * 8
    assert adapter.sync(CREDS).complete is False


@pytest.mark.parametrize("change", [
    lambda value: value.update(success=1), lambda value: value.update(revision=True),
    lambda value: value.update(recycleType=False), lambda value: value.update(recycleType=1),
    lambda value: value.update(code=3), lambda value: value.update(data=None),
    lambda value: value.update(error="SYNTHETIC_PRIVATE"), lambda value: value.update(requestId=""),
])
def test_unrecognized_empty_shape_never_requests_page_proof_or_becomes_empty(change):
    raw = candidate()
    change(raw)
    assert not _pc_empty_candidate(raw)
    adapter, _, checks = provider(raw)
    with pytest.raises(ProviderError):
        adapter.sync_with_context(CREDS, has_existing_records=False)
    assert checks == []


def test_no_browser_or_nonrecent_scope_does_not_silently_accept_raw_envelope():
    for enabled, credentials in [(False, CREDS), (True, {**CREDS, "date_range": "2"})]:
        adapter, _, checks = provider(enabled=enabled)
        with pytest.raises(ProviderError):
            adapter.sync_with_context(credentials, has_existing_records=False)
        assert checks == []


@pytest.mark.parametrize("kind", ["schema", "auth_expired", "verification_required", "rate_limited", "network_error"])
def test_verifier_failure_is_not_false_empty_and_context_is_reset(kind):
    adapter, _, _ = provider(checked=ProviderError(kind, "合成受控失败"))
    with pytest.raises(ProviderError) as raised:
        adapter.sync_with_context(CREDS, has_existing_records=False)
    assert raised.value.kind == kind
    adapter._browser_auth = provider()[0]._browser_auth
    assert adapter.sync(CREDS).complete is False


def test_unknown_missing_list_is_still_error_even_with_browser_configured():
    adapter, _, checks = provider({"success": True})
    with pytest.raises(ProviderError):
        adapter.sync_with_context(CREDS, has_existing_records=False)
    assert checks == []


def test_verified_recent_empty_keeps_all_existing_source_data_not_absent(tmp_path):
    from app.storage import Store
    store = Store(tmp_path)
    try:
        aid = store.add_account("jd", "合成历史账号")["id"]
        store.save_credentials(aid, CREDS)
        store.success(aid, SyncResult([Parcel("SYNTHETIC_SOURCE", tracking_number="SYNTHETIC_COMPLETE_WAYBILL",
            carrier="中通", status="pending", pickup_code="SYNTHETIC_CODE", location="合成旧驿站",
            updated_at="2026-01-01 10:00:00", events=[{"time": "2026-01-01 10:00:00", "text": "合成：待取件"}])]))
        adapter, _, _ = provider()
        result = adapter.sync_with_context(CREDS, has_existing_records=True)
        store.success(aid, result)
        row = store.parcels()[0]
        assert row["status"] == "pending" and not row["absent"]
        assert row["pickup_code"] == "SYNTHETIC_CODE" and row["location"] == "合成旧驿站"
        assert row["events"][0]["time"] == "2026-01-01 10:00:00"
        assert store.account(aid)["status"] == "partial"
    finally:
        store.db.close()


def test_verified_empty_new_account_becomes_ready_without_synthetic_parcels(tmp_path):
    from app.storage import Store
    store = Store(tmp_path)
    try:
        aid = store.add_account("jd", "合成空账号")["id"]
        store.save_credentials(aid, CREDS)
        adapter, _, _ = provider()
        store.success(aid, adapter.sync_with_context(CREDS, has_existing_records=False))
        assert store.parcels() == [] and store.orders() == []
        assert store.account(aid)["status"] == "ready"
    finally:
        store.db.close()


def test_parent_domain_cookie_only_is_seeded_into_broader_browser_scope():
    def handler(request):
        return httpx.Response(200, json=candidate(), headers={"set-cookie": "HOST_ONLY_SYNTHETIC=PRIVATE; Path=/"})
    adapter, _, checks = provider()
    adapter.transport = httpx.MockTransport(handler)
    assert adapter.sync_with_context(CREDS, has_existing_records=False).complete
    assert "HOST_ONLY_SYNTHETIC" not in checks[0]["cookie"]
