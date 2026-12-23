"""Fengchao clock references, separate from physical logistics and billing.

Only sendTm is an actual arrival.  A locally observed retention-clear transition
can start a labelled estimate; its timestamp never becomes a logistics event.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re


MARKER = "_locker_clock_observation_v1"
REFERENCE_HOURS = 18
_NORMAL = frozenset({"待取件", "待取", "待领取", "等待取件", "等待领取", "等待本人领取", "已入柜", "存放中", "正常", "滞留已解除", "已解除滞留", "已恢复正常"})
_RISKS = ("status_conflict", "pickup_code_conflict", "carrier_conflict", "owner_conflict", "manual_override_needs_review")
_ISO = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\Z")


def clock(value):
    if not isinstance(value, str) or len(value) > 80 or not _ISO.fullmatch(value):
        return None
    try:
        value = datetime.fromisoformat(value.replace("/", "-").replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone(timedelta(hours=8)))
        return value.astimezone(timezone.utc) if 2000 <= value.year <= 2100 else None
    except (ValueError, OverflowError):
        return None


def _iso(value):
    value = clock(value) if isinstance(value, str) else value
    return value.isoformat(timespec="seconds") if value is not None else ""


def _track(value):
    value = "".join(value.upper().split()) if isinstance(value, str) else ""
    return value if re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{4,79}", value) and value not in {"UNKNOWN", "NONE", "NULL", "UNDEFINED", "NEEDSMS"} else ""


def _carrier(value):
    value = value.strip().lower() if isinstance(value, str) else ""
    aliases = {"zto": "中通", "中通快递": "中通", "中通速递": "中通", "sto": "申通", "申通快递": "申通",
               "yunda": "韵达", "韵达快递": "韵达", "jt": "极兔", "j&t": "极兔", "jtexpress": "极兔", "极兔速递": "极兔", "极兔快递": "极兔",
               "sf": "顺丰", "顺丰快递": "顺丰", "顺丰速运": "顺丰", "jd": "京东", "jdl": "京东", "京东快递": "京东", "京东物流": "京东",
               "yt": "圆通", "圆通快递": "圆通", "圆通速递": "圆通"}
    return aliases.get(value, value) if value not in {"", "unknown", "其他", "其它", "未知", "未知快递", "null", "none"} else ""


def arrival(parcel):
    """Read only the adapter's typed arrival, never seen_at/query clocks."""
    if not isinstance(parcel, dict):
        return None
    entries = []
    for event in parcel.get("events", ()) if isinstance(parcel.get("events"), list) else ():
        if (isinstance(event, dict) and event.get("state_scope") != "unmatched_lifecycle"
                and event.get("status") == "pending" and (event.get("description") or event.get("text")) == "丰巢入柜"):
            value = clock(event.get("time"))
            if value is not None:
                entries.append(value)
    return max(entries) if entries else None


def _identity(account_id, version, parcel):
    stored = arrival(parcel)
    track, carrier = _track(parcel.get("tracking_number")), _carrier(parcel.get("carrier"))
    source = parcel.get("source_id")
    if (not isinstance(account_id, str) or not account_id or type(version) is not int or version < 0
            or not isinstance(source, str) or not source or not track or not carrier or stored is None):
        return None
    return {"account_id": account_id, "credentials_version": version, "source_id": source,
            "tracking_number": track, "carrier": carrier, "stored_at": _iso(stored)}


def validated_observation(marker, *, account_id, version, parcel, seen_at):
    identity = _identity(account_id, version, parcel)
    if not identity or not isinstance(marker, dict) or (type(marker.get("schema_version")) is not int or marker.get("schema_version") != 1):
        return None
    if type(marker.get("credentials_version")) is not int or any(marker.get(key) != value for key, value in identity.items()):
        return None
    seen, observed, reset = clock(seen_at), clock(marker.get("observed_at")), clock(marker.get("reset_observed_at"))
    high_water = clock(marker.get("arrival_high_water_at"))
    if (seen is None or observed is None or observed > seen or clock(identity["stored_at"]) > observed
            or high_water is None or not clock(identity["stored_at"]) <= high_water <= observed
            or type(marker.get("retained")) is not bool or type(marker.get("clock_regressed")) is not bool
            or marker["clock_regressed"] != (clock(identity["stored_at"]) < high_water)
            or marker.get("reset_observed_at") and (reset is None or reset > observed or reset < clock(identity["stored_at"]))):
        return None
    return dict(marker)


