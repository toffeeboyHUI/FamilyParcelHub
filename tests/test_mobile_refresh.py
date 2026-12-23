"""Human refresh authorization, bounded queueing and progress with fake providers."""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import main
from app.providers.base import Parcel, ProviderError, SyncResult
from app.refresh_jobs import RefreshJobs


def wait_until(predicate):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("Synthetic refresh did not settle")


class Provider:
    def __init__(self):
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.fail = False

    def sync(self, credentials):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(4), "Synthetic provider was not released"
        if self.fail:
            raise ProviderError("network_error", "合成连接失败，旧记录已保留")
        return SyncResult([Parcel("SYNTHETIC_SOURCE", tracking_number="SYNTHETIC_WAYBILL", carrier="合成快递",
                                  status="pending", pickup_code="SYNTHETIC_CODE")])


@pytest.fixture
def local_app(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN", "HUB_SYNC_INTERVAL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "0")
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    provider = Provider()
    app = main.create_app(tmp_path / "synthetic-db", {"fengchao": provider}, scheduler=False)
    aid = app.state.store.add_account("fengchao", "合成刷新账号")["id"]
    app.state.store.save_credentials(aid, {"synthetic_private": "SYNTHETIC_NEVER_RETURN"})
    yield app, provider, aid
    provider.release.set()
    wait_until(lambda: not app.state.refresh_jobs.active())
    app.state.store.db.close()


def home(app):
    return TestClient(app, base_url="http://192.168.88.74:18766", client=("192.168.88.20", 50100))


def test_refresh_jobs_coalesce_concurrent_clicks_and_use_monotonic_60s_cooldown():
    clock = [1000.0]
    jobs = RefreshJobs(clock=lambda: clock[0], monotonic=lambda: clock[0])
    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(lambda _: jobs.request(queued=True), range(30)))
    assert sum(result["accepted"] for result in outcomes) == 1
    assert len({result["refresh"]["id"] for result in outcomes}) == 1
    identity = outcomes[0]["refresh"]["id"]
    assert re.fullmatch(r"[a-f0-9]{32}", identity)
    assert jobs.snapshot()["state"] == "queued" and jobs.snapshot()["started_at"] is None
    assert jobs.start(identity, 3)
    assert jobs.advance(identity, "succeeded") and jobs.advance(identity, "failed") and jobs.advance(identity, "skipped")
    assert not jobs.advance(identity, "succeeded") and not jobs.finish("SYNTHETIC_STALE")
    assert jobs.finish(identity)
    state = jobs.snapshot()
    assert state["completed"] == state["total"] == state["succeeded"] + state["failed"] + state["skipped"] == 3
    state["total"] = 999
    assert jobs.snapshot()["total"] == 3  # Detached safe snapshots.
    clock[0] += 59
    cooled = jobs.request()
    assert cooled["status"] == "cooldown" and cooled["retry_after_seconds"] == 1 and not cooled["accepted"]
    clock[0] += 1
    assert jobs.request()["accepted"]


def test_task_clock_rollback_cannot_bypass_monotonic_cooldown():
    wall, mono = [1000.0], [20.0]
    jobs = RefreshJobs(clock=lambda: wall[0], monotonic=lambda: mono[0])
    identity = jobs.request()["refresh"]["id"]
    jobs.start(identity, 0)
    jobs.finish(identity)
    wall[0] -= 86400
    mono[0] += 10
    assert jobs.request()["retry_after_seconds"] == 50


@pytest.mark.parametrize("cooldown", [0, 59, True, float("inf"), "60"])
def test_manual_cooldown_cannot_be_disabled(cooldown):
    with pytest.raises(ValueError):
        RefreshJobs(cooldown=cooldown)


def test_trusted_lan_refresh_reports_running_and_completion_then_cooldown(local_app):
    app, provider, _ = local_app
    client = home(app)
    provider.release.clear()
    result = client.post("/api/mobile-refresh", json={})
    try:
        assert result.status_code == 202 and result.json()["accepted"]
        identity = result.json()["refresh"]["id"]
        assert provider.entered.wait(2)
        running = client.get("/api/mobile-feed").json()["refresh"]
        assert running["id"] == identity and running["state"] == "running" and running["completed"] == 0
        assert "SYNTHETIC_NEVER_RETURN" not in json.dumps(running)
        repeated = client.post("/api/mobile-refresh", json={}).json()
        assert repeated["status"] == "coalesced" and repeated["refresh"]["id"] == identity
        assert provider.calls == 1
    finally:
        provider.release.set()
    wait_until(lambda: app.state.refresh_jobs.snapshot()["state"] == "completed")
    finished = client.get("/api/dashboard").json()
    assert finished["refresh"]["completed"] == finished["refresh"]["succeeded"] == 1
    assert finished["query_intervals"] == {"fengchao": 300, "cainiao": 28800, "jd": 28800, "pdd": 28800}
    assert finished["scheduler_tick_seconds"] == 30
    assert client.post("/api/sync", json={}).json()["status"] == "cooldown"
    assert provider.calls == 1


