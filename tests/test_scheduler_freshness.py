"""Virtual clock/provider fixtures; no NAS or platform requests."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app import main, storage, sync_policy
from app.providers.base import SyncResult
from app.sync_policy import SyncPolicy


class Clock:
    def __init__(self):
        self.value = datetime(2026, 10, 22, tzinfo=timezone.utc).timestamp()

    def iso(self):
        return datetime.fromtimestamp(self.value, timezone.utc).isoformat(timespec="seconds")


def account(provider="fengchao", **changes):
    return {"id": "SYNTHETIC_ACCOUNT", "provider": provider, "credentials_version": 1,
            "enabled": True, "has_credentials": True, "status": "ready", **changes}


@pytest.mark.parametrize("provider,seconds", [("fengchao", 300), ("cainiao", 300), ("jd", 900), ("pdd", 900), ("unknown", 900)])
def test_provider_intervals_change_due_time_but_default_policy_stays_compatible(provider, seconds):
    clock = Clock()
    current = account(provider, last_attempt=clock.iso())
    policy = SyncPolicy(provider_intervals={"fengchao": 300, "cainiao": 300})
    assert not policy.should_run(current, now=clock.value + seconds - 1)
    assert policy.should_run(current, now=clock.value + seconds)
    assert policy.interval_for(current) == seconds
    assert SyncPolicy().interval_for(current) == 900


@pytest.mark.parametrize("mapping", [[], {"": 300}, {"fengchao": True}, {"fengchao": 0}, {"fengchao": float("nan")}, {"fengchao": "300"}])
def test_invalid_provider_interval_mapping_is_rejected(mapping):
    with pytest.raises(ValueError):
        SyncPolicy(provider_intervals=mapping)


def test_fast_interval_never_weakens_auth_rate_or_network_backoff():
    clock = Clock()
    policy = SyncPolicy(provider_intervals={"fengchao": 300})
    current = account(last_attempt=clock.iso())
    policy.failure(current["id"], 1, "rate_limited", now=clock.value)
    assert not policy.should_run(current, now=clock.value + 1799)
    assert policy.should_run(current, now=clock.value + 1800)
    policy.failure(current["id"], 1, "auth_expired", now=clock.value + 1801)
    assert not policy.should_run(current, manual=True, now=clock.value + 86400)
    newer = account(credentials_version=2, status="connected", last_attempt=clock.iso())
    assert policy.should_run(newer, now=clock.value + 1802)
    policy.failure(current["id"], 2, "network_error", now=clock.value + 1802)
    assert not policy.should_run(newer, now=clock.value + 2701)


def test_short_ticks_do_not_add_a_whole_round_duration_or_requery_slow_sources(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(sync_policy, "time", SimpleNamespace(time=lambda: clock.value))
    monkeypatch.setattr(storage, "now", clock.iso)
    calls = []

    class Provider:
        def __init__(self, name, duration):
            self.name, self.duration = name, duration

        def sync(self, credentials):
            calls.append((self.name, clock.value))
            clock.value += self.duration
            return SyncResult([])

    providers = {name: Provider(name, duration) for name, duration in (("pdd", 90), ("jd", 90), ("cainiao", 1), ("fengchao", 1))}
    app = main.create_app(tmp_path, providers, scheduler=False)
    store = app.state.store
    try:
        for name in providers:  # Slow sources are deliberately created first.
            aid = store.add_account(name, "合成调度账号")["id"]
            store.save_credentials(aid, {"synthetic": True})
        beginning = clock.value
        app.state.sync_all()
        assert [name for name, _ in calls] == ["fengchao", "cainiao", "jd", "pdd"]
        assert clock.value == beginning + 182
        for _ in range(4):
            clock.value += 30
            app.state.sync_all()
        assert [name for name, _ in calls] == ["fengchao", "cainiao", "jd", "pdd", "fengchao", "cainiao"]
        assert calls[4][1] - calls[0][1] == 302  # Within the short-tick window, not 900+182.
        assert sum(name == "pdd" for name, _ in calls) == 1
        assert app.state.scheduler_tick_seconds == 30
    finally:
        store.db.close()


def test_real_lifespan_uses_30_second_policy_ticks_not_the_900_second_round_sleep(tmp_path, monkeypatch):
    app = main.create_app(tmp_path, {}, scheduler=True)
    sleeps = []

    async def scenario():
        finished = asyncio.Event()

        async def fake_sleep(delay):
            sleeps.append(delay)
            if len(sleeps) >= 3:
                finished.set()
                raise asyncio.CancelledError

        async def inline(function, *args):
            return function(*args)

        monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
        monkeypatch.setattr(main.asyncio, "to_thread", inline)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(finished.wait(), 2)

    try:
        asyncio.run(scenario())
        assert sleeps == [5, 30, 30]
    finally:
        app.state.store.db.close()
