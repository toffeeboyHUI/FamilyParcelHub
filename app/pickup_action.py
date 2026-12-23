"""Read-only pickup actions, separate from carrier and personal receipt state.

Only private, already grouped source parts can establish current stock.  The
result is a small public DTO; it does not change parcels, dates or history.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any

from .account_health import _query_time
from .providers.pinduoduo import transport_event_status, transport_state_event


KINDS = frozenset({"ready", "code_missing", "review", "records_only", "none"})
_RISK_FLAGS = ("status_conflict", "pickup_code_conflict", "carrier_conflict", "owner_conflict",
               "manual_override_needs_review", "trace_lifecycle_conflict")
_NO_CODE = frozenset({"needsms", "need_sms", "null", "none", "unknown", "undefined", "--",
                      "暂无", "无", "待获取", "0", "-1", "true", "false"})
_NOT_TRACK = frozenset({"UNKNOWN", "NONE", "NULL", "UNDEFINED", "NO_WAYBILL", "NO-WAYBILL", "NEEDSMS"})
_ABSOLUTE_EVENT_TIME = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\Z")
_WAITING = re.compile(r"待取件|待领取|待自提|等待(?:本人)?(?:领取|取件)|已入柜|已存放|已暂存|暂存至|丰巢入柜|请(?:及时|尽快)(?:领取|取件)")
_FUTURE_WAITING = re.compile(r"(?:未|尚未|没有|非|即将|准备|预计).{0,8}(?:入柜|存放|暂存|待取)")
_CANCELLED_WAITING = re.compile(
    r"(?:取消|撤销|终止)(?:本次|此次|本件|本单|该件|该包裹|此包裹|本包裹)?(?:取件|领取|自提)"
    r"|(?:取件|领取|自提)(?:信息|通知|资格|安排|服务|码)?\s*(?:已经|已)?(?:被)?(?:取消|撤销|作废|失效|终止)"
    r"|请(?:勿|不要|别)(?:前往|到店|到站)?(?:取件|领取|自提)")


def _action(kind: str, label: str, reason: str) -> dict[str, str]:
    return {"kind": kind, "label": label, "reason": reason}


def _code(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return (value if value and len(value) <= 128 and value.lower() not in _NO_CODE
            and not re.search(r"[\x00-\x1f\x7f]|https?://", value, re.I) else "")


def _identifier(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 512


def _tracking(value: Any) -> str:
    value = "".join(value.upper().split()) if isinstance(value, str) else ""
    return value if re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{4,79}", value) and value not in _NOT_TRACK else ""


def _same_entity(parcel: dict, part: Any) -> bool:
    if (not isinstance(part, dict) or not _identifier(parcel.get("id"))
            or part.get("id") != parcel["id"] or not _identifier(part.get("account_id"))
            or not _identifier(part.get("source_id")) or parcel.get("tracking_number_complete") is not True
            or part.get("tracking_number_complete") is not True or part.get("carrier_conflict") not in (None, False)):
        return False
    track = _tracking(parcel.get("tracking_number"))
    if not track or _tracking(part.get("tracking_number")) != track:
        return False
    left, right = parcel.get("carrier"), part.get("carrier")
    if not isinstance(left, str) or not isinstance(right, str) or left != right:
        return False
    return True


def _fresh_pending(part: dict) -> bool:
    seen, succeeded = _query_time(part.get("seen_at")), _query_time(part.get("last_success"))
    return bool(part.get("status") == "pending" and part.get("absent") is False
        and part.get("query_suspended") is False and part.get("_pickup_auth_current") is True
        and part.get("account_status") in ("ready", "partial")
        and seen is not None and seen == succeeded)


def _native_pending(part: dict) -> bool:
    if not _fresh_pending(part):
        return False
    if part.get("provider") == "fengchao":
        # FC pending parts originate from queryWaitPick; its history adapter
        # uses collected.  A returned member is positive evidence even if
        # another history page made the overall response partial.
        return part.get("source_scope") in (None, "")
    return bool(part.get("provider") == "pdd" and part.get("_current_inventory") is True
        and part.get("source_scope") == "assistant_pickup" and part.get("source_scope_enabled") is True
        and part.get("source_scope_status") == "ready" and part.get("account_status") == "ready"
        and part["source_id"].startswith("assistant_pickup:"))


def _physical_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not _ABSOLUTE_EVENT_TIME.fullmatch(value):
        return None
    try:
        date = datetime.fromisoformat(value.replace("/", "-").replace("Z", "+00:00"))
        return (date.replace(tzinfo=timezone(timedelta(hours=8))) if date.tzinfo is None else date) if 2000 <= date.year <= 2100 else None
    except ValueError:
        return None


def _recent_cainiao_station_event(part: dict, event_time: datetime | None) -> bool:
    if (event_time is None or part.get("provider") != "cainiao"
            or part.get("source_scope") not in (None, "") or not _fresh_pending(part)):
        return False
    observed = _query_time(part.get("seen_at"))
    # The seven-day window limits attention for an ambiguous recent delivery.
    # It never changes any parcel's transport status or confirmed pickup code.
    return observed is not None and timedelta(0) <= observed - event_time <= timedelta(days=7)


def _recent_cainiao_receipt(parcel: dict, parts: list[dict]) -> bool:
    verification = parcel.get("pickup_verification")
    if not _receipt_record(parcel) or verification["label"] != "已投递 · 取走待核实":
        return False
    arrived = _physical_time(verification.get("event_time"))
    for part in parts:
        if not _recent_cainiao_station_event(part, arrived):
            continue
        latest = transport_state_event(part.get("events"))
        if (latest and latest["status"] == "pending" and _physical_time(latest["time"]) == arrived
                and not _FUTURE_WAITING.search(latest["text"])
                and not _CANCELLED_WAITING.search(latest["text"])
                and re.search(r"已投递.{0,90}凭(?:取件码|提货码).{0,80}(?:领取|取件(?!码))", latest["text"])):
            return True
    return False


def _event_text(event: dict) -> str:
    for key in ("text", "info", "description", "desc", "context"):
        if isinstance(event.get(key), str) and event[key].strip():
            return event[key].strip()
    return ""


def _explicit_waiting_time(part: dict) -> datetime | None:
    latest = transport_state_event(part.get("events"))
    if not latest or latest["status"] != "pending":
        return None
    occurred = _physical_time(latest["time"])
    if occurred is None:
        return None
    if _FUTURE_WAITING.search(latest["text"]) or _CANCELLED_WAITING.search(latest["text"]):
        return None
    if _WAITING.search(latest["text"]):
        return occurred
    # A real source label counts; a cached derived display label never does.
    for event in part.get("events") or []:
        if (not isinstance(event, dict) or event.get("state_scope") == "unmatched_lifecycle"
                or _physical_time(event.get("time") or event.get("at")) != occurred
                or _event_text(event) != latest["text"] or transport_event_status(event) != "pending"):
            continue
        labels = ([event.get("stage")] if event.get("stage_origin") == "source" else [])
        labels += [stage.get("stage") for stage in event.get("stages", [])
                   if isinstance(stage, dict) and stage.get("origin") == "source"] if isinstance(event.get("stages"), list) else []
        if any(isinstance(label, str) and label.strip() in {"待取件", "待领取", "已入柜"} for label in labels):
            return occurred
    return None


def _explicit_waiting(part: dict) -> bool:
    return _explicit_waiting_time(part) is not None


def _receipt_record(parcel: dict) -> bool:
    value = parcel.get("pickup_verification")
    return bool(isinstance(value, dict) and value.get("kind") == "receipt_uncertain"
        and isinstance(value.get("label"), str) and 0 < len(value["label"]) <= 120
        and isinstance(value.get("message"), str) and 0 < len(value["message"]) <= 1600)


def _unverified_native_stock(part: dict) -> bool:
    return bool(part.get("status") == "pending" and part.get("absent") is False
                and (part.get("provider") == "fengchao" or part.get("source_scope") == "assistant_pickup"))


def _retired_code_provenance(code: str, parts: list[dict]) -> bool:
    coded = [part for part in parts if _code(part.get("pickup_code"))]
    return bool(coded and any(_code(part.get("pickup_code")) == code for part in coded)
                and all(part.get("query_suspended") is True and part.get("account_status") == "paused"
                        for part in coded)
                and not any(_fresh_pending(part) and _explicit_waiting(part) for part in parts))


def build_pickup_action(parcel: Any, parts: Any) -> dict[str, str]:
    """Return one controlled action class without mutating any supplied data.

    ``parts`` must be the same physical group's private Storage dictionaries.
    Storage attaches ``_pickup_auth_current`` from its account/version SQL row
    after normalization; this flag must never be copied from cached payloads.
    ``_current_inventory`` remains the existing independently fenced PDD proof.
    """
    if not isinstance(parcel, dict) or parcel.get("record_kind") == "order":
        return _action("none", "暂无取件信息", "请在物流记录查看订单或运输进度。")
    if any(parcel.get(flag) not in (None, False) for flag in _RISK_FLAGS):
        return _action("review", "状态需核对", "不同来源或关联状态存在冲突，请查看详情。")
    if type(parcel.get("manual_collected", False)) is not bool:
        return _action("review", "状态需核对", "取件状态需要核对，原记录已保留。")
    matching = [part for part in parts if _same_entity(parcel, part)] if isinstance(parts, (list, tuple)) else []
    native = [part for part in matching if _native_pending(part)]
    if parcel.get("status") == "collected" or parcel.get("manual_collected") is True:
        if native:
            return _action("review", "状态需核对", "取走记录与平台待取信息不一致，请查看详情。")
        return _action("none", "已取或已送达", "已保留签收或取走记录，不计入当前待取。")
    code = _code(parcel.get("pickup_code"))
    if parcel.get("status") != "pending":
        if native or code:
            return _action("review", "状态需核对", "物流状态与取件信息不一致，请查看详情。")
        return _action("none", "无需取件操作", "请在物流记录查看当前进度。")
    if parcel.get("absent") is True:
        if matching and all(part.get("absent") is True for part in matching):
            return _action("records_only", "收件记录", "已从清单移除的收件记录，原取件码与物流记录已保留。")
        return _action("review", "状态需核对", "当前待取信息尚未核实，原记录已保留。")
    if parcel.get("absent") is not False or not matching:
        return _action("review", "状态需核对", "当前待取信息尚未核实，原记录已保留。")
    cainiao = []
    if parcel.get("pickup_verification") is None:
        for part in matching:
            if (part.get("provider") == "cainiao" and part.get("source_scope") in (None, "")
                    and _fresh_pending(part) and (occurred := _explicit_waiting_time(part)) is not None):
                cainiao.append((part, occurred))
    if code and (any(_code(part.get("pickup_code")) == code for part in native)
                 or any(_code(part.get("pickup_code")) == code for part, _ in cainiao)):
        return _action("ready", "待取件", "平台明确显示待取，已提供当前取件码。")
    if native:
        if code or any(_code(part.get("pickup_code")) for part in native):
            return _action("review", "取件码需核对", "平台取件码与当前展示不一致，请查看来源。")
        return _action("code_missing", "暂无取件码", "平台明确显示待取，当前尚未提供取件码。")
    if not code and any(
            not _code(part.get("pickup_code")) and part.get("location")
            and _recent_cainiao_station_event(part, occurred)
            for part, occurred in cainiao):
        return _action("code_missing", "菜鸟待取 · 缺码", "菜鸟明确显示到站待取，但本轮未提供可用取件码。请到菜鸟 App 查看。")
    known_stock = any(_unverified_native_stock(part) for part in matching)
    if (code and not known_stock and _receipt_record(parcel)
            and _retired_code_provenance(code, matching)):
        # Deliberately retired shopping sources keep their history and old
        # codes. They are not fresh stock; failed active/native sources never
        # receive this exception merely because their request did not work.
        return _action("records_only", "收件记录", "只有代收、投递或历史清单记录，不计入当前待取。")
    if code:
        return _action("review", "取件信息需核对", "保留上次取件码，当前待取状态尚未核实。")
    if known_stock or any(_fresh_pending(part) and _explicit_waiting(part) for part in matching):
        return _action("review", "取件信息需核对", "待取信息需要重新核实，原记录已保留。")
    if _recent_cainiao_receipt(parcel, matching):
        return _action("review", "菜鸟近期到站 · 待核对",
                       "菜鸟返回近期驿站投递记录，暂未提供可用取件码，也未确认领取。请在菜鸟 App 核对。")
    if _receipt_record(parcel):
        return _action("records_only", "收件记录", "只有代收、投递或历史清单记录，不计入当前待取。")
    return _action("review", "取件信息需核对", "当前没有明确待取证据，请查看详情。")