def test_busy_automatic_round_queues_one_real_followup_instead_of_claiming_it_started(local_app):
    app, provider, _ = local_app
    provider.release.clear()
    background = threading.Thread(target=app.state.sync_all, daemon=True)
    background.start()
    try:
        assert provider.entered.wait(2)
        client = home(app)
        response = client.post("/api/sync", json={})
        assert response.status_code == 202 and response.json()["status"] == "queued"
        queued = app.state.refresh_jobs.snapshot()
        assert queued["state"] == "queued" and queued["started_at"] is None
        for _ in range(4):
            value = client.post("/api/mobile-refresh", json={}).json()
            assert value["coalesced"] and value["refresh"]["id"] == queued["id"]
        assert provider.calls == 1
    finally:
        provider.release.set()
        background.join(4)
    wait_until(lambda: app.state.refresh_jobs.snapshot()["state"] == "completed")
    assert provider.calls == 2
    assert app.state.refresh_jobs.snapshot()["succeeded"] == 1


def test_manual_job_waits_for_an_individual_query_without_fake_completion(local_app):
    app, provider, aid = local_app
    provider.release.clear()
    individual = threading.Thread(target=app.state.sync_one, args=(aid,), daemon=True)
    individual.start()
    try:
        assert provider.entered.wait(2)
        result = home(app).post("/api/mobile-refresh", json={}).json()
        assert result["status"] == "queued"
        assert app.state.refresh_jobs.snapshot()["completed"] == 0
    finally:
        provider.release.set()
        individual.join(4)
    wait_until(lambda: app.state.refresh_jobs.snapshot()["state"] == "completed")
    assert app.state.refresh_jobs.snapshot()["succeeded"] == 1 and provider.calls == 2


