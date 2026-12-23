"""Read-only navigation categories; never evidence of delivery or withdrawal.

No age cutoff is used.  A paused cache remains searchable, and a still active
source keeps its parcel in the current view even if another source is paused.
"""
from __future__ import annotations

from typing import Any


KINDS = frozenset({"current", "history", "order", "none"})
_TEXT = {
    "current": ("正在跟进", "保留平台在途状态；查询时间和原始轨迹可在详情查看。"),
    "history": ("旧记录 · 来源已停查", "所有查询来源已停查，保留上次在途记录；这不表示已送达或已取走。"),
    "order": ("订单待物流", "目前只有下单记录，尚未取得真实运单和运输轨迹。"),
    "none": ("", ""),
}
_CREATE_EVENTS = frozenset({"商品已经下单", "商品已下单"})


def _dto(kind: str) -> dict[str, str]:
    label, reason = _TEXT[kind]
    return {"kind": kind, "label": label, "reason": reason}


def _empty(value: Any) -> bool:
    # Unknown, masked or placeholder waybills are not equivalent to no waybill.
    return value is None or isinstance(value, str) and not value.strip()


def _only_create(part: dict) -> bool:
    if (part.get("provider") != "cainiao" or part.get("status") != "in_transit"
            or part.get("status_raw") != "CREATE" or not _empty(part.get("tracking_number"))
            or not _empty(part.get("pickup_code")) or part.get("record_kind") == "order"):
        return False
    events = part.get("events")
    def order_event(event):
        if not isinstance(event, dict) or event.get("state_scope") not in (None, "") or event.get("stage") not in (None, ""):
            return False
        messages = [event[key] for key in ("text", "description", "desc", "context")
                    if key in event and event[key] not in (None, "")]
        return bool(messages and all(isinstance(message, str)
                    and message.strip() in _CREATE_EVENTS for message in messages))
    return bool(isinstance(events, list) and events and all(order_event(event) for event in events))


def build_logistics_display(parcel: dict, parts: list[dict]) -> dict[str, str]:
    """Classify only in-transit cards, without changing any stored/public state."""
    if (not isinstance(parcel, dict) or parcel.get("status") != "in_transit"
            or parcel.get("manual_collected") is True):
        return _dto("none")
    rows = parts if isinstance(parts, list) else []
    # Pending stock and any usable pickup instruction take precedence over
    # display cleanup.  Malformed input also keeps the conservative current view.
    action = parcel.get("pickup_action")
    if (not _empty(parcel.get("pickup_code")) or parcel.get("pickup_attention")
            or isinstance(action, dict) and action.get("kind") in {"ready", "code_missing", "review", "records_only"}
            or any(not isinstance(part, dict) or part.get("status") == "pending"
                   or not _empty(part.get("pickup_code")) for part in rows)):
        return _dto("current")
    # A provider's typed CREATE plus its original order-only event is the only
    # migration supported here.  Missing/invalid/masked waybill alone proves nothing.
    if (_empty(parcel.get("tracking_number")) and rows
            and all(_only_create(part) for part in rows)):
        return _dto("order")
    if (parcel.get("query_suspended") is True and rows
            and all(part.get("query_suspended") is True for part in rows)):
        return _dto("history")
    return _dto("current")


def public_logistics_display(value: Any, status: Any) -> dict[str, str] | None:
    """Export fixed short text only; never copy arbitrary upstream payload keys."""
    if (not isinstance(value, dict) or not isinstance(value.get("kind"), str)
            or value["kind"] not in KINDS
            or not isinstance(value.get("label"), str) or len(value["label"]) > 80
            or not isinstance(value.get("reason"), str) or len(value["reason"]) > 240):
        return None
    kind = value["kind"]
    if status != "in_transit":
        return _dto("none")
    if kind == "none":
        return None
    return _dto(kind)
