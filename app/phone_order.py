"""Shared family order. Phone membership and explicit parcel attribution only."""
from __future__ import annotations

import re
import unicodedata

MODES = {"manual", "name_asc", "phone_asc", "pending_desc"}
MAX_REVISION = 9007199254740991


class PhoneOrderError(ValueError):
    pass


class PhoneOrderConflict(PhoneOrderError):
    pass


def canonical_order(value, phone_ids):
    """Reconcile membership without losing a saved manual order."""
    value = value if isinstance(value, dict) else {}
    mode = value.get("mode")
    mode = mode if isinstance(mode, str) and mode in MODES else "manual"
    revision = value.get("revision")
    revision = revision if type(revision) is int and 0 <= revision < MAX_REVISION else 0
    saved = value.get("manual_ids")
    saved = saved if isinstance(saved, list) else []
    present, seen, ordered = set(phone_ids), set(), []
    for item in saved + list(phone_ids):
        if isinstance(item, str) and item in present and item not in seen:
            seen.add(item)
            ordered.append(item)
    return {"mode": mode, "revision": revision, "manual_ids": ordered}


def changed_order(current, mode, revision, phone_ids=None):
    if type(revision) is not int or revision != current["revision"]:
        raise PhoneOrderConflict("家人排序已在其他设备更新，或号码有新增，请重新打开排序后调整。")
    if not isinstance(mode, str) or mode not in MODES:
        raise PhoneOrderError("请选择有效的家人排序方式。")
    ids = current["manual_ids"]
    if phone_ids is not None:
        if mode != "manual":
            raise PhoneOrderError("自动排序不能同时修改自定义顺序。")
        if (not isinstance(phone_ids, list) or len(phone_ids) != len(ids)
                or any(not isinstance(v, str) or not 1 <= len(v) <= 80 for v in phone_ids)
                or len(set(phone_ids)) != len(phone_ids) or set(phone_ids) != set(ids)):
            raise PhoneOrderError("请提交全部家人号码的顺序，每个号码只能出现一次。")
        ids = list(phone_ids)
    if current["mode"] == mode and current["manual_ids"] == ids:
        return current
    if current["revision"] >= MAX_REVISION - 1:
        raise PhoneOrderError("排序版本达到上限，请联系维护。")
    return {"mode": mode, "revision": current["revision"] + 1, "manual_ids": list(ids)}


def _natural(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold().strip()
    return tuple((1, int(s)) if s.isascii() and s.isdigit() else (0, s)
                 for s in re.split(r"([0-9]+)", value))


def pending_counts(parcels):
    counts, seen = {}, set()
    for parcel in parcels:
        if (not isinstance(parcel, dict) or parcel.get("status") != "pending"
                or parcel.get("record_kind") == "order" or parcel.get("manual_collected") is True):
            continue
        identity = parcel.get("id")
        if not isinstance(identity, str) or not identity or identity in seen:
            continue
        seen.add(identity)
        recipients = parcel.get("recipient_phone_ids")
        if not isinstance(recipients, list):
            continue
        for phone_id in {v for v in recipients if isinstance(v, str)}:
            counts[phone_id] = counts.get(phone_id, 0) + 1
    return counts


def sort_phones(phones, configuration, parcels=()):
    """All clients consume this order; automatic ties use the manual order."""
    ranks = {value: i for i, value in enumerate(configuration["manual_ids"])}
    rank = lambda phone: (ranks.get(phone["id"], len(ranks)), phone["id"])
    mode = configuration["mode"]
    if mode == "name_asc":
        key = lambda phone: (_natural(phone.get("owner")), *rank(phone))
    elif mode == "phone_asc":
        key = lambda phone: (str(phone.get("phone", "")), *rank(phone))
    elif mode == "pending_desc":
        counts = pending_counts(parcels)
        key = lambda phone: (-counts.get(phone["id"], 0), *rank(phone))
    else:
        key = rank
    return sorted(phones, key=key)