def test_manual_request_after_fast_source_was_already_processed_gets_one_real_next_round(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    fast, slow = Provider(), Provider()
    slow.release.clear()
    app = main.create_app(tmp_path, {"fengchao": fast, "pdd": slow}, scheduler=False)
    store = app.state.store
    for name in ("pdd", "fengchao"):
        aid = store.add_account(name, "合成快慢来源")["id"]
        store.save_credentials(aid, {"synthetic": True})
    background = threading.Thread(target=app.state.sync_all, daemon=True)
    try:
        background.start()
        assert slow.entered.wait(2) and fast.calls == 1  # FC was queried before the user collected it.
        response = home(app).post("/api/mobile-refresh", json={}).json()
        assert response["status"] == "queued" and fast.calls == 1
        for _ in range(3):
            assert home(app).post("/api/sync", json={}).json()["status"] == "coalesced"
        slow.release.set()
        background.join(4)
        wait_until(lambda: not app.state.refresh_jobs.active())
        assert fast.calls == slow.calls == 2  # The queued round really rechecks fast sources once.
        progress = app.state.refresh_jobs.snapshot()
        assert progress["state"] == "completed" and progress["completed"] == progress["succeeded"] == 2
    finally:
        slow.release.set()
        background.join(4)
        wait_until(lambda: not app.state.refresh_jobs.active())
        store.db.close()


def test_manual_failures_keep_previous_records_and_authorization_pauses_are_skipped(local_app):
    app, provider, aid = local_app
    app.state.sync_one(aid)
    before = home(app).get("/api/mobile-feed").json()["parcels"]
    provider.fail = True
    blocked = app.state.store.add_account("fengchao", "合成待重授权账号")["id"]
    app.state.store.save_credentials(blocked, {"synthetic": True})
    app.state.store.failure(blocked, "auth_expired", "合成需要本人重新验证")
    result = home(app).post("/api/mobile-refresh", json={}).json()
    wait_until(lambda: app.state.refresh_jobs.snapshot()["state"] == "completed")
    progress = app.state.refresh_jobs.snapshot()
    assert result["accepted"] and progress["total"] == progress["completed"] == 2
    assert progress["failed"] == 1 and progress["skipped"] == 1 and progress["succeeded"] == 0
    after = home(app).get("/api/mobile-feed").json()["parcels"]
    assert len(after) == len(before) == 1
    assert after[0]["id"] == before[0]["id"] and after[0]["pickup_code"] == before[0]["pickup_code"]
    assert app.state.store.account(blocked)["status"] == "auth_expired"


def test_partial_sync_counts_actual_returned_results_without_claiming_completeness(local_app):
    app, provider, aid = local_app

    def partial(_credentials):
        provider.calls += 1
        return SyncResult([Parcel("SYNTHETIC_PARTIAL", status="unknown")], complete=False,
                          warnings=["合成部分物流详情未取得"])

    provider.sync = partial
    assert home(app).post("/api/mobile-refresh", json={}).status_code == 202
    wait_until(lambda: not app.state.refresh_jobs.active())
    progress = app.state.refresh_jobs.snapshot()
    assert progress["state"] == "completed" and progress["succeeded"] == 1
    assert "部分结果" in progress["message"] and "全部" not in progress["message"]
    assert app.state.store.account(aid)["status"] == "partial"
    assert len(home(app).get("/api/mobile-feed").json()["parcels"]) == 1


def test_individual_human_refresh_is_coalesced_and_also_has_sixty_second_cooldown(local_app):
    app, provider, aid = local_app
    provider.release.clear()
    client = home(app)
    try:
        accepted = client.post(f"/api/accounts/{aid}/sync", json={}).json()
        assert accepted["accepted"] and provider.entered.wait(2)
        assert client.post(f"/api/accounts/{aid}/sync", json={}).json()["status"] == "coalesced"
        assert provider.calls == 1
    finally:
        provider.release.set()
    wait_until(lambda: app.state.store.account(aid)["status"] == "ready")
    cooled = client.post(f"/api/accounts/{aid}/sync", json={}).json()
    assert cooled["status"] == "cooldown" and 0 < cooled["retry_after_seconds"] <= 60
    assert provider.calls == 1


@pytest.mark.parametrize("kind", ["rate_limit", "rate_limited"])
def test_individual_refresh_reports_platform_cooldown_without_starting_query(local_app, kind):
    app, provider, aid = local_app
    current = app.state.store.account(aid)
    app.state.store.failure(aid, kind, "合成平台限制频率", expected_version=current["credentials_version"])
    app.state.sync_policy.failure(aid, current["credentials_version"], kind)
    client = home(app)
    for _ in range(2):
        response = client.post(f"/api/accounts/{aid}/sync", json={})
        assert response.status_code == 200
        value = response.json()
        assert value["status"] == "cooldown" and not value["accepted"]
        assert 1700 <= value["retry_after_seconds"] <= 1800
        assert "限制查询频率" in value["message"]
    assert provider.calls == 0
    app.state.sync_one(aid, manual=True)
    assert provider.calls == 0  # Internal/manual paths also honor the same limit.


def test_outside_readonly_token_cannot_refresh_and_even_household_session_needs_trusted_lan(local_app):
    app, provider, _ = local_app
    key = home(app).get("/api/mobile-bootstrap").json()["local_key"]
    outside = TestClient(app, base_url="https://synthetic-public.example", client=("203.0.113.25", 50101))
    headers = {"Authorization": "Bearer " + key}
    assert outside.get("/api/mobile-feed", headers=headers).status_code == 200
    assert outside.post("/api/mobile-refresh", headers=headers, json={}).status_code == 401
    assert outside.post("/api/sync", headers=headers, json={}).status_code == 401
    assert outside.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
    assert outside.post("/api/mobile-refresh", json={}).status_code == 403
    assert provider.calls == 0 and app.state.refresh_jobs.snapshot()["state"] == "idle"


def test_forwarding_header_removes_trust_even_for_lan_and_valid_session(local_app):
    app, provider, _ = local_app
    client = home(app)
    assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
    assert client.post("/api/mobile-refresh", headers={"X-Forwarded-For": "192.168.88.20"}, json={}).status_code == 403
    assert provider.calls == 0


def test_exported_fn_snapshot_contains_the_same_job_metadata_without_private_inputs(tmp_path, monkeypatch):
    target = tmp_path / "synthetic-share"
    monkeypatch.setenv("HUB_MOBILE_REPORT_DIR", str(target))
    monkeypatch.delenv("HUB_MOBILE_VIEW_URL", raising=False)
    exported = []

    def image_writer(*_args, **_kwargs):
        # Observe after the atomic feed write, rather than opening the Windows
        # destination during os.replace (which can deny sharing on that host).
        exported.append(json.loads((target / "latest.json").read_text(encoding="utf-8")))
        return {"generated_at": "SYNTHETIC"}

    monkeypatch.setattr(main, "write_mobile_report", image_writer)
    app = main.create_app(tmp_path / "synthetic-db", {}, scheduler=False)
    try:
        with TestClient(app) as client:
            assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
            response = client.post("/api/sync", json={})
            identity = response.json()["refresh"]["id"]
            wait_until(lambda: any(feed.get("refresh", {}).get("state") == "completed" for feed in exported))
            feed = json.loads((target / "latest.json").read_text(encoding="utf-8"))
            assert feed["refresh"]["id"] == identity and feed["refresh"]["total"] == 0
            assert feed["query_intervals"] == {"cainiao": 28800, "fengchao": 300, "jd": 28800, "pdd": 28800}
            assert "credentials" not in json.dumps(feed)
    finally:
        app.state.store.db.close()
