"""Account/session scoped scheduling decisions for read-only parcel queries.

The caller owns task coalescing and persists outcomes before notifying this
policy. ``should_run`` is a predicate, not a task reservation. Account snapshots
must come from Store.account(); credentials and upstream messages are never
retained here. Times are UTC Unix seconds (or datetime values for tests).
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


_AUTH = frozenset({"auth", "auth_expired", "authentication", "verification", "verification_required"})
_RATE = frozenset({"rate_limit", "rate_limited"})
_RETRY = frozenset({
    "network", "network_error", "upstream", "upstream_error", "schema",
    "incomplete", "pagination", "protocol", "config", "error",
    "unavailable", "unsupported", "invalid_input",
})
_ERRORS = _AUTH | _RATE | _RETRY


def _clock(value: float | datetime | None) -> float:
    if value is None:
        value = time.time()
    if isinstance(value, datetime):
        value = (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("now must be a finite Unix timestamp or datetime")
    try:
        datetime.fromtimestamp(value, timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise ValueError("now is outside the supported date range") from None
    return float(value)


def _timestamp(value: Any) -> float | None:
    """Read persisted Store timestamps without treating bad dates as evidence."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        date = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        date = date if date.tzinfo else date.replace(tzinfo=timezone.utc)
        stamp = date.timestamp()
        return stamp if math.isfinite(stamp) else None
    except (ValueError, OverflowError, OSError):
        return None


def _identity(account_id: Any, version: Any) -> tuple[str, int]:
    if not isinstance(account_id, str) or not account_id.strip():
        raise ValueError("account id is required")
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise ValueError("credentials_version must be a nonnegative integer")
    return account_id, version


def _kind(value: Any) -> str:
    # Only controlled codes may reach dashboard metadata; never echo arbitrary
    # upstream strings or exception messages passed accidentally as a kind.
    return value if isinstance(value, str) and value in _ERRORS else "upstream_error"


def _iso(stamp: float) -> str | None:
    try:
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError):
        return None


@dataclass(frozen=True)
class _Failure:
    kind: str
    count: int
    failed_at: float
    delay: float

    @property
    def paused(self) -> bool:
        return self.kind in _AUTH