def observe_locker_clock(*, account_id, version, incoming, previous, previous_seen_at,
                         observed_at, complete, status_reported, previous_present=True):
    """Called in the existing success/CAS transaction, with native type proof.

    Incomplete responses can preserve a prior marker, but never manufacture or
    advance a reset. A missing actual native status is not a normal-state vote.
    """
    identity = _identity(account_id, version, incoming)
    observed = clock(observed_at)
    if not identity or incoming.get("status") != "pending" or observed is None or clock(identity["stored_at"]) > observed:
        return None
    previous = previous if isinstance(previous, dict) else {}
    old = validated_observation(previous.get(MARKER), account_id=account_id, version=version,
                                parcel=previous, seen_at=previous_seen_at)
    # An already established reset timestamp is historical clock provenance,
    # not permission to infer another transition after credentials rotate.
    # Preserve that prior anchor only for this exact physical lifecycle.
    history = None
    clock_history = None
    raw_old = previous.get(MARKER)
    if old is None and isinstance(raw_old, dict) and type(raw_old.get("credentials_version")) is int and raw_old["credentials_version"] < version:
        history = validated_observation(raw_old, account_id=account_id, version=raw_old["credentials_version"],
                                        parcel=previous, seen_at=previous_seen_at)
        if history and all(history.get(key) == value for key, value in identity.items() if key not in {"credentials_version", "stored_at"}):
            clock_history = history
        if history and any(history.get(key) != value for key, value in identity.items() if key != "credentials_version"):
            history = None
    same = bool(old and all(old.get(key) == value for key, value in identity.items()))
    if complete is not True or status_reported is not True:
        return old if same else history
    raw = incoming.get("status_raw")
    raw = raw.strip() if isinstance(raw, str) else ""
    if raw != "滞留中" and raw not in _NORMAL:
        return old if same else history
    if (old or history) and clock((old or history)["observed_at"]) > observed:
        return old if same else history
    old_arrival = arrival(previous)
    same_physical = (_track(previous.get("tracking_number")) == identity["tracking_number"]
                     and _carrier(previous.get("carrier")) == identity["carrier"]
                     and previous.get("source_id") == identity["source_id"])
    high_water = max([clock(identity["stored_at"])] + ([old_arrival] if same_physical and old_arrival else [])
                     + ([clock(old["arrival_high_water_at"])] if same_physical and old else [])
                     + ([clock(clock_history["arrival_high_water_at"])] if same_physical and clock_history else []))
    regressed = clock(identity["stored_at"]) < high_water
    reset_at = old.get("reset_observed_at", "") if same else history.get("reset_observed_at", "") if history else ""
    if same and not regressed and previous_present is True and old["retained"] and raw in _NORMAL and clock(old["observed_at"]) < observed:
        reset_at = _iso(observed)
    return {"schema_version": 1, **identity, "observed_at": _iso(observed), "retained": raw == "滞留中",
            "reset_observed_at": reset_at, "clock_regressed": regressed, "arrival_high_water_at": _iso(high_water)}


def _fresh(part):
    seen, succeeded = clock(part.get("seen_at")), clock(part.get("last_success"))
    return bool(part.get("_pickup_auth_current") is True and part.get("query_suspended") is False
                and part.get("account_status") in {"ready", "partial"} and seen is not None and seen == succeeded)


def _retained(part):
    marker = part.get("_locker_clock") if isinstance(part.get("_locker_clock"), dict) else {}
    return str(part.get("status_raw") or "").strip() == "滞留中" or marker.get("retained") is True


def build_locker_timing(parcel, parts, *, as_of=None):
    if (not isinstance(parcel, dict) or parcel.get("status") != "pending" or parcel.get("manual_collected")
            or parcel.get("absent") is not False or not isinstance(parcel.get("id"), str) or not parcel["id"]
            or not _track(parcel.get("tracking_number")) or any(parcel.get(flag) not in (None, False) for flag in _RISKS)):
        return None
    matching = [part for part in parts if isinstance(part, dict) and part.get("provider") == "fengchao"
                and part.get("id") == parcel.get("id") and part.get("status") == "pending" and part.get("absent") is False
                and part.get("source_scope") in (None, "") and part.get("tracking_number_complete") is True
                and parcel.get("tracking_number_complete") is True and _track(part.get("tracking_number")) == _track(parcel.get("tracking_number"))
                and _carrier(part.get("carrier")) and _carrier(part.get("carrier")) == _carrier(parcel.get("carrier"))]
    if not matching:
        return None
    current = [part for part in matching if _fresh(part)]
    candidates = current or matching
    chosen = max(candidates, key=lambda p: (clock(p.get("seen_at")) or datetime.min.replace(tzinfo=timezone.utc),
                                           p.get("status_raw") == "滞留中", str(p.get("account_id", ""))))
    stored, observed = arrival(chosen), clock(chosen.get("seen_at"))
    now = clock(as_of) if isinstance(as_of, str) else as_of
    now = now or datetime.now(timezone.utc)
    marker = chosen.get("_locker_clock") if isinstance(chosen.get("_locker_clock"), dict) else {}
    reset = clock(marker.get("reset_observed_at"))
    retained = [p for p in matching if _retained(p)]
    # A plain normal record from a second family account is not proof that the
    # old retention cleared. Only a fenced transition or later actual arrival
    # can supersede older sibling-account warnings for this physical parcel.
    overrides_old = bool(current and stored and observed and stored <= observed <= now
        and marker.get("clock_regressed") is not True
        and (reset or any(arrival(p) and stored > arrival(p) for p in retained))
        and all(clock(p.get("seen_at")) and clock(p["seen_at"]) < (reset or observed) for p in retained))
    if retained and not overrides_old:
        chosen = max(retained, key=lambda p: clock(p.get("seen_at")) or datetime.min.replace(tzinfo=timezone.utc))
        stored, observed = arrival(chosen), clock(chosen.get("seen_at"))
        marker = chosen.get("_locker_clock") if isinstance(chosen.get("_locker_clock"), dict) else {}
        reset = clock(marker.get("reset_observed_at"))
    future_observation = observed is not None and observed > now
    stale = not _fresh(chosen) or future_observation
    result = {"kind": "unavailable", "basis": "stale", "stored_at": _iso(stored), "deadline_at": "",
              "reset_observed_at": _iso(reset), "observed_at": _iso(observed), "reference_hours": REFERENCE_HOURS,
              "stale": stale, "label": "计时待同步", "message": "尚未取得可用的丰巢入柜时间。"}
    if stale:
        if future_observation:
            result.update(label="系统时间待校准", message="当前系统时间早于上次查询时间，暂不推进倒计时。")
        else:
            result["message"] = "显示上次入柜记录；当前查询未完成，计时待同步。"
        return result
    if _retained(chosen):
        result.update(kind="retained", basis="platform_retained", label="丰巢滞留中", message=("丰巢当前明确提示滞留，具体规则以丰巢为准。"
            if str(chosen.get("status_raw") or "").strip() == "滞留中" else "丰巢最近一次明确提示滞留；尚未取得完整恢复状态。"))
        return result
    if marker.get("clock_regressed") is True or stored is None or observed is None or stored > observed:
        return result
    start = reset or stored
    deadline = start + timedelta(hours=REFERENCE_HOURS)
    basis = "reset_observed_estimate" if reset else "stored_at_estimate"
    if deadline <= now:
        result.update(kind="awaiting_platform", basis="awaiting_platform",
                      label="计时待同步", message="平台未标滞留，18小时参考已到；请刷新同步，不代表已产生费用。")
        return result
    result.update(kind="estimated", basis=basis, deadline_at=_iso(deadline), label="重置后估算" if reset else "18小时参考",
                  message="按首次发现滞留解除的时间估算；这不是实际重置时刻或官方截止时间。" if reset else "按实际入柜时间估算，实际状态和规则以丰巢为准。")
    return result


