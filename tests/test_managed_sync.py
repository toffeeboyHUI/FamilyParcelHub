"""End-to-end local scheduling/storage tests with synthetic providers only."""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
import threading
import json
from pathlib import Path

import pytest
import httpx
from fastapi.testclient import TestClient
from app import main, storage, sync_policy
from app.providers.base import Parcel, ProviderError, SyncResult


RECEIVE, PICKUP = "assistant_receive", "assistant_pickup"
TAKEN = {"time": "2026-02-03 12:05:06", "text": "合成：收件人已从合成柜取走快件"}


class Fake:
    def __init__(self):
        self.shopping_calls = 0
        self.assistant_calls = []
        self.errors = {}
        self.action = None

    def sync(self, credentials):
        self.shopping_calls += 1
        return SyncResult([item("")])

    def sync_assistant(self, credentials, *, scopes):
        self.assistant_calls.append((dict(credentials), tuple(scopes)))
        if self.action:
            result = self.action(credentials, scopes)
            if result is not None:
                return result
        results, errors = {}, {}
        for scope in scopes:
            if scope in self.errors:
                errors[scope] = ProviderError(self.errors[scope], "合成：范围查询失败")
            else:
                row = item(scope)
                results[scope] = SyncResult([row], complete=scope == PICKUP, source_scope=scope,
                    current_inventory_source_ids=(row.source_id,) if scope == PICKUP else ())
        return SimpleNamespace(results=results, errors=errors)


def item(scope, **changes):
    row = Parcel((scope or "shopping") + ":SYNTHETIC_ROW", tracking_number="SYNTHETIC_PHYSICAL_WAYBILL",
        order_id="SYNTHETIC_ORDER", carrier="中通", status="pending", pickup_code="SYNTHETIC-CODE",
        location="合成驿站", status_raw="合成：请凭取件码领取")
    return replace(row, **changes)