class SyncPolicy:
    def __init__(self, base_interval: float = 900, *, provider_intervals=None) -> None:
        if (isinstance(base_interval, bool) or not isinstance(base_interval, (int, float))
                or not math.isfinite(base_interval) or base_interval <= 0):
            raise ValueError("base_interval must be positive and finite")
        self.base_interval = float(base_interval)
        if provider_intervals is not None and not isinstance(provider_intervals, Mapping):
            raise ValueError("provider_intervals must be a mapping")
        self.provider_intervals = {}
        for provider, interval in (provider_intervals or {}).items():
            if (not isinstance(provider, str) or not provider or isinstance(interval, bool)
                    or not isinstance(interval, (int, float)) or not math.isfinite(interval) or interval <= 0):
                raise ValueError("provider intervals must be positive and finite")
            self.provider_intervals[provider] = float(interval)
        self._lock = threading.RLock()
        self._failures: dict[tuple[str, int], _Failure] = {}
        self._future_attempts: dict[tuple[str, int], tuple[float, float]] = {}

    def interval_for(self, account: Mapping[str, Any]) -> float:
        return self.provider_intervals.get(account.get("provider"), self.base_interval)

    @staticmethod
    def _failure(kind: str, count: int, stamp: float) -> _Failure:
        if kind in _AUTH:
            return _Failure(kind, count, stamp, 0)
        initial, maximum = (1800, 21600) if kind in _RATE else (900, 7200)
        # Saturate before exponentiation so repeated failures remain bounded.
        delay = min(initial * 2 ** min(count - 1, 5), maximum)
        return _Failure(kind, count, stamp, float(delay))

    def _state(self, account: Mapping[str, Any], stamp: float) -> tuple[tuple[str, int], _Failure | None]:
        key = _identity(account.get("id"), account.get("credentials_version", 0))
        state = self._failures.get(key)
        if account.get("status") in _AUTH and (state is None or not state.paused):
            previous = _timestamp(account.get("last_attempt"))
            state = self._failure(account["status"], max(1, state.count if state else 1),
                                  min(previous, stamp) if previous is not None else stamp)
            self._failures[key] = state
        elif state is None and account.get("status") in _ERRORS:
            # Authentication blocks survive restarts even if last_attempt is
            # missing. Other failures restart with their minimum safe delay;
            # only the database stores last_attempt, not historical counters.
            previous = _timestamp(account.get("last_attempt"))
            state = self._failure(_kind(account["status"]), 1, min(previous, stamp) if previous is not None else stamp)
            self._failures[key] = state
        if state is not None and state.failed_at > stamp:
            # NAS boot-time correction can move the wall clock backwards.
            # Re-anchor once, retaining the bounded delay instead of waiting
            # until an erroneous future date. Later polls count it down.
            state = _Failure(state.kind, state.count, stamp, state.delay)
            self._failures[key] = state
        return key, state

    def _attempt_anchor(self, key: tuple[str, int], previous: float | None, stamp: float) -> float | None:
        observed = self._future_attempts.get(key)
        if observed and observed[0] == previous:
            # Keep the fixed correction even once wall time catches up with
            # the old erroneous timestamp; do not add a second waiting period.
            anchor = min(observed[1], stamp)
            self._future_attempts[key] = (previous, anchor)
            return anchor
        if previous is not None and previous > stamp:
            self._future_attempts[key] = (previous, stamp)
            return stamp
        self._future_attempts.pop(key, None)
        return previous

    def _decision(self, account: Mapping[str, Any], stamp: float) -> dict[str, Any]:
        key, state = self._state(account, stamp)
        reason = ""
        if account.get("enabled", True) not in (True, 1, "1"):
            reason = "disabled"
        elif account.get("has_credentials") not in (True, 1):
            reason = "not_connected"
        elif state is not None and state.paused:
            reason = state.kind
        # Always honor a persisted authentication failure. The in-memory state
        # may still contain an earlier ordinary error when another read fails.
        elif account.get("status") in _AUTH:
            reason = account["status"]

        previous = _timestamp(account.get("last_attempt"))
        if previous is None:
            previous = _timestamp(account.get("last_success"))
        previous = self._attempt_anchor(key, previous, stamp)
        # save_credentials increments the generation and sets 'connected'. Its
        # old last_attempt belongs to the old session and must not delay login.
        due = stamp if account.get("status") == "connected" or previous is None else previous + self.interval_for(account)
        if state is not None and not state.paused:
            due = max(due, state.failed_at + state.delay)
        return {
            "auto_paused": bool(reason),
            "pause_reason": reason,
            "requires_reauthorization": reason in _AUTH,
            "next_attempt_at": None if reason else _iso(max(due, stamp)),
            "retry_after_seconds": None if reason else max(0, math.ceil(due - stamp)),
            "consecutive_failures": state.count if state is not None else 0,
            "last_error_kind": state.kind if state is not None else "",
            "backoff_remaining_seconds": max(0, math.ceil(state.failed_at + state.delay - stamp))
                                         if state is not None and not state.paused else 0,
            "backoff_seconds": state.delay if state is not None else 0,
        }

    def should_run(self, account: Mapping[str, Any], *, manual: bool = False, respect_backoff: bool = False,
                   now: float | datetime | None = None) -> bool:
        stamp = _clock(now)
        with self._lock:
            decision = self._decision(account, stamp)
            if manual:
                _, failure = self._state(account, stamp)
                # A human retry may bypass an ordinary query interval or
                # network/parser backoff, but never an explicit upstream
                # rate-limit cooldown for this account/session generation.
                if (failure is not None and not failure.paused
                        and (respect_backoff or failure.kind in _RATE)
                        and stamp < failure.failed_at + failure.delay):
                    return False
            return not decision["auto_paused"] and (manual or decision["retry_after_seconds"] == 0)

    def failure(self, account_id: str, version: int, kind: str,
                now: float | datetime | None = None) -> None:
        key, stamp = _identity(account_id, version), _clock(now)
        with self._lock:
            previous = self._failures.get(key)
            # A later network error cannot undo the same session's requirement
            # for human authentication or verification.
            if previous is not None and previous.paused:
                return
            count = previous.count + 1 if previous is not None else 1
            self._failures[key] = self._failure(_kind(kind), count, stamp)

    def success(self, account_id: str, version: int) -> None:
        key = _identity(account_id, version)
        with self._lock:
            previous = self._failures.get(key)
            if previous is None or not previous.paused:
                self._failures.pop(key, None)

    def info(self, account: Mapping[str, Any], *, now: float | datetime | None = None) -> dict[str, Any]:
        with self._lock:
            return self._decision(account, _clock(now))
