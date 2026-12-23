"""Synthetic account snapshots only; this policy never contacts providers."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from app.sync_policy import SyncPolicy


NOW = datetime(2026, 10, 22, tzinfo=timezone.utc).timestamp()


def account(**changes):
    return {
        "id": "SYNTHETIC_ACCOUNT", "credentials_version": 1, "enabled": 1,
        "has_credentials": True, "status": "ready", "last_attempt": None,
        "last_success": None, **changes,
    }


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def test_regular_account_obeys_interval_and_explicit_manual_refresh_can_run():
    policy = SyncPolicy(base_interval=900)
    current = account(last_attempt=iso(NOW))
    assert not policy.should_run(current, now=NOW + 899)
    assert policy.should_run(current, now=NOW + 900)
    assert policy.should_run(current, manual=True, now=NOW + 1)
    assert policy.info(current, now=NOW)["next_attempt_at"] == iso(NOW + 900)


def test_automatic_interval_does_not_extend_manual_platform_cooldown():
    policy = SyncPolicy(provider_intervals={"jd": 28800})
    current = account(provider="jd", status="rate_limit", last_attempt=iso(NOW))
    assert not policy.should_run(current, manual=True, now=NOW + 1799)
    assert policy.info(current, now=NOW + 1799)["backoff_remaining_seconds"] == 1
    assert policy.should_run(current, manual=True, now=NOW + 1800)
    assert not policy.should_run(current, now=NOW + 28799)
    assert policy.should_run(current, now=NOW + 28800)


@pytest.mark.parametrize("kind", ["rate_limit", "rate_limited"])
def test_rate_limit_waits_at_least_half_hour_and_caps_exponential_delay(kind):
    policy = SyncPolicy(base_interval=300)
    current = account()
    attempt = NOW
    for delay in (1800, 3600, 7200, 14400, 21600, 21600):
        policy.failure(current["id"], 1, kind, now=attempt)
        metadata = policy.info(current, now=attempt)
        assert metadata["backoff_seconds"] == delay
        assert metadata["retry_after_seconds"] == delay
        assert not policy.should_run(current, now=attempt + delay - 1)
        assert policy.should_run(current, now=attempt + delay)
        assert not policy.should_run(current, manual=True, now=attempt + 1)
        assert policy.should_run(current, manual=True, now=attempt + delay)
        attempt += delay


@pytest.mark.parametrize("kind", ["rate_limit", "rate_limited"])
@pytest.mark.parametrize("respect_backoff", [False, True])
def test_manual_rate_cooldown_survives_policy_restart_and_expires_exactly(kind, respect_backoff):
    # This snapshot is the persisted Store failure state after a process
    # restart; no in-memory failure() call is needed to enforce the cooldown.
    current = account(status=kind, last_attempt=iso(NOW))
    policy = SyncPolicy()
    assert not policy.should_run(current, manual=True, respect_backoff=respect_backoff, now=NOW + 60)
    assert policy.info(current, now=NOW + 60)["retry_after_seconds"] == 1740
    assert not policy.should_run(current, manual=True, respect_backoff=respect_backoff, now=NOW + 1799)
    assert policy.should_run(current, manual=True, respect_backoff=respect_backoff, now=NOW + 1800)


@pytest.mark.parametrize("kind", ["rate_limit", "rate_limited"])
def test_manual_rate_cooldown_isolated_by_account_and_new_authorization_generation(kind):
    policy = SyncPolicy()
    current = account(last_attempt=iso(NOW))
    policy.failure(current["id"], 1, kind, now=NOW)
    assert not policy.should_run(current, manual=True, now=NOW + 1)
    # Even the same provider's other account can still be explicitly queried.
    other = account(id="SYNTHETIC_OTHER_ACCOUNT", last_attempt=iso(NOW))
    assert policy.should_run(other, manual=True, now=NOW + 1)
    newer = account(credentials_version=2, status="connected", last_attempt=iso(NOW))
    assert policy.should_run(newer, manual=True, now=NOW + 1)
    policy.failure(current["id"], 1, kind, now=NOW + 2)
    assert policy.should_run(newer, manual=True, now=NOW + 3)
    policy.failure(current["id"], 2, kind, now=NOW + 4)
    policy.success(current["id"], 1)  # Late old-session success cannot clear v2.
    assert not policy.should_run(newer, manual=True, now=NOW + 5)
    assert policy.should_run(other, manual=True, now=NOW + 5)


def test_success_clears_manual_rate_cooldown_without_forcing_regular_interval_retry():
    policy = SyncPolicy()
    current = account(last_attempt=iso(NOW))
    policy.failure(current["id"], 1, "rate_limited", now=NOW)
    assert not policy.should_run(current, manual=True, now=NOW + 1)
    policy.success(current["id"], 1)
    successful = account(last_attempt=iso(NOW + 2), last_success=iso(NOW + 2))
    assert not policy.should_run(successful, now=NOW + 3)
    assert policy.should_run(successful, manual=True, now=NOW + 3)


@pytest.mark.parametrize("kind", ["network", "network_error", "schema", "upstream_error", "incomplete"])
def test_local_manual_ordinary_error_retry_remains_available_while_remote_obeys_backoff(kind):
    current = account(status=kind, last_attempt=iso(NOW))
    policy = SyncPolicy()
    assert not policy.should_run(current, now=NOW + 1)
    assert policy.should_run(current, manual=True, respect_backoff=False, now=NOW + 1)
    assert not policy.should_run(current, manual=True, respect_backoff=True, now=NOW + 1)


@pytest.mark.parametrize("kind", [
    "network", "network_error", "upstream", "upstream_error", "schema",
    "incomplete", "pagination", "protocol", "config", "error",
    "unavailable", "unsupported", "invalid_input",
])
def test_ordinary_failures_back_off_from_fifteen_minutes_to_two_hours(kind):
    policy = SyncPolicy(base_interval=300)
    current = account()
    attempt = NOW
    for delay in (900, 1800, 3600, 7200, 7200):
        policy.failure(current["id"], 1, kind, now=attempt)
        assert policy.info(current, now=attempt)["retry_after_seconds"] == delay
        assert not policy.should_run(current, now=attempt + delay - 1)
        assert policy.should_run(current, now=attempt + delay)
        attempt += delay


@pytest.mark.parametrize("kind", ["auth", "auth_expired", "authentication", "verification", "verification_required"])
def test_authentication_and_verification_need_a_new_authorization_even_for_manual(kind):
    policy = SyncPolicy()
    current = account()
    policy.failure(current["id"], 1, kind, now=NOW)
    policy.failure(current["id"], 1, "network_error", now=NOW + 1)
    policy.success(current["id"], 1)  # A late same-session success cannot unlock.
    assert not policy.should_run(current, now=NOW + 86400 * 7)
    assert not policy.should_run(current, manual=True, now=NOW + 86400 * 7)
    metadata = policy.info(current, now=NOW)
    assert metadata["auto_paused"] and metadata["requires_reauthorization"]
    assert metadata["pause_reason"] == kind
    assert metadata["next_attempt_at"] is None and metadata["retry_after_seconds"] is None
    assert policy.should_run(account(credentials_version=2, status="connected", last_attempt=iso(NOW)), now=NOW + 2)


@pytest.mark.parametrize("kind", ["auth", "auth_expired", "verification", "verification_required"])
@pytest.mark.parametrize("last_attempt", [None, "SYNTHETIC_INVALID_TIMESTAMP", "2026-10-22T00:00:00Z"])
def test_restart_recovers_auth_pause_without_a_parseable_attempt_time(kind, last_attempt):
    policy = SyncPolicy()
    current = account(status=kind, last_attempt=last_attempt)
    assert not policy.should_run(current, now=NOW + 86400)
    assert not policy.should_run(current, manual=True, now=NOW + 86400)
    assert policy.info(current, now=NOW)["requires_reauthorization"]


def test_new_persisted_auth_error_overrides_cached_network_state_and_stays_paused():
    policy = SyncPolicy()
    policy.failure("SYNTHETIC_ACCOUNT", 1, "network_error", now=NOW)
    assert not policy.should_run(account(status="auth_expired"), manual=True, now=NOW + 1)
    policy.success("SYNTHETIC_ACCOUNT", 1)
    assert not policy.should_run(account(status="ready"), manual=True, now=NOW + 2)


def test_accounts_and_generations_do_not_share_failure_or_late_success():
    policy = SyncPolicy()
    policy.failure("SYNTHETIC_ACCOUNT", 1, "auth_expired", now=NOW)
    second = account(id="SYNTHETIC_OTHER_ACCOUNT")
    assert policy.should_run(second, now=NOW)
    newer = account(credentials_version=2, status="connected", last_attempt=iso(NOW))
    assert policy.should_run(newer, now=NOW)
    policy.failure("SYNTHETIC_ACCOUNT", 2, "network_error", now=NOW + 1)
    policy.failure("SYNTHETIC_ACCOUNT", 1, "verification_required", now=NOW + 2)
    policy.success("SYNTHETIC_ACCOUNT", 1)
    metadata = policy.info(newer, now=NOW + 2)
    assert not metadata["auto_paused"] and metadata["last_error_kind"] == "network_error"
    assert metadata["retry_after_seconds"] == 899
    assert policy.should_run(second, now=NOW + 2)


def test_success_clears_ordinary_failures_and_resumes_base_interval():
    policy = SyncPolicy()
    policy.failure("SYNTHETIC_ACCOUNT", 1, "rate_limited", now=NOW)
    policy.failure("SYNTHETIC_ACCOUNT", 1, "rate_limited", now=NOW + 1)
    policy.success("SYNTHETIC_ACCOUNT", 1)
    current = account(status="ready", last_attempt=iso(NOW + 2), last_success=iso(NOW + 2))
    metadata = policy.info(current, now=NOW + 2)
    assert metadata["consecutive_failures"] == 0 and not metadata["last_error_kind"]
    assert metadata["retry_after_seconds"] == 900
    policy.failure("SYNTHETIC_ACCOUNT", 1, "rate_limit", now=NOW + 3)
    assert policy.info(current, now=NOW + 3)["backoff_seconds"] == 1800


@pytest.mark.parametrize("changes,reason", [
    ({"enabled": 0}, "disabled"),
    ({"enabled": False}, "disabled"),
    ({"has_credentials": False}, "not_connected"),
    ({"has_credentials": None}, "not_connected"),
])
def test_manual_refresh_cannot_bypass_disabled_or_missing_authorization(changes, reason):
    policy = SyncPolicy()
    current = account(**changes)
    assert not policy.should_run(current, now=NOW)
    assert not policy.should_run(current, manual=True, now=NOW)
    assert policy.info(current, now=NOW)["pause_reason"] == reason


@pytest.mark.parametrize("kind,delay", [
    ("rate_limited", 1800), ("network_error", 900), ("schema", 900),
    ("unavailable", 900), ("unsupported", 900), ("invalid_input", 900),
])
def test_restart_preserves_minimum_delay_from_last_attempt(kind, delay):
    policy = SyncPolicy(base_interval=300)
    current = account(status=kind, last_attempt=iso(NOW))
    assert not policy.should_run(current, now=NOW + delay - 1)
    assert policy.should_run(current, now=NOW + delay)


def test_missing_retry_timestamp_is_anchored_once_not_pushed_forward_each_poll():
    policy = SyncPolicy()
    current = account(status="rate_limit", last_attempt="SYNTHETIC_INVALID_DATE")
    assert not policy.should_run(current, now=NOW)
    assert policy.info(current, now=NOW + 60)["retry_after_seconds"] == 1740
    assert policy.should_run(current, now=NOW + 1800)


@pytest.mark.parametrize("kind,delay", [("ready", 900), ("rate_limit", 1800), ("network_error", 900)])
def test_future_persisted_attempt_is_bounded_and_counts_down(kind, delay):
    policy = SyncPolicy()
    current = account(status=kind, last_attempt="9999-12-31T23:59:59+00:00")
    assert policy.info(current, now=NOW)["retry_after_seconds"] == delay
    assert policy.info(current, now=NOW + 60)["retry_after_seconds"] == delay - 60
    assert policy.should_run(current, now=NOW + delay)


def test_clock_rollback_reanchors_failure_without_unbounded_or_sliding_wait():
    policy = SyncPolicy()
    current = account(last_attempt=iso(NOW))
    policy.failure(current["id"], 1, "rate_limited", now=NOW)
    assert policy.info(current, now=NOW + 60)["retry_after_seconds"] == 1740
    earlier = NOW - 86400 * 7
    assert policy.info(current, now=earlier)["retry_after_seconds"] == 1800
    assert not policy.should_run(current, now=earlier + 1799)
    assert policy.should_run(current, now=earlier + 1800)


def test_corrected_future_timestamp_does_not_add_second_wait_when_clock_catches_up():
    policy = SyncPolicy()
    current = account(last_attempt=iso(NOW + 1000))
    assert not policy.should_run(current, now=NOW)
    assert policy.should_run(current, now=NOW + 999)
    assert policy.should_run(current, now=NOW + 1000)
    assert policy.should_run(current, now=NOW + 1001)
    # A genuinely new completed attempt creates its own regular interval.
    assert not policy.should_run(account(last_attempt=iso(NOW + 1001)), now=NOW + 1002)


def test_old_or_invalid_persisted_dates_cannot_crash_metadata():
    policy = SyncPolicy()
    for when in ("0001-01-01T00:00:00+00:00", "SYNTHETIC_BAD_DATE", -1e308, float("nan")):
        current = account(last_attempt=when)
        assert policy.should_run(current, now=NOW)
        assert policy.info(current, now=NOW)["next_attempt_at"] == iso(NOW)


def test_policy_metadata_never_copies_account_secrets_or_unknown_error_text():
    policy = SyncPolicy()
    secret = "SYNTHETIC_PRIVATE_COOKIE_DO_NOT_RETURN"
    current = account(credentials={"cookie": secret}, message=secret, owner=secret, phone=secret)
    policy.failure(current["id"], 1, secret, now=NOW)
    metadata = policy.info(current, now=NOW)
    assert secret not in json.dumps(metadata)
    assert metadata["last_error_kind"] == "upstream_error"


def test_concurrent_outcomes_do_not_lose_counts_or_mix_generations():
    policy = SyncPolicy()
    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda _: policy.failure("SYNTHETIC_ACCOUNT", 1, "network_error", now=NOW), range(64)))
    metadata = policy.info(account(), now=NOW)
    assert metadata["consecutive_failures"] == 64 and metadata["backoff_seconds"] == 7200
    assert policy.should_run(account(credentials_version=2, status="connected"), now=NOW)


def test_datetime_inputs_and_offset_persisted_times_compare_in_utc():
    policy = SyncPolicy()
    local = datetime(2026, 10, 22, 8, tzinfo=timezone(timedelta(hours=8)))
    current = account(last_attempt=local.isoformat())
    assert not policy.should_run(current, now=local + timedelta(minutes=14))
    assert policy.should_run(current, now=local + timedelta(minutes=15))
    assert policy.should_run(account(), now=datetime(2026, 10, 22))


@pytest.mark.parametrize("value", [True, 0, -1, float("nan"), float("inf"), "900"])
def test_invalid_interval_is_rejected(value):
    with pytest.raises(ValueError):
        SyncPolicy(value)


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), 1e308, "SYNTHETIC_INVALID_NOW"])
def test_invalid_clock_is_rejected(value):
    with pytest.raises(ValueError):
        SyncPolicy().should_run(account(), now=value)
