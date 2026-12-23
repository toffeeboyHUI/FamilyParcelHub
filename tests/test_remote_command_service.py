"""End-to-end synthetic file commands use normal isolated backend queues."""
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import main
from app.mobile_access import READ_PATHS
from app.providers.base import Parcel, ProviderError, SyncResult
from test_remote_commands import KEY, STAMP, command, configuration, write_command


def wait_until(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError("Synthetic command task did not settle")


class Provider:
    def __init__(self):
        self.calls = 0
        self.entered, self.release = threading.Event(), threading.Event()
        self.release.set()
        self.error = False

    def sync(self, _credentials):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(5)
        if self.error:
            raise ProviderError("network_error", "合成平台错误，已有包裹保留")
        return SyncResult([Parcel("SYNTHETIC_SOURCE", status="pending", pickup_code="SYNTHETIC_CODE")])


@pytest.fixture
def service(tmp_path, monkeypatch):
    for name in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN", "HUB_SYNC_INTERVAL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "0")
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    root = tmp_path / "synthetic-data"
    config = configuration(root)
    provider = Provider()
    app = main.create_app(root, {"fengchao": provider}, scheduler=False)
    store = app.state.store
    aid = store.add_account("fengchao", "合成已授权账号")["id"]
    store.save_credentials(aid, {"synthetic_private": "SYNTHETIC_NEVER_EXPORT"})
    clock = [float(STAMP)]
    app.state.remote_commands.clock = lambda: clock[0]
    yield app, provider, aid, clock, config
    provider.release.set()
    wait_until(lambda: not app.state.refresh_jobs.active())
    app.state.remote_commands.close()
    store.db.close()


def settle(app, clock, index=0):
    path = write_command(app.state.store.root, command(index, issued=int(clock[0])))

    def consumed():
        app.state.remote_commands.poll()
        clock[0] += 1
        return not path.exists()

    wait_until(consumed)


def home(app):
    return TestClient(app, base_url="http://192.168.88.74:18766", client=("192.168.88.20", 50100))


def status(app):
    return json.loads((app.state.store.root / "mobile-view" / "refresh-status.json").read_text(encoding="utf-8"))


def test_valid_file_runs_once_with_real_ack_then_persistent_exact_terminal(service):
    app, provider, _, clock, _ = service
    settle(app, clock)
    wait_until(lambda: not app.state.refresh_jobs.active())
    def terminal_saved():
        app.state.remote_commands.poll()
        return "refresh" in status(app)["requests"][0]

    wait_until(terminal_saved)
    ack = status(app)["requests"][0]
    assert provider.calls == 1 and ack["status"] in ("started", "queued")
    assert ack["refresh_id"] == ack["refresh"]["id"] and ack["refresh"]["state"] == "completed"
    assert b"SYNTHETIC_NEVER_EXPORT" not in (app.state.store.root / "mobile-view" / "refresh-status.json").read_bytes()
    settle(app, clock)
    assert provider.calls == 1  # Re-uploaded nonce, not a second query.


@pytest.mark.parametrize("failure", ["auth_expired", "verification_required", "rate_limited"])
def test_remote_command_never_overrides_auth_verification_or_rate_backoff(service, failure):
    app, provider, aid, clock, _ = service
    app.state.store.failure(aid, failure, "合成来源暂不可查询")
    settle(app, clock)
    wait_until(lambda: not app.state.refresh_jobs.active())
    assert provider.calls == 0 and app.state.refresh_jobs.snapshot()["skipped"] == 1
    assert app.state.store.account(aid)["status"] == failure


def test_remote_user_action_can_override_only_normal_regular_interval(service):
    app, provider, aid, clock, _ = service
    app.state.store.success(aid, SyncResult([]))
    assert not app.state.sync_policy.should_run(app.state.store.account(aid))
    settle(app, clock)
    wait_until(lambda: not app.state.refresh_jobs.active())
    assert provider.calls == 1


def test_upload_ack_is_coalesced_not_new_work_while_task_running(service):
    app, provider, _, clock, _ = service
    provider.release.clear()
    try:
        settle(app, clock, 0)
        assert provider.entered.wait(2)
        settle(app, clock, 1)
        requests = status(app)["requests"]
        assert requests[0]["status"] == "coalesced" and requests[0]["refresh_id"] == requests[1]["refresh_id"]
        assert provider.calls == 1
    finally:
        provider.release.set()


def test_global_sixty_second_cooldown_still_applies_to_new_valid_remote_nonces(service):
    app, provider, _, clock, _ = service
    settle(app, clock)
    wait_until(lambda: not app.state.refresh_jobs.active())
    settle(app, clock, 1)
    assert status(app)["requests"][0]["status"] == "cooldown" and provider.calls == 1


def test_query_failure_keeps_original_payload_and_never_turns_into_empty_success(service):
    app, provider, aid, clock, _ = service
    app.state.store.success(aid, SyncResult([Parcel("SYNTHETIC_OLD", status="pending", pickup_code="SYNTHETIC_OLD_CODE")]))
    before = app.state.store.query("SELECT payload FROM source_parcels WHERE account_id=?", (aid,))[0]["payload"]
    provider.error = True
    settle(app, clock)
    wait_until(lambda: not app.state.refresh_jobs.active())
    assert provider.calls == 1 and app.state.refresh_jobs.snapshot()["failed"] == 1
    assert app.state.store.query("SELECT payload FROM source_parcels WHERE account_id=?", (aid,))[0]["payload"] == before
    assert app.state.store.account(aid)["status"] == "network_error"