def public_locker_timing(value):
    """Strict mobile allow-list; do not copy a source ledger or source IDs."""
    if (not isinstance(value, dict) or value.get("kind") not in {"estimated", "retained", "awaiting_platform", "unavailable"}
            or value.get("basis") not in {"stored_at_estimate", "reset_observed_estimate", "platform_retained", "awaiting_platform", "stale"}
            or type(value.get("reference_hours")) is not int or value.get("reference_hours") != REFERENCE_HOURS or type(value.get("stale")) is not bool):
        return None
    result = {key: value[key] for key in ("kind", "basis", "reference_hours", "stale")}
    for key in ("stored_at", "deadline_at", "reset_observed_at", "observed_at"):
        raw = value.get(key, "")
        if not isinstance(raw, str) or raw and clock(raw) is None:
            return None
        result[key] = _iso(raw) if raw else ""
    for key, limit in (("label", 80), ("message", 300)):
        raw = value.get(key)
        if not isinstance(raw, str) or len(raw) > limit:
            return None
        result[key] = raw
    pairs = {"estimated": {"stored_at_estimate", "reset_observed_estimate"},
             "retained": {"platform_retained"}, "awaiting_platform": {"awaiting_platform"},
             "unavailable": {"stale"}}
    if result["basis"] not in pairs[result["kind"]]:
        return None
    if result["kind"] == "estimated":
        stored, seen = clock(result["stored_at"]), clock(result["observed_at"])
        reset, deadline = clock(result["reset_observed_at"]), clock(result["deadline_at"])
        if (result["stale"] or stored is None or seen is None or stored > seen or deadline is None
                or result["basis"] == "reset_observed_estimate" and (reset is None or not stored <= reset <= seen)
                or result["basis"] == "stored_at_estimate" and result["reset_observed_at"]
                or deadline != (reset or stored) + timedelta(hours=REFERENCE_HOURS)):
            return None
    elif result["deadline_at"]:
        return None
    return result


def timely_locker_records(records, *, as_of):
    """Downgrade time-sensitive display fields on an independent public copy.

    Cache hits have already been JSON decoded by Store. This never changes
    cache bytes, source facts, query permissions, or a proven reset anchor.
    """
    now = clock(as_of)
    if now is None:
        return records
    for record in records:
        timer = record.get("locker_timing") if isinstance(record, dict) else None
        if not isinstance(timer, dict):
            continue
        observed = clock(timer.get("observed_at"))
        deadline = clock(timer.get("deadline_at"))
        if observed is not None and observed > now:
            timer.update(kind="unavailable", basis="stale", stale=True, deadline_at="", label="系统时间待校准",
                         message="当前系统时间早于上次查询时间，暂不推进倒计时。")
        elif timer.get("kind") == "estimated" and deadline is not None and deadline <= now:
            timer.update(kind="awaiting_platform", basis="awaiting_platform", deadline_at="", label="计时待同步",
                         message="平台未标滞留，18小时参考已到；请刷新同步，不代表已产生费用。")
    return records
