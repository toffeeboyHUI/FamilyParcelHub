"""User-confirmed place names; no package identity or upstream mutations."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone


class PlaceAliasError(ValueError):
    def __init__(self, kind, message):
        self.kind, self.message = kind, message
        super().__init__(message)


def _name(value, limit=512):
    if (not isinstance(value, str) or not value.strip() or len(value.strip()) > limit
            or any(unicodedata.category(char) == "Cc" for char in value)):
        raise PlaceAliasError("invalid", "地点名称不能为空、过长或包含控制字符。")
    return value.strip()


def place_key(value):
    """The same explicit spelling only, never addresses/codes/phone suffixes."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value.strip())).casefold()


def _body(value):
    if not isinstance(value, dict) or set(value) != {"display_name", "aliases"}:
        raise PlaceAliasError("invalid", "请提供统一地点名称和需要归一的原名。")
    display = _name(value["display_name"], 120)
    if not isinstance(value["aliases"], list) or not 1 <= len(value["aliases"]) <= 30:
        raise PlaceAliasError("invalid", "请勾选 1 至 30 个地点原名。")
    aliases, seen = [], set()
    for entry in value["aliases"]:
        name = _name(entry)
        key = place_key(name)
        if key not in seen:
            seen.add(key)
            aliases.append(name)
    return {"display_name": display, "aliases": sorted(aliases, key=lambda name: (place_key(name), name))}


def validate_group(body, existing=(), group_id=""):
    """Call while holding the store's write lock/transaction."""
    result = _body(body)
    if not isinstance(existing, (list, tuple)) or len(existing) > 100:
        raise PlaceAliasError("invalid", "地点设置数量超出允许范围。")
    if group_id and (not isinstance(group_id, str) or not re.fullmatch(r"[a-f0-9]{32}", group_id)):
        raise PlaceAliasError("invalid", "地点设置标识无效。")
    if not group_id and len(existing) >= 100:
        raise PlaceAliasError("invalid", "最多保存 100 组手工地点设置。")
    reserved = {place_key(result["display_name"]), *(place_key(name) for name in result["aliases"])}
    for group in existing:
        if not isinstance(group, dict):
            raise PlaceAliasError("invalid", "已保存的地点设置需要核对。")
        if group_id and group.get("id") == group_id:
            continue
        saved = _body({"display_name": group.get("display_name"), "aliases": group.get("aliases")})
        other = {place_key(saved["display_name"]), *(place_key(name) for name in saved["aliases"])}
        if reserved & other:
            raise PlaceAliasError("conflict", "该地点名称已属于另一组，请先编辑或撤销原来的设置。")
    return result


def validate_groups(groups):
    if not isinstance(groups, (list, tuple)) or len(groups) > 100:
        raise PlaceAliasError("invalid", "地点设置格式无效。")
    result, identities = [], set()
    for group in groups:
        if (not isinstance(group, dict) or not isinstance(group.get("id"), str)
                or not re.fullmatch(r"[a-f0-9]{32}", group["id"]) or group["id"] in identities):
            raise PlaceAliasError("invalid", "地点设置标识无效或重复。")
        body = validate_group({"display_name": group.get("display_name"), "aliases": group.get("aliases")}, result)
        result.append({"id": group["id"], **body})
        identities.add(group["id"])
    return result


def _event_time(value):
    text = str(value or "").strip()
    try:
        if re.fullmatch(r"\d{10}|\d{13}", text):
            stamp = datetime.fromtimestamp(int(text) / (1000 if len(text) == 13 else 1), timezone.utc)
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?", text):
            stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone(timedelta(hours=8)))
        else:
            return None
        return stamp if 2000 <= stamp.year <= 2100 else None
    except (ValueError, OverflowError, OSError):
        return None


def current_pickup(parcel, now=None):
    if (not isinstance(parcel, dict) or parcel.get("status") != "pending"
            or parcel.get("manual_collected") or parcel.get("absent") or parcel.get("record_kind") == "order"):
        return False
    events = [event for event in parcel.get("events", []) if isinstance(event, dict)
              and isinstance(event.get("text"), str) and event["text"].strip()] if isinstance(parcel.get("events"), list) else []
    times = [_event_time(event.get("time")) for event in events]
    if not times or any(stamp is None for stamp in times):
        return True  # Never hide an undated/relative latest pickup as historical.
    current = now if isinstance(now, datetime) else datetime.now(timezone.utc) if now is None else _event_time(now)
    if current is None:
        return True
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone(timedelta(hours=8)))
    return (current - max(times)).total_seconds() <= 30 * 86400


def original_place_names(parcel):
    """Only actual stored source fields, never derived alias/display values."""
    values = [parcel.get("location")]
    for source in parcel.get("pickup_code_sources", []) if isinstance(parcel.get("pickup_code_sources"), list) else []:
        if isinstance(source, dict):
            values.append(source.get("location"))
    result = []
    for value in values:
        try:
            name = _name(value)
        except PlaceAliasError:
            continue
        if name not in result:
            result.append(name)
    return result


def place_catalog(parcels, groups=(), now=None):
    saved = validate_groups(groups)
    owners = {place_key(name): group["id"] for group in saved
              for name in [group["display_name"], *group["aliases"]]}
    catalog = {}
    for index, parcel in enumerate(parcels):
        if not isinstance(parcel, dict) or parcel.get("record_kind") == "order":
            continue
        identity = parcel["id"] if isinstance(parcel.get("id"), str) and parcel["id"] else ("row", index)
        for name in original_place_names(parcel):
            entry = catalog.setdefault(name, {"name": name, "current": set(), "all": set(), "providers": set()})
            entry["all"].add(identity)
            if current_pickup(parcel, now):
                entry["current"].add(identity)
            for source in parcel.get("pickup_code_sources", []) if isinstance(parcel.get("pickup_code_sources"), list) else []:
                if (isinstance(source, dict) and source.get("location") == name
                        and isinstance(source.get("provider"), str) and 0 < len(source["provider"]) <= 40):
                    entry["providers"].add(source["provider"])
    for group in saved:
        for name in group["aliases"]:
            catalog.setdefault(name, {"name": name, "current": set(), "all": set(), "providers": set()})
    return [{"name": name, "current_count": len(entry["current"]), "total_count": len(entry["all"]),
             "providers": sorted(entry["providers"]), "group_id": owners.get(place_key(name), "")}
            for name, entry in sorted(catalog.items(), key=lambda item: (place_key(item[0]), item[0]))]