def test_refresh_secrets_are_only_in_strict_lan_bootstrap_not_readcap_or_status(service):
    app, provider, _, _, config = service
    local = home(app)
    bootstrap = local.get("/api/mobile-bootstrap").json()
    assert bootstrap["refresh_config"] == config
    outside = TestClient(app, base_url="https://synthetic-public.example", client=("203.0.113.25", 50101))
    headers = {"Authorization": "Bearer " + bootstrap["local_key"]}
    feed = outside.get("/api/mobile-feed", headers=headers)
    assert feed.status_code == 200 and KEY not in feed.text and "refresh_config" not in feed.text
    for method, path in (("GET", "/api/mobile-bootstrap"), ("POST", "/api/mobile-refresh"), ("POST", "/api/sync"), ("GET", "/api/settings")):
        assert outside.request(method, path, headers=headers).status_code == 401
    assert outside.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
    assert outside.get("/api/mobile-bootstrap").status_code == 403
    assert outside.post("/api/mobile-refresh", json={}).status_code == 403
    assert provider.calls == 0 and READ_PATHS == {"/api/mobile-feed", "/api/mobile-release", "/api/mobile-release/apk"}


def test_auto_round_yields_after_its_current_slow_provider_when_remote_command_is_waiting(service):
    app, provider, _, clock, _ = service
    provider.release.clear()
    extra = Provider()
    app.state.providers["pdd"] = extra
    other = app.state.store.add_account("pdd", "合成后排慢源")["id"]
    app.state.store.save_credentials(other, {"synthetic": True})
    background = threading.Thread(target=app.state.sync_all, daemon=True)
    background.start()
    try:
        assert provider.entered.wait(2)
        settle(app, clock)
        assert status(app)["requests"][0]["status"] == "queued"
        provider.release.set()
        background.join(5)
        wait_until(lambda: not app.state.refresh_jobs.active())
        assert provider.calls == 2 and extra.calls == 1  # Later source runs only in the explicit round.
    finally:
        provider.release.set()
        background.join(5)


def test_remote_coalescing_does_not_queue_an_extra_local_privilege_retry(service):
    app, provider, aid, _, _ = service
    provider.release.clear()
    first = threading.Thread(target=app.state.sync_one, args=(aid,), daemon=True)
    waiting = threading.Thread(target=app.state.sync_one, args=(aid,), kwargs={"manual": True, "_wait": True, "_respect_backoff": True}, daemon=True)
    try:
        first.start()
        assert provider.entered.wait(2)
        waiting.start()
        provider.release.set()
        first.join(4)
        waiting.join(4)
        assert provider.calls == 1
    finally:
        provider.release.set()
        first.join(5)
        if waiting.ident is not None:
            waiting.join(5)


def test_enabled_lifespan_watcher_accepts_stable_signed_file_without_any_http_write(service):
    app, provider, _, clock, _ = service
    # Use actual time here; waiting for the actual one-second watcher is the
    # behavior being checked, with a fake upstream provider only.
    app.state.remote_commands.clock = time.time
    with TestClient(app) as client:
        assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
        assert client.get("/api/mobile-feed").status_code == 200 and provider.calls == 0
        write_command(app.state.store.root, command(issued=int(time.time())))
        wait_until(lambda: provider.calls == 1 and not app.state.refresh_jobs.active())
    assert provider.calls == 1


@pytest.mark.parametrize("failure", ["network_error", "upstream_error", "schema", "incomplete", "unavailable"])
def test_verified_remote_human_retry_bypasses_ordinary_failure_wait_only(service, failure):
    app, provider, aid, clock, _ = service
    account = app.state.store.account(aid)
    app.state.store.failure(aid, failure, "合成：上次普通查询失败", expected_version=account["credentials_version"])
    assert not app.state.sync_policy.should_run(app.state.store.account(aid), manual=False)
    settle(app, clock)
    wait_until(lambda: not app.state.refresh_jobs.active())
    assert provider.calls == 1 and app.state.refresh_jobs.snapshot()["succeeded"] == 1
    assert app.state.store.account(aid)["status"] == "ready"
    # Replay or a fresh nonce in the global cooldown cannot poll twice.
    settle(app, clock, 0)
    settle(app, clock, 1)
    assert provider.calls == 1
    assert status(app)["requests"][0]["status"] == "cooldown"


@pytest.mark.parametrize("failure", ["auth", "authentication", "verification", "rate_limit"])
def test_remote_human_retry_keeps_all_auth_and_rate_aliases_paused(service, failure):
    app, provider, aid, clock, _ = service
    app.state.store.failure(aid, failure, "合成：必须暂停的来源")
    settle(app, clock)
    wait_until(lambda: not app.state.refresh_jobs.active())
    assert provider.calls == 0 and app.state.refresh_jobs.snapshot()["skipped"] == 1
    assert app.state.store.account(aid)["status"] == failure