@pytest.fixture
def env(tmp_path, monkeypatch):
    assert Path(storage.__file__).resolve() == Path(__file__).resolve().parents[1] / "app/storage.py"
    clock = SimpleNamespace(value=datetime(2026, 10, 23, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(sync_policy, "time", SimpleNamespace(time=lambda: clock.value))
    monkeypatch.setattr(storage, "now", lambda: datetime.fromtimestamp(clock.value, timezone.utc).isoformat(timespec="seconds"))
    provider = Fake()
    app = main.create_app(tmp_path, {"pdd": provider}, scheduler=False)
    store = app.state.store
    aid = store.add_account("pdd", "合成主账号")["id"]
    store.save_credentials(aid, {"account_id": aid, "generation": 5}, confirmed=True)
    value = SimpleNamespace(app=app, store=store, aid=aid, version=store.account(aid)["credentials_version"],
        provider=provider, clock=clock)
    yield value
    store.db.close()


def configure(env, scopes=(RECEIVE, PICKUP)):
    current = env.store.account(env.aid)
    return env.store.configure_source_scopes(env.aid, scopes, expected_version=current["credentials_version"],
        expected_scope_revision=current.get("source_scope_revision", 0))["revision"]


def states(env):
    return {row["source_scope"]: row for row in env.store.source_scopes(env.aid)}


def test_default_account_keeps_original_shopping_path_and_no_scope_fields(env):
    assert env.app.state.sync_one(env.aid) == "succeeded"
    assert env.provider.shopping_calls == 1 and not env.provider.assistant_calls
    assert "source_scopes" not in env.store.account(env.aid)
    assert env.store.parcels()[0]["pickup_code"] == "SYNTHETIC-CODE"


def test_one_assistant_call_commits_two_scopes_without_touching_retired_shopping(env):
    assert env.app.state.sync_one(env.aid) == "succeeded"
    old = env.store.query("SELECT * FROM source_parcels WHERE source_scope='' ")[0]
    configure(env)
    env.clock.value += 20
    assert env.app.state.sync_one(env.aid) == "succeeded"
    assert env.provider.shopping_calls == 1 and len(env.provider.assistant_calls) == 1
    assert env.provider.assistant_calls[0][1] == (PICKUP, RECEIVE)
    assert env.store.query("SELECT * FROM source_parcels WHERE source_scope='' ")[0] == old
    assert states(env)[""]["enabled"] == 0 and states(env)[PICKUP]["status"] == "ready"
    assert states(env)[RECEIVE]["status"] == "partial"
    row = env.store.parcels()[0]
    assert len(row["sources"]) == 3 and row["recipient_phone_ids"] == []


@pytest.mark.parametrize("manual", [False, True])
def test_all_disabled_managed_account_never_falls_back_to_shopping(env, manual):
    configure(env, [])
    assert env.app.state.sync_one(env.aid, manual=manual) == "skipped"
    env.app.state.sync_all(manual=manual)
    assert env.provider.shopping_calls == 0 and not env.provider.assistant_calls
    assert not env.store.query("SELECT * FROM source_parcels")


def test_assistant_failure_does_not_trigger_shopping_fallback_or_empty_commit(env):
    configure(env)
    assert env.app.state.sync_one(env.aid) == "succeeded"
    old = env.store.query("SELECT * FROM source_parcels")
    env.provider.action = lambda *_: (_ for _ in ()).throw(ProviderError("schema", "合成：响应结构未知"))
    assert env.app.state.sync_one(env.aid) == "failed"
    assert env.store.query("SELECT * FROM source_parcels") == old
    assert env.provider.shopping_calls == 0
    assert env.store.account(env.aid)["auth_state"] == "authenticated"


def test_missing_assistant_method_is_explicit_failure_without_legacy_fallback(env):
    configure(env)
    env.app = main.create_app(env.store.root, {"pdd": SimpleNamespace(sync=lambda _: pytest.fail("shopping fallback"))}, scheduler=False)
    try:
        assert env.app.state.sync_one(env.aid) == "failed"
        assert env.app.state.store.account(env.aid)["status"] == "unavailable"
    finally:
        env.app.state.store.db.close()


@pytest.mark.parametrize("bad", ["missing", "overlap", "wrong_scope", "new_credentials", "new_identity", "extra_scope"])
def test_malformed_provider_scope_contract_never_partially_commits(env, bad):
    configure(env)
    result = SyncResult([item(PICKUP)], source_scope=PICKUP)
    response = SimpleNamespace(results={PICKUP: result, RECEIVE: SyncResult([], complete=False, source_scope=RECEIVE)}, errors={})
    if bad == "missing":
        response.results.pop(RECEIVE)
    elif bad == "overlap":
        response.errors[PICKUP] = ProviderError("schema", "合成")
    elif bad == "wrong_scope":
        result.source_scope = RECEIVE
    elif bad == "new_credentials":
        result.credentials = {"synthetic": "forbidden replacement"}
    elif bad == "new_identity":
        result.account_identity = {"provider_account_id": "SYNTHETIC"}
    else:
        response.results[""] = SyncResult([])
    env.provider.action = lambda *_: response
    assert env.app.state.sync_one(env.aid) == "failed"
    assert not env.store.query("SELECT * FROM source_parcels")
    assert not any(s["last_success"] for s in states(env).values())


def test_valid_pickup_and_receive_error_have_independent_success_and_failure_clocks(env):
    configure(env)
    env.provider.errors[RECEIVE] = "schema"
    assert env.app.state.sync_one(env.aid) == "failed"
    source = states(env)
    assert source[PICKUP]["status"] == "ready" and source[PICKUP]["last_success"]
    assert source[RECEIVE]["status"] == "schema" and source[RECEIVE]["last_success"] is None
    assert env.store.parcels()[0]["pickup_code"] == "SYNTHETIC-CODE"
    assert env.store.account(env.aid)["auth_state"] == "authenticated"


def test_manual_assistant_detail_preserves_pickup_and_only_displays_the_remark(env, monkeypatch):
    monkeypatch.setattr(main, "time", SimpleNamespace(time=lambda: env.clock.value, monotonic=main.time.monotonic))
    configure(env)
    assert env.app.state.sync_one(env.aid) == "succeeded"
    row = env.store.parcels()[0]
    seen_at = row["seen_at"]
    observed = []

    def fetch(_credentials, tracking, carrier_ref):
        observed.append((tracking, carrier_ref))
        return {"carrier_ref": "17", "alias": "合成亲友", "events": [TAKEN]}

    env.provider.query_assistant_waybill = fetch
    with TestClient(env.app) as client:
        assert client.post("/api/session", json={"code": env.store.access_code}).status_code == 200
        path = f"/api/parcels/{row['id']}/trace"
        answer = client.post(path, json={})
        assert answer.status_code == 200
        data = answer.json()["parcel"]
        assert data["owner"] == "合成亲友（拼多多备注）"
        assert data["events"][0]["text"] == TAKEN["text"]
        assert data["recipient_phone_ids"] == [] and data["seen_at"] == seen_at
        assert data["status"] == row["status"] and data["pickup_code"] == row["pickup_code"]
        assert client.post(path, json={}).json()["cached"]
        assert observed == [(row["tracking_number"], "")]


def test_assistant_uses_account_interval_even_when_receive_errors(env):
    configure(env)
    env.provider.errors[RECEIVE] = "schema"
    env.app.state.sync_all()
    failed_clock = states(env)[RECEIVE]["last_attempt"]
    env.clock.value += 8 * 3600 - 1
    env.app.state.sync_all()
    assert [scopes for _, scopes in env.provider.assistant_calls] == [(PICKUP, RECEIVE)]
    assert states(env)[RECEIVE]["last_attempt"] == failed_clock
    env.clock.value += 1
    env.app.state.sync_all()
    assert [scopes for _, scopes in env.provider.assistant_calls] == [(PICKUP, RECEIVE), (PICKUP, RECEIVE)]
    env.provider.errors.clear()
    assert env.app.state.sync_one(env.aid, manual=True) == "succeeded"
    assert env.provider.assistant_calls[-1][1] == (PICKUP, RECEIVE)


@pytest.mark.parametrize("kind", ["auth_expired", "verification_required", "rate_limited"])
def test_account_authentication_or_rate_error_pauses_all_scopes(env, kind):
    configure(env)
    env.provider.action = lambda *_: (_ for _ in ()).throw(ProviderError(kind, "合成：官方要求停止查询"))
    assert env.app.state.sync_one(env.aid) == "failed"
    assert env.app.state.sync_one(env.aid) == "skipped"
    env.app.state.sync_all()
    assert len(env.provider.assistant_calls) == 1
    assert env.store.account(env.aid)["status"] == kind


def test_concurrent_disable_drops_late_success_and_stops_without_busy_retry(env):
    configure(env)
    def disable(*_):
        configure(env, [])
    env.provider.action = disable
    assert env.app.state.sync_one(env.aid) == "skipped"
    assert len(env.provider.assistant_calls) == 1 and env.provider.shopping_calls == 0
    assert not env.store.query("SELECT * FROM source_parcels")


def test_configuration_changes_every_query_are_bounded_to_one_reload(env):
    configure(env)
    # A distinct configuration revision keeps invalidating the in-flight
    # result. Idempotent configure(same scopes) deliberately does not advance.
    def invalidate(*_):
        env.store.write("UPDATE accounts SET source_scope_revision=source_scope_revision+1 WHERE id=?", (env.aid,))
    env.provider.action = invalidate
    assert env.app.state.sync_one(env.aid) == "skipped"
    assert len(env.provider.assistant_calls) == 2
    assert not env.store.query("SELECT * FROM source_parcels")


def test_reauthorization_during_query_gets_one_new_version_query(env):
    configure(env)
    def reauthorize(credentials, scopes):
        if len(env.provider.assistant_calls) == 1:
            env.store.save_credentials(env.aid, {"account_id": env.aid, "generation": 6},
                expected_version=env.version, confirmed=True)
    env.provider.action = reauthorize
    assert env.app.state.sync_one(env.aid) == "succeeded"
    assert [creds["generation"] for creds, _ in env.provider.assistant_calls] == [5, 6]
    assert env.store.account(env.aid)["credentials_version"] == env.version + 1
    assert len(env.store.query("SELECT * FROM source_parcels")) == 2


def test_late_global_error_cannot_fail_disabled_scope_revision(env):
    configure(env)
    def failure(*_):
        configure(env, [])
        raise ProviderError("auth_expired", "合成：旧范围的迟到授权错误")
    env.provider.action = failure
    assert env.app.state.sync_one(env.aid) == "skipped"
    assert env.store.account(env.aid)["auth_state"] == "authenticated"
    assert env.store.account(env.aid)["status"] != "auth_expired"
    assert len(env.provider.assistant_calls) == 1


def test_explicit_legacy_mode_rollback_remains_scope_isolated(env):
    configure(env)
    assert env.app.state.sync_one(env.aid) == "succeeded"
    before = env.store.query("SELECT * FROM source_parcels ORDER BY source_scope")
    configure(env, [""])
    assert env.app.state.sync_one(env.aid) == "succeeded"
    after = env.store.query("SELECT * FROM source_parcels WHERE source_scope!='' ORDER BY source_scope")
    assert after == before and env.provider.shopping_calls == 1
    assert len(env.provider.assistant_calls) == 1


def test_fresh_inventory_conflict_and_global_failure_recovery_keep_a3_rules(env):
    revision = configure(env)
    old = item(PICKUP, status="collected", pickup_code="", status_raw=TAKEN["text"],
        updated_at=TAKEN["time"], collected_at=TAKEN["time"], events=[TAKEN])
    assert env.store.success(env.aid, SyncResult([old], source_scope=PICKUP), expected_version=env.version,
        expected_scope_revision=revision)
    assert env.app.state.sync_one(env.aid) == "succeeded"
    row = env.store.parcels()[0]
    assert row["status"] == "pending" and row["pickup_verification"]["kind"] == "receipt_uncertain"
    assert not row["absent"] and row["pickup_code"] == "SYNTHETIC-CODE"
    assert env.app.state.managed_queries.global_failure(env.aid, env.version, revision, "auth_expired", "合成：失效")
    assert env.store.parcels()[0]["status"] == "collected"


def test_guarded_global_failure_participates_in_outer_rollback(env):
    revision = configure(env)
    before = env.store.query("SELECT * FROM accounts")
    env.store.db.execute("BEGIN")
    assert env.app.state.managed_queries.global_failure(env.aid, env.version, revision, "schema", "合成")
    env.store.db.rollback()
    assert env.store.query("SELECT * FROM accounts") == before


def test_queries_still_share_original_global_gate(env):
    configure(env)
    entered, release = threading.Event(), threading.Event()
    def wait(*_):
        entered.set()
        assert release.wait(3)
    env.provider.action = wait
    worker = threading.Thread(target=lambda: env.app.state.sync_one(env.aid))
    worker.start()
    assert entered.wait(3)
    assert env.app.state.sync_one(env.aid, _respect_backoff=True) == "coalesced"
    release.set()
    worker.join(3)
    assert not worker.is_alive() and len(env.provider.assistant_calls) == 1


def test_real_assistant_rpc_parser_main_store_and_refresh_form_one_synthetic_path(env, tmp_path):
    from test_pdd_assistant import bundle
    from app.providers.pdd_assistant import PinduoduoAssistantProvider
    calls = []
    mode = {"value": "normal"}
    def transport(request):
        assert request.url.path.endswith("/assistant-sync")
        assert not any(key in request.headers for key in ("origin", "cookie", "authorization"))
        calls.append(request.url.path)
        value = bundle()
        value.update(account_id=env.aid, generation=json.loads(request.content)["generation"])
        for entry in value["entries"]:
            for field in ("track_info_list", "combine_list"):
                for row in entry["data"].get(field, []):
                    row.update(tracking_number="SYNTHETIC_PHYSICAL_WAYBILL", shipping_name="中通")
        if mode["value"] == "empty":
            value["entries"][-1]["data"] = {"count": 0, "combine_list": []}
            value["scoped_coverage"]["pickup"].update(server_count=0, rows_observed=0)
            value["ssr"][-1].update(parcel_rows=0, pickup_server_count=0, pickup_code_rows=0)
        elif mode["value"] == "bad":
            value["entries"][-1]["data"]["count"] = 3
        elif mode["value"] == "auth":
            return httpx.Response(401, json={"kind": "auth_expired", "message": "SYNTHETIC_RAW_ERROR_MUST_NOT_LEAK"})
        return httpx.Response(200, json=value)
    key = tmp_path / "synthetic-rpc.key"
    key.write_bytes(b"s" * 32)
    client = httpx.Client(transport=httpx.MockTransport(transport))
    provider = PinduoduoAssistantProvider(client, browser_url="http://synthetic-worker", key_file=key)
    app = main.create_app(env.store.root, {"pdd": provider}, scheduler=False)
    store = app.state.store
    try:
        revision = configure(env)
        old = item(PICKUP, status="collected", pickup_code="", status_raw=TAKEN["text"],
            updated_at=TAKEN["time"], collected_at=TAKEN["time"], events=[TAKEN])
        assert store.success(env.aid, SyncResult([old], source_scope=PICKUP), expected_version=env.version,
            expected_scope_revision=revision)
        assert app.state.sync_one(env.aid) == "succeeded"
        row = store.parcels()[0]
        assert row["status"] == "pending" and row["pickup_code"] == "1-2-3000"
        assert row["title"] == "合成商品" and row["recipient_phone_ids"] == []
        assert row["pickup_verification"]["kind"] == "receipt_uncertain"
        before = store.query("SELECT * FROM source_parcels WHERE source_scope=?", (PICKUP,))
        mode["value"] = "bad"
        assert app.state.sync_one(env.aid) == "failed"
        assert store.query("SELECT * FROM source_parcels WHERE source_scope=?", (PICKUP,)) == before
        assert states(env)[PICKUP]["status"] == "schema"
        mode["value"] = "empty"
        assert app.state.sync_one(env.aid) == "succeeded"
        assert all(r["absent"] == 1 for r in store.query("SELECT absent FROM source_parcels WHERE source_scope=?", (PICKUP,)))
        assert states(env)[RECEIVE]["status"] == "partial"
        mode["value"] = "auth"
        assert app.state.sync_one(env.aid) == "failed"
        assert "SYNTHETIC_RAW_ERROR" not in json.dumps(store.account(env.aid))
        assert store.account(env.aid)["status"] == "auth_expired"
        assert len(calls) == 4
    finally:
        store.db.close()
        client.close()


@pytest.mark.parametrize("error", [ProviderError("auth_expired", "合成：迟到旧授权错误"),
    ProviderError("verification_required", "合成：迟到旧验证错误"),
    ProviderError("network_error", "合成：迟到旧网络错误"), OSError("合成"), ValueError("合成")])
def test_legacy_to_managed_transition_drops_late_error_using_revision_zero_fence(env, error):
    def shopping(_):
        env.provider.shopping_calls += 1
        configure(env)
        raise error
    env.provider.sync = shopping
    assert env.app.state.sync_one(env.aid) == "succeeded"
    assert env.provider.shopping_calls == 1 and len(env.provider.assistant_calls) == 1
    assert env.store.account(env.aid)["auth_state"] == "authenticated"
    assert set(states(env)[scope]["status"] for scope in (PICKUP, RECEIVE)) == {"ready", "partial"}
    assert len(env.store.query("SELECT * FROM source_parcels")) == 2


def test_legacy_to_managed_transition_drops_late_success_without_accountwide_absence(env):
    def shopping(_):
        env.provider.shopping_calls += 1
        configure(env)
        return SyncResult([item("")])
    env.provider.sync = shopping
    assert env.app.state.sync_one(env.aid) == "succeeded"
    assert env.provider.shopping_calls == 1 and len(env.provider.assistant_calls) == 1
    assert not env.store.query("SELECT * FROM source_parcels WHERE source_scope='' ")


@pytest.mark.parametrize("failure", [False, True])
def test_managed_to_legacy_transition_drops_old_assistant_response_and_queries_explicit_mode(env, failure):
    configure(env)
    def action(*_):
        configure(env, [""])
        if failure:
            raise ProviderError("auth_expired", "合成：旧助手范围迟到错误")
    env.provider.action = action
    assert env.app.state.sync_one(env.aid) == "succeeded"
    assert env.provider.shopping_calls == 1 and len(env.provider.assistant_calls) == 1
    assert env.store.account(env.aid)["auth_state"] == "authenticated"
    assert all(row["source_scope"] == "" for row in env.store.query("SELECT * FROM source_parcels"))


@pytest.mark.parametrize("error,kind", [(ProviderError("network_error", "合成：购物范围网络失败"), "network_error"),
    (ProviderError("schema", "合成：购物范围格式失败"), "schema"), (OSError("合成"), "network_error"),
    (ValueError("合成"), "schema"), (httpx.ConnectError("合成"), "network_error")])
def test_shopping_ordinary_failure_does_not_discard_independent_assistant_success(env, error, kind):
    configure(env, ["", PICKUP, RECEIVE])
    def shopping(_):
        env.provider.shopping_calls += 1
        raise error
    env.provider.sync = shopping
    assert env.app.state.sync_one(env.aid) == "failed"
    assert env.provider.shopping_calls == 1 and len(env.provider.assistant_calls) == 1
    assert len(env.store.query("SELECT * FROM source_parcels")) == 2
    assert states(env)[PICKUP]["status"] == "ready" and states(env)[RECEIVE]["status"] == "partial"
    assert states(env)[""]["status"] == kind
    assert env.store.account(env.aid)["auth_state"] == "authenticated"


@pytest.mark.parametrize("kind", ["auth_expired", "verification_required", "rate_limited"])
def test_shopping_authentication_or_rate_failure_remains_global_before_commits(env, kind):
    configure(env, ["", PICKUP, RECEIVE])
    env.provider.sync = lambda _: (_ for _ in ()).throw(ProviderError(kind, "合成：同账号需要停止查询"))
    assert env.app.state.sync_one(env.aid) == "failed"
    assert not env.store.query("SELECT * FROM source_parcels")
    assert env.store.account(env.aid)["status"] == kind
