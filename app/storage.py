import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .providers.base import SyncResult
from .login_identity import normalize_identity, present_login_identity
from .phone_order import canonical_order, changed_order, sort_phones
from .place_aliases import PlaceAliasError, validate_group, validate_groups
from .account_health import AUTH_FAILURE_KINDS, VERIFICATION_FAILURE_KINDS, legacy_login_evidence
from .query_source_plan import read_query_source_plan
from .pickup_action import build_pickup_action, _native_pending
from .logistics_display import build_logistics_display
from .locker_timing import (MARKER as LOCKER_MARKER, observe_locker_clock, validated_observation, build_locker_timing, clock as locker_clock, timely_locker_records, arrival as locker_arrival)
from .providers.fengchao import FengchaoParcel
from .source_scopes import (ASSISTANT_SCOPES, SOURCE_SCOPES, INVENTORY_MARKER, INVENTORY_BASIS, effective_scope_state,
    inventory_observations, inventory_observation_is_current, inventory_observation_matches_source,
    inventory_observation_was_removed,
    pickup_text_conflict_observations, inventory_observation_is_text_conflict,
    pickup_text_terminal, normalize_assistant_pickup_code,
    query_scope_summary, validate_active_scopes, validate_source_scope)
from .providers.pinduoduo import pickup_location, transport_completion_event, transport_completion_kind, transport_event_status, transport_lifecycle_conflict, transport_movement_conflict, transport_stage, transport_state_event, transport_status


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def mask_phone(value):
    value = str(value or "")
    return value[:3] + "••••" + value[-4:] if len(value) >= 7 else value


def exact_phone(value):
    """Complete numbers only; never infer identity from a mask or last digits."""
    text = str(value or "").strip()
    if re.fullmatch(r"\+861[0-9]{10}", text):
        text = text[3:]
    return text if re.fullmatch(r"1[0-9]{10}", text) else ""


def _complete_tracking(value):
    track = "".join(str(value or "").upper().split())
    return track if (re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{4,79}", track) and track not in {
        "UNKNOWN", "NONE", "NULL", "UNDEFINED", "NO_WAYBILL", "NO-WAYBILL", "NEEDSMS"}) else ""


def _trace_carrier_key(value):
    value = str(value or "").strip().lower()
    aliases = {"zto": "中通", "zhongtong": "中通", "中通快递": "中通", "中通速递": "中通",
               "sto": "申通", "shentong": "申通", "申通快递": "申通",
               "sf": "顺丰", "shunfeng": "顺丰", "顺丰快递": "顺丰", "顺丰速运": "顺丰",
               "jd": "京东", "jdl": "京东", "jingdong": "京东", "京东快递": "京东", "京东物流": "京东",
               "yt": "圆通", "yuantong": "圆通", "圆通快递": "圆通", "圆通速递": "圆通",
               "yunda": "韵达", "韵达快递": "韵达", "jt": "极兔", "j&t": "极兔", "jtexpress": "极兔",
               "极兔快递": "极兔", "极兔速递": "极兔"}
    return "" if value in {"", "未知", "未知快递", "其他", "其它", "其他快递", "其它快递", "承运商待确认",
                           "待确认", "暂无", "unknown", "other", "none", "null"} else aliases.get(value, value)


def _supplement_events(events):
    """Retain only validated trace fields, never arbitrary response material."""
    if not isinstance(events, list) or not events or len(events) > 2000:
        raise ValueError("Invalid supplemental trace events")
    result, seen = [], set()
    for event in events:
        if (not isinstance(event, dict) or not isinstance(event.get("text"), str)
                or not event["text"].strip() or len(event["text"]) > 4000
                or not isinstance(event.get("time"), str) or not event["time"].strip()
                or len(event["time"]) > 120):
            raise ValueError("Invalid supplemental trace events")
        item = {"time": event["time"].strip(), "text": event["text"].strip()}
        identity = (item["time"], item["text"])
        if identity not in seen:
            result.append(item)
            seen.add(identity)
    return result


def _supplement_matches(row, parcel, anchors, accounts, carrier_choices):
    """An extra trace belongs to one existing physical projection, not coverage."""
    if (not parcel or row["parcel_id"] != parcel["id"] or not row["carrier"]
            or not parcel.get("tracking_number_complete") or parcel.get("carrier_conflict")
            or _complete_tracking(row["tracking_number"]) != parcel["tracking_number"]
            or row["tracking_number"] != parcel["tracking_number"]
            or row["carrier"] != parcel["carrier"] or carrier_choices != {row["carrier"]}):
        return False
    query = accounts.get(row["query_account_id"])
    if not query or query["provider"] != "cainiao":
        return False
    identity = (row["anchor_account_id"], row["anchor_source_id"])
    anchor = anchors.get(identity)
    return bool(anchor and not anchor["superseded"] and identity in {
        (source["account_id"], source["source_id"]) for source in parcel.get("sources", [])})


def record_kind(provider, payload):
    """A known waybill stays a parcel even without detailed logistics events.

    Old JD payloads predate record_kind and may contain only order information.
    CN/FC records without waybills remain parcel records as before.
    """
    if str(payload.get("tracking_number") or "").strip():
        return "parcel"
    if provider == "jd" or payload.get("record_kind") == "order":
        return "order"
    return "parcel"


def jd_order_id(payload, source_id):
    explicit = payload.get("order_id")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    # These are precisely the source-id formats emitted by the older JD
    # adapter. Do not infer relationships from titles, phones or waybills.
    match = re.fullmatch(r"([0-9]{1,40})(?::package:.+)?", str(source_id))
    return match.group(1) if match else ""


def parcel_event_timestamp(value):
    """Comparable event time; platform timestamps without a zone use China time.

    A sync's seen_at reports observation time and cannot prove when pickup
    happened. Invalid/placeholder event timestamps supply no extra evidence.
    """
    if isinstance(value, bool) or value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    try:
        if text.isdigit():
            stamp = int(text)
            if stamp >= 1_000_000_000_000:
                stamp /= 1000
            event = datetime.fromtimestamp(stamp, tz=timezone.utc)
        else:
            event = datetime.fromisoformat(text.replace("Z", "+00:00").replace("/", "-"))
            if event.tzinfo is None:
                event = event.replace(tzinfo=timezone(timedelta(hours=8)))
        return event.timestamp() if 2000 <= event.year <= 2100 else 0.0
    except (ValueError, OverflowError, OSError):
        return 0.0


def merge_source_events(parts, field="events"):
    """Merge real source events, newest valid event first, without sync times."""
    merged = {}
    # Invalid/missing event dates retain a stable source/event order independent
    # of polling order. Parsed equivalent timestamps deduplicate across formats.
    ordered = sorted(parts, key=lambda p: (p["provider"], p["account_id"], p["source_id"]))
    for part in ordered:
        events = part.get(field)
        if not isinstance(events, list):
            continue
        source = {"provider": part["provider"], "label": part["account_label"]}
        for event in events:
            if not isinstance(event, dict):
                continue
            text = next((event[key].strip() for key in ("text", "description", "desc", "context")
                         if isinstance(event.get(key), str) and event[key].strip()), "")
            if not text:
                continue
            raw_time = next((event[key] for key in ("time", "at")
                             if event.get(key) is not None and event.get(key) != ""), "")
            time_text = str(raw_time).strip() if isinstance(raw_time, (str, int, float)) and not isinstance(raw_time, bool) else ""
            timestamp = parcel_event_timestamp(time_text)
            key = (("parsed", timestamp) if timestamp else ("raw", time_text), text)
            if key not in merged:
                merged[key] = {"time": time_text, "text": text, "sources": [],
                               "_timestamp": timestamp, "_order": len(merged),
                               "_excluded_lifecycle": event.get("state_scope") == "unmatched_lifecycle",
                               "_courier_collection": event.get("state_scope") == "courier_collection"}
            elif event.get("state_scope") != "unmatched_lifecycle":
                merged[key]["_excluded_lifecycle"] = False
            if event.get("state_scope") == "courier_collection":
                merged[key]["_courier_collection"] = True
            if source not in merged[key]["sources"]:
                merged[key]["sources"].append(source)
            stages = list(event.get("stages") or []) if isinstance(event.get("stages"), list) else []
            if isinstance(event.get("stage"), str) and event.get("stage_origin") in ("source", "derived"):
                stages.append({"stage": event["stage"], "origin": event["stage_origin"]})
            for stage in stages:
                if not isinstance(stage, dict) or not isinstance(stage.get("stage"), str) or not stage["stage"].strip() or len(stage["stage"]) > 40 or stage.get("origin") not in ("source", "derived"):
                    continue
                evidence = {"stage": stage["stage"].strip(), "origin": stage["origin"],
                            "provider": stage.get("provider") or source["provider"], "label": stage.get("label") or source["label"]}
                values = merged[key].setdefault("stages", [])
                if evidence not in values:
                    values.append(evidence)
    values = sorted(merged.values(), key=lambda e: (
        not bool(e["_timestamp"]), -e["_timestamp"], e["_order"]))
    result = []
    for event in values:
        item = {"time": event["time"], "text": event["text"], "sources": event["sources"]}
        if event["_excluded_lifecycle"]:
            item["state_scope"] = "unmatched_lifecycle"
        elif event["_courier_collection"]:
            item["state_scope"] = "courier_collection"
        if event.get("stages"):
            item["stages"] = event["stages"]
            primary = next((stage for stage in event["stages"] if stage["origin"] == "source"), event["stages"][0])
            item.update(stage=primary["stage"], stage_origin=primary["origin"])
        result.append(item)
    return result


def pickup_verification(parcel):
    """A display-only receipt ambiguity, never evidence of personal pickup.

    Consider the final merged real timeline, including any valid supplemental
    trace. An undated node or conflicting source prevents choosing a latest
    receipt; observation/query timestamps never fill that gap.
    """
    if (not isinstance(parcel, dict) or parcel.get("record_kind") == "order"
            or parcel.get("status") != "pending" or parcel.get("manual_collected") or parcel.get("absent")
            or any(parcel.get(flag) for flag in ("status_conflict", "carrier_conflict", "owner_conflict",
                                                "pickup_code_conflict", "manual_override_needs_review"))):
        return None
    sources = parcel.get("sources")
    if not isinstance(sources, list):
        return None
    if any(isinstance(source, dict) and source.get("provider") == "fengchao"
           and not source.get("absent") and source.get("status") == "pending" for source in sources):
        return None
    events = parcel.get("events")
    if not isinstance(events, list) or not events:
        return None
    dated = []
    for event in events:
        if not isinstance(event, dict):
            return None
        if event.get("state_scope") == "unmatched_lifecycle":
            continue
        text = event.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        value = event.get("time")
        # Require an actual complete date and clock. Date-only, relative or
        # malformed nodes cannot prove that an older receipt is still latest.
        if (not isinstance(value, str)
                or not re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$", value.strip())
                or not (stamp := parcel_event_timestamp(value))):
            return None
        dated.append((stamp, event, text.strip()))
    if not dated:
        return None
    latest_time = max(stamp for stamp, _, _ in dated)
    latest = [(event, text) for stamp, event, text in dated if stamp == latest_time]
    labels = set()
    for event, text in latest:
        if (transport_status(text) != "pending"
                or re.search(r"待取件|待自提|等待领取|等待取件|请(?:尽快)?(?:领取|取件)|已取件|已取出|已取走|已领取|本人签收|正在派送|派送中|运输中|配送中|已离开|正发往|即将|准备", text)
                or re.search(r"(?:未|尚未|没有|非).{0,5}签收|签收(?:失败|未成功|不成功)|(?:非|不是|并非|未由).{0,8}(?:代收|驿站|前台|门卫|自提柜|快递柜|柜机)", text)):
            return None
        stages = list(event.get("stages") or []) if isinstance(event.get("stages"), list) else []
        if event.get("stage_origin") == "source":
            stages.append({"stage": event.get("stage"), "origin": "source"})
        if any(isinstance(stage, dict) and stage.get("origin") == "source" and stage.get("stage") in {
            "已取件", "已领取", "已取走", "本人签收", "运输中", "派件中", "派送中", "配送中", "已揽收", "待取件"
        } for stage in stages):
            return None
        cabinet = bool(re.search(r"自提柜|快递柜|柜机|丰巢(?:智能)?柜", text))
        proxy = cabinet or bool(re.search(r"代收点|驿站|服务站|自提点|门卫|前台|保安", text))
        delivered_for_collection = (proxy and "已投递" in text
                                    and re.search(r"凭(?:取件码|提货码).{0,80}(?:领取|取件(?!码))", text))
        proxy_receipt = proxy and bool(re.search(r"已签收|签收成功|代收签收|签收人|已由.{0,20}签收", text))
        if delivered_for_collection:
            labels.add("已投递 · 取走待核实")
        elif proxy_receipt:
            labels.add("柜机代收 · 取走待核实" if cabinet else "代收签收 · 取走待核实")
        else:
            return None
    if len(labels) != 1:
        return None
    return {"kind": "receipt_uncertain", "label": next(iter(labels)),
            "message": "平台已记录代收或投递，尚无明确本人取走记录；请核对，确认后可标记已取。",
            "event_time": latest[0][0]["time"]}


def _pdd_event_text(event):
    return next((event[key].strip() for key in ("text", "description", "desc", "context")
                 if isinstance(event, dict) and isinstance(event.get(key), str) and event[key].strip()), "")


def _pdd_business_only(text):
    business = any(term in text for term in ("交易成功", "已收货", "确认收货", "订单完成", "订单已完成", "订单关闭"))
    physical = re.search(r"已签收|本人签收|已取件|已取出|已领取|已取走|已揽收|运输中|派送中|配送中|已入柜|待取件", text)
    return business and not physical


def _empty_transport_placeholder(payload):
    """Only an empty/explicitly unavailable list row lacks physical evidence.

    Unknown does not itself mean empty: unrecognized transport text, a pickup
    code, and an explicit station state must keep the normal conflict rules.
    """
    if payload.get("status") != "unknown" or payload.get("pickup_code"):
        return False
    raw = str(payload.get("status_raw") or "")
    if raw.upper() == "AGENT_SIGN" or transport_status(raw) != "unknown":
        return False
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            return False
        if event.get("state_scope") == "unmatched_lifecycle":
            continue
        if transport_event_status(event) != "unknown":
            return False
        text = _pdd_event_text(event)
        if text and not _pdd_business_only(text) and not re.fullmatch(
                r"(?:[^:：]{1,16}[：:]\s*)?(?:暂无物流(?:信息|数据)?|暂未获取物流信息|暂未查询到物流信息|未查询到物流信息)[。.!！]?", text):
            return False
    return True


def _pdd_collected_evidence(payload):
    """Do not protect legacy order-completion guesses as physical collection."""
    if transport_completion_event(payload.get("events")) or transport_lifecycle_conflict(payload.get("events")):
        return True
    text = str(payload.get("status_raw") or "")
    explicit = re.search(r"已取件|已领取|已取出|已取走|已.{0,12}取[出走].{0,5}签收|本人签收|本人.{0,3}已签收|客户已签收", text)
    return bool(parcel_event_timestamp(payload.get("collected_at")) and explicit and transport_status(text) == "collected")


def _pdd_transport_projection(payload):
    """Correct old code-dominated status from real transport, without DB writes."""
    payload = {key: value for key, value in payload.items() if key != "trace_lifecycle_conflict"}
    if (payload.get("record_kind") == "order" or payload.get("status") == "exception"
            or not str(payload.get("tracking_number") or "").strip()
            or payload.get("tracking_number") == payload.get("order_id")):
        return payload
    if isinstance(payload.get("events"), list):
        def projected_event(event):
            if not isinstance(event, dict):
                return event
            item = dict(event)
            if item.get("stage_origin") == "derived":
                item.pop("stage", None)
                item.pop("stage_origin", None)
            # Cached display guesses are not source evidence. Keep original
            # carrier labels, then recompute this version's text-derived label.
            if isinstance(item.get("stages"), list):
                item["stages"] = [s for s in item["stages"] if isinstance(s, dict) and s.get("origin") == "source"]
            return {**item, **transport_stage(item)}
        payload = {**payload, "events": [projected_event(event) for event in payload["events"]]}
    # A same-order waybill can acquire unrelated activity months after an
    # explicit recipient withdrawal. Keep its actual completion and history;
    # a later carrier episode cannot make the old pickup instruction current.
    scoped_assistant = (payload.get("source_scope") in ASSISTANT_SCOPES
        and str(payload.get("source_id") or "").startswith(payload["source_scope"] + ":"))
    conflict = (transport_lifecycle_conflict(payload.get("events"))
                if (str(payload.get("order_id") or "").strip() or scoped_assistant)
                and _complete_tracking(payload.get("tracking_number")) else None)
    if conflict:
        completion = conflict["completion"]
        return {**payload, "status": "collected", "status_raw": completion["text"], "pickup_code": "",
                "collected_at": completion["time"], "updated_at": completion["time"],
                "trace_lifecycle_conflict": True}
    event = transport_state_event(payload.get("events"))
    if (payload.get("status") == "pending" and not payload.get("location") and event and event["status"] == "pending"
            and parcel_event_timestamp(event["time"])):
        location = pickup_location(event["text"])
        if location:
            payload = {**payload, "location": location}
    if event and event["status"] == "collected":
        result = dict(payload)
        result.update(status="collected", status_raw=event["text"], pickup_code="",
                      collected_at=event["time"], updated_at=event["time"])
        return result
    if payload.get("status") in ("pending", "unknown", "in_transit"):
        if event and event["status"] == "in_transit" and parcel_event_timestamp(event["time"]):
            result = dict(payload)
            result.update(status="in_transit", status_raw=event["text"], pickup_code="", location="",
                          collected_at="", updated_at=event["time"])
            return result
        if transport_movement_conflict(payload.get("events")):
            result = dict(payload)
            result.update(status="unknown", pickup_code="", location="", collected_at="", updated_at="")
            return result
    return payload


def _pdd_active_before_collection(payload, collection_time):
    """Only dated transport nodes can prove a PDD activity hint is older."""
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        return False
    has_transport = False
    for event in events:
        if not isinstance(event, dict):
            return False
        text = _pdd_event_text(event)
        if not text or _pdd_business_only(text):
            continue
        raw_time = event.get("time")
        if raw_time is None or raw_time == "":
            raw_time = event.get("at")
        stamp = parcel_event_timestamp(raw_time)
        if not stamp or stamp > collection_time:
            return False
        has_transport = True
    return has_transport


def _actual_transport_time(payload):
    """Use real dated nodes only when comparing conflicting carrier stages."""
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        return 0.0
    stamps = []
    for event in events:
        if isinstance(event, dict) and event.get("state_scope") == "unmatched_lifecycle":
            continue
        text = _pdd_event_text(event)
        if not text or _pdd_business_only(text):
            continue
        stamp = parcel_event_timestamp(event.get("time") or event.get("at"))
        if not stamp:
            return 0.0
        stamps.append(stamp)
    return max(stamps, default=0.0)


def _known_active_transport_time(payload):
    """Keep each dated physical activity when comparing retired snapshots.

    An undated placeholder cannot erase a known later arrival or movement.
    Retired inventory without such a dated node is not current inventory proof;
    enabled sources still use the stricter all-dated comparison above.
    """
    stamps = []
    for event in payload.get("events") or []:
        if (not isinstance(event, dict) or event.get("state_scope") == "unmatched_lifecycle"
                or transport_event_status(event) not in {"pending", "in_transit", "exception"}):
            continue
        stamp = parcel_event_timestamp(event.get("time") or event.get("at"))
        if stamp:
            stamps.append(stamp)
    return max(stamps, default=0.0)


def _carrier_transport_projection(provider, payload):
    """Repair cached CN/JD guesses using physical evidence, without DB writes.

    Native completion can be newer than the returned timeline. Preserve that
    case, but never preserve a courier/negated pickup guess as recipient pickup.
    Business order events and observation dates do not participate.
    """
    if (provider not in {"cainiao", "jd"} or record_kind(provider, payload) != "parcel"
            or payload.get("status") == "exception"):
        return payload
    result = dict(payload)
    if payload.get("status") == "collected" and payload.get("completion_basis") == "native_pickup":
        result["pickup_code"] = ""
        return result
    if provider == "cainiao" and isinstance(payload.get("events"), list):
        from .providers.cainiao import carrier_event_status
        events = []
        for event in payload["events"]:
            if (isinstance(event, dict) and event.get("state_scope") != "unmatched_lifecycle"
                    and carrier_event_status(event, status_code=payload.get("status_raw", ""),
                                             has_station=bool(payload.get("location"))) == "in_transit"
                    and transport_event_status(event) == "collected"):
                event = {**event, "state_scope": "courier_collection"}
            events.append(event)
        result["events"] = events
    terminal = transport_state_event(result.get("events"))
    raw_state = transport_status(str(payload.get("status_raw") or ""))
    stamp = parcel_event_timestamp(terminal["time"]) if terminal else 0
    completed = parcel_event_timestamp(payload.get("collected_at"))
    negative = re.search(r"(?:未|尚未|没有|非|待|等待|准备|即将).{0,5}(?:本人签收|签收|妥投|取件|领取|取出|取走)|签收(?:失败|未成功|不成功)",
                         str(payload.get("status_raw") or ""))
    contradicts = payload.get("status") == "collected" and (raw_state in {"pending", "in_transit", "exception"} or negative)
    if terminal and stamp and terminal["status"] != "unknown" and (
            payload.get("status") != "collected" or not completed or stamp >= completed or contradicts):
        state = terminal["status"]
        result.update(status=state, status_raw=terminal["text"], updated_at=terminal["time"],
                      collected_at=terminal["time"] if state == "collected" else "")
    elif contradicts:
        result.update(status=raw_state, collected_at="")
    elif payload.get("status") == "unknown" and raw_state == "pending":
        result.update(status="pending", collected_at="")
    if result.get("status") in {"collected", "in_transit"}:
        result["pickup_code"] = ""
        if result["status"] == "in_transit":
            result["location"] = ""
    return result


def _scoped_completion_guard(parts):
    """A new scope's old/undated row is not a fresh vote against real pickup.

    This does not grant native inventory semantics or change legacy merging.
    Only one account's explicitly configured PDD scopes and a compatible full
    physical identity participate; other current providers/accounts stay on the
    existing conflict path. Equal/later dated physical activity is not hidden.
    """
    scoped_accounts = {p["account_id"] for p in parts if p["provider"] == "pdd"
                       and p.get("source_scope") in ASSISTANT_SCOPES}
    for account_id in scoped_accounts:
        own = [p for p in parts if p["provider"] == "pdd" and p["account_id"] == account_id
               and "source_scope" in p]
        if not own or any(not p.get("tracking_number_complete") or p.get("carrier_conflict") for p in own):
            continue
        if len({_complete_tracking(p.get("tracking_number")) for p in own}) != 1:
            continue
        if len({_trace_carrier_key(p.get("carrier")) for p in own if _trace_carrier_key(p.get("carrier"))}) > 1:
            continue
        completed = [p for p in own if p["status"] == "collected" and _pdd_collected_evidence(p)
                     and parcel_event_timestamp(p.get("collected_at"))]
        if not completed:
            continue
        active = [p for p in parts if p["status"] in {"pending", "in_transit", "exception"}]
        if not active or any(p not in own for p in active):
            continue
        if any(waiting.get("order_id") and taken.get("order_id")
               and waiting["order_id"] != taken["order_id"] for waiting in active for taken in completed):
            # A complete waybill can be reused or represent several orders.
            # New scope role is not permission to transfer one explicit
            # order's collection to a different explicit order.
            continue
        stamp = max(parcel_event_timestamp(p["collected_at"]) for p in completed)
        if all(max(_actual_transport_time(p), _known_active_transport_time(p)) < stamp for p in active):
            return completed
    return []


def _inventory_conflict_projection(parcel, parts):
    """A complete native inventory observation cannot silently lose its code.

    This is an uncertainty projection only. It neither rewrites the encrypted
    historical terminal nor turns the query observation into a physical event.
    Manual actions keep their existing precedence. All permission checks were
    performed against this row's scope, auth version, revision and success.
    """
    inventory = [p for p in parts if (p.get("_current_inventory") or p.get("_scope_text_conflict")) and not p["absent"]]
    if (not inventory or parcel.get("manual_collected") or not parcel.get("tracking_number_complete")
            or parcel.get("carrier_conflict")):
        return None
    # Complete physical grouping is required; no number/phone/owner guess is
    # allowed to transfer this permission to an unrelated parcel.
    waiting = max(inventory, key=lambda p: (p["seen_at"], p["account_id"], p["source_id"]))
    text_conflict = bool(waiting.get("_scope_text_conflict"))
    historical_terminal = text_conflict or any(p.get("_inventory_historical_taken") or p["status"] == "collected"
                              or transport_completion_event(p.get("events")) for p in parts)
    if not historical_terminal:
        return None
    label = "平台待取清单与取走原文冲突，请核对" if text_conflict else "平台仍显示待取，与历史取走记录冲突"
    message = ("平台待取清单的同条原文明确显示本人已取或送达本人；已保留本轮取件码和原文，请核对。"
        if text_conflict else "平台本轮完整待取清单仍包含此包裹，但历史有签收或取走记录；已保留取件码，请核对。")
    parcel.update(status="pending", collected_at="", status_raw=waiting.get("status_raw", ""),
        updated_at=waiting.get("updated_at", ""), location=waiting.get("location", ""),
        pickup_code=waiting.get("pickup_code", ""),
        pickup_code_source={key: waiting[key] for key in ("provider", "account_id", "source_id")},
        absent=False, completion_origin="", completion_basis="",
        status_conflict=True, needs_review=True, status_conflict_message=message,
        pickup_code_needs_review=True, pickup_code_message=label)
    for field in ("source_id", "provider", "account_id", "account_label", "account_status", "seen_at", "last_success",
                  "source_scope", "source_scope_enabled", "source_scope_status"):
        if field in waiting:
            parcel[field] = waiting[field]
    return {"kind": "receipt_uncertain", "label": label, "message": message, "event_time": ""}


def _removed_inventory_eligibility(parcel, parts, *, withdrawal_at=None):
    """Identify cached RECEIVE hints superseded by a full pickup-list removal.

    None means no permission. An empty set is a valid removal with no live
    RECEIVE hints. Current code-role projection needs current removal proof.
    Only strict bound dated withdrawal can use historical list-removal facts;
    both roles share physical, positive-inventory, order and ambiguity guards.
    """
    if (parcel.get("status") != "pending" or parcel.get("manual_collected") or parcel.get("absent")
            or not parcel.get("tracking_number_complete")
            or any(parcel.get(flag) for flag in ("status_conflict", "carrier_conflict", "owner_conflict",
                "pickup_code_conflict", "manual_override_needs_review", "trace_lifecycle_conflict"))):
        return None
    historical = withdrawal_at is not None
    if historical and (type(withdrawal_at) not in (int, float) or withdrawal_at <= 0):
        return None
    permission = "_historical_inventory_removed" if historical else "_current_inventory_removed"
    removed = [p for p in parts if p.get(permission) and p["absent"]]
    if not removed:
        return None
    removed_at = withdrawal_at if historical else max(
        (parcel_event_timestamp(p.get("_current_inventory_removed_at")) for p in removed), default=0)
    if not removed_at:
        return None
    removed_orders = {p["order_id"].strip() for p in removed
                      if isinstance(p.get("order_id"), str) and p["order_id"].strip()}
    live_orders = {p["order_id"].strip() for p in parts if not p["absent"] and (not p.get("query_suspended")
                   or historical and p["provider"] == "pdd" and p.get("source_scope") == "assistant_receive")
                   and p["status"] == "pending" and isinstance(p.get("order_id"), str) and p["order_id"].strip()}
    if removed_orders and live_orders and len(removed_orders | live_orders) > 1:
        # Waybills can be reused or shared by several explicit orders. An old
        # assistant snapshot cannot revoke another order's pickup instruction.
        return None
    old_receive_sources = set()
    for part in parts:
        # Current physical waiting/movement dates always win over a list
        # observation. Even a cached source cannot lose a known later fact.
        if _known_active_transport_time(part) >= removed_at:
            return None
        if part["absent"]:
            continue
        seen = parcel_event_timestamp(part.get("seen_at"))
        old_receive = (part["status"] == "pending" and part["provider"] == "pdd"
            and part.get("source_scope") == "assistant_receive" and seen and seen < removed_at)
        if part.get("query_suspended"):
            if historical and old_receive:
                old_receive_sources.add((part["provider"], part["account_id"], part["source_id"]))
            continue
        if part.get("_current_inventory") or part.get("_scope_text_conflict"):
            return None
        if part["status"] in {"in_transit", "exception"}:
            return None
        if part["status"] == "pending":
            # Default to preserving every current positive pickup source,
            # including partial JD/CN/FC responses and partial native pickup.
            # Only an older assistant RECEIVE list row is a cached hint; a
            # fresh scope clock alone cannot make that row freshly observed.
            if not old_receive:
                return None
            old_receive_sources.add((part["provider"], part["account_id"], part["source_id"]))
    return frozenset(old_receive_sources)


def _removed_inventory_projection(parcel, parts):
    """Keep removed-list instructions in details without asserting collection."""
    if not parcel.get("pickup_code") or _removed_inventory_eligibility(parcel, parts) is None:
        return None
    label = "已移出待取清单 · 取走待确认"
    message = "平台本轮完整待取清单已无此包裹；尚未取得明确取走记录，原取件码和物流保留在详情中供核对。"
    parcel.update(pickup_code="", pickup_code_source=None, pickup_code_needs_review=True,
        pickup_code_message=message, needs_review=True)
    parcel["pickup_code_sources"] = [{**source, "eligible": False, "fallback_eligible": False}
                                     for source in parcel["pickup_code_sources"]]
    return {"kind": "receipt_uncertain", "label": label, "message": message, "event_time": ""}


def _fengchao_taken_over_undated_receipt_hints(parcel, parts, bound_trace_events=()):
    """A typed locker pickup may resolve an undated assistant receipt hint.

    Fengchao's history endpoint supplies both the native picked status and
    pickTm. Its original typed arrival/pickup nodes validate that clock even
    when its display description is merely 'completed'. A matching historical
    complete pickup-list removal corroborates this same physical parcel.
    Query clocks and generic carrier signatures grant no such permission.
    """
    if (parcel.get("manual_collected") or not parcel.get("tracking_number_complete")
            or any(parcel.get(flag) for flag in ("carrier_conflict", "owner_conflict",
                "pickup_code_conflict", "manual_override_needs_review", "trace_lifecycle_conflict"))):
        return None
    removed = [p for p in parts if p.get("_historical_inventory_removed") and p["absent"]]
    if not removed or any(p.get("trace_lifecycle_conflict") for p in parts):
        return None
    completed = []
    for part in parts:
        if part["provider"] != "fengchao" or part["status"] != "collected":
            continue
        stamp = parcel_event_timestamp(part.get("collected_at"))
        if not stamp or parcel_event_timestamp(part.get("updated_at")) != stamp:
            continue
        events = [event for event in part.get("events") or [] if isinstance(event, dict)
                  and event.get("state_scope") != "unmatched_lifecycle"]
        pickup = any(event.get("status") == "collected"
                     and parcel_event_timestamp(event.get("time") or event.get("at")) == stamp for event in events)
        arrivals = [parcel_event_timestamp(event.get("time") or event.get("at")) for event in events
                    if event.get("status") == "pending"]
        if pickup and arrivals and all(0 < value < stamp for value in arrivals):
            completed.append(part)
    if not completed:
        return None
    picked = max(completed, key=lambda p: parcel_event_timestamp(p["collected_at"]))
    stamp = parcel_event_timestamp(picked["collected_at"])
    removed_orders = {p["order_id"].strip() for p in removed
                      if isinstance(p.get("order_id"), str) and p["order_id"].strip()}
    live_orders = {p["order_id"].strip() for p in parts if not p["absent"]
                   and p["status"] in {"pending", "in_transit", "exception"}
                   and isinstance(p.get("order_id"), str) and p["order_id"].strip()}
    if removed_orders and live_orders and len(removed_orders | live_orders) > 1:
        return None
    hints = []
    for part in parts:
        if (part["status"] in {"pending", "in_transit", "exception"}
                and parcel_event_timestamp(part.get("updated_at")) >= stamp):
            return None
        # Keep any equal/later physical activity, including retired/absent
        # histories. Do not mistake the native closing event for new activity.
        for event in part.get("events") or []:
            if not isinstance(event, dict) or event.get("state_scope") == "unmatched_lifecycle":
                continue
            text = _pdd_event_text(event)
            when = parcel_event_timestamp(event.get("time") or event.get("at"))
            closing = (part["provider"] == "fengchao" and part["status"] == "collected"
                       and event.get("status") == "collected"
                       and when == parcel_event_timestamp(part.get("collected_at")))
            if text and not _pdd_business_only(text) and not closing and when >= stamp:
                return None
        if part["absent"] or part.get("query_suspended"):
            continue
        if part.get("_current_inventory") or part.get("_scope_text_conflict"):
            return None
        if part["status"] in {"in_transit", "exception"}:
            return None
        if part["status"] == "unknown" and part.get("pickup_code"):
            return None
        if part["status"] == "pending":
            raw = str(part.get("status_raw") or "")
            hint = (part["provider"] == "pdd" and part.get("source_scope") == "assistant_receive"
                and not part.get("pickup_code") and not _actual_transport_time(part)
                and transport_status(raw) == "pending" and re.search(r"丰巢|自提柜|快递柜|柜机", raw))
            if not hint:
                return None
            hints.append(part)
    for event in bound_trace_events:
        if (isinstance(event, dict) and event.get("state_scope") != "unmatched_lifecycle"
                and _pdd_event_text(event) and not _pdd_business_only(_pdd_event_text(event))
                and parcel_event_timestamp(event.get("time") or event.get("at")) >= stamp
                and transport_event_status(event) != "collected"):
            return None
    return picked if hints else None


def _current_locker_over_retired_courier_pickup(parcel, parts, bound_trace_events=()):
    """A later native arrival may resolve a retired bare courier-pickup guess.

    This does not discard an old recipient withdrawal or trust a query clock as
    a new delivery. Every ambiguous legacy terminal must precede subsequent
    movement in its own trace and an authenticated current locker arrival.
    Originals stay in source/history; only this computed conflict is resolved.
    """
    if (parcel.get("status") != "pending" or parcel.get("absent") is not False
            or type(parcel.get("status_conflict")) is not bool or parcel.get("manual_collected")
            or not parcel.get("tracking_number_complete")
            or any(parcel.get(flag) for flag in ("pickup_code_conflict", "carrier_conflict", "owner_conflict",
                "manual_override_needs_review", "trace_lifecycle_conflict"))):
        return False
    if any(not p.get("tracking_number_complete") or p.get("carrier_conflict")
           or p.get("trace_lifecycle_conflict") or p.get("_scope_text_conflict")
           or p.get("tracking_number") != parcel["tracking_number"]
           or p.get("carrier") != parcel.get("carrier") for p in parts):
        return False
    native = [p for p in parts if p["provider"] == "fengchao" and _native_pending(p)]
    arrivals = [locker_arrival(p) for p in native]
    if (not native or any(stamp is None or locker_clock(p.get("updated_at")) != stamp
            or locker_clock(p.get("seen_at")) < stamp or p.get("collected_at")
            or (p.get("_locker_clock") or {}).get("clock_regressed") is True
            for p, stamp in zip(native, arrivals)) or len(set(arrivals)) != 1):
        return False
    if any(isinstance(e, dict) and e.get("state_scope") != "unmatched_lifecycle"
           and (e.get("status") == "collected" or transport_event_status(e) == "collected")
           for p in native for e in p.get("events") or []):
        return False
    arrival = arrivals[0].timestamp()
    completed = [p for p in parts if p["status"] == "collected"]
    orders = {p["order_id"].strip() for p in parts
              if isinstance(p.get("order_id"), str) and p["order_id"].strip()}
    if not completed or len(orders) != 1:
        return False
    # Bare 'picked up' before onward transport means an ambiguous sending-side
    # event. Explicit recipient, cabinet, receipt and native proof stay risks.
    recipient = re.compile(r"本人|收件人|客户|签收|柜|已领取|已取出|已取走|已从|非本人|未实际|取件失败|(?:您|你).{0,3}(?:已)?取件")
    for part in completed:
        raw = str(part.get("status_raw") or "")
        taken = parcel_event_timestamp(part.get("collected_at"))
        seen = parcel_event_timestamp(part.get("seen_at"))
        if (part["provider"] != "pdd" or part.get("source_scope") not in (None, "")
                or part.get("query_suspended") is not True or part.get("account_status") != "paused"
                or part.get("completion_basis") or part.get("completion_origin")
                or not part.get("order_id") or "已取件" not in raw or recipient.search(raw)
                or not 0 < taken < seen < arrival):
            return False
        events = [e for e in part.get("events") or [] if isinstance(e, dict)
                  and e.get("state_scope") != "unmatched_lifecycle" and _pdd_event_text(e)
                  and not _pdd_business_only(_pdd_event_text(e))]
        claims = [e for e in events if transport_event_status(e) == "collected"]
        if (not claims or any(_pdd_event_text(e) != raw or parcel_event_timestamp(e.get("time") or e.get("at")) != taken
                or recipient.search(_pdd_event_text(e)) for e in claims)
                or not any(transport_event_status(e) == "in_transit"
                           and taken < parcel_event_timestamp(e.get("time") or e.get("at")) < arrival for e in events)):
            return False
    # Suppress only the same proven ambiguous legacy claims. Current native
    # inventory can coexist with independent real pickup evidence; that must
    # still receive the normal inventory-conflict projection.
    ambiguous = {(str(p.get("status_raw") or ""), parcel_event_timestamp(p.get("collected_at")))
                 for p in completed}
    for part in parts:
        if part in completed:
            continue
        if part.get("_inventory_historical_taken") or not isinstance(part.get("events", []), list):
            return False
        for event in part.get("events") or []:
            if (isinstance(event, dict) and event.get("state_scope") != "unmatched_lifecycle"
                    and (event.get("status") == "collected" or transport_event_status(event) == "collected")
                    and (_pdd_event_text(event), parcel_event_timestamp(event.get("time") or event.get("at"))) not in ambiguous):
                return False
    for part in parts:
        if part in native:
            continue
        if part["status"] not in {"pending", "unknown", "collected"}:
            return False
        if (not isinstance(part.get("events", []), list)
                or any(not isinstance(e, dict) for e in part.get("events") or [])):
            return False
        # Dates in every other source must belong to the earlier episode.
        # Undated physical text and equal/newer activity cannot be ordered.
        for event in part.get("events") or []:
            if (not isinstance(event, dict) or event.get("state_scope") == "unmatched_lifecycle"
                    or not _pdd_event_text(event) or _pdd_business_only(_pdd_event_text(event))):
                continue
            if not 0 < parcel_event_timestamp(event.get("time") or event.get("at")) < arrival:
                return False
        for field in ("updated_at", "collected_at"):
            if part.get(field) and not 0 < parcel_event_timestamp(part[field]) < arrival:
                return False
    if any(isinstance(e, dict) and e.get("state_scope") != "unmatched_lifecycle"
           and (e.get("status") == "collected" or transport_event_status(e) == "collected"
                or _pdd_event_text(e) and not _pdd_business_only(_pdd_event_text(e))
                and not 0 < parcel_event_timestamp(e.get("time") or e.get("at")) < arrival)
           for e in bound_trace_events):
        return False
    return True


def _reconcile_transport_completion(parcel, parts, *, preserve_retired_native=False, preserve_scoped_completion=False,
                                    bound_trace_events=()):
    """Actual merged transport, including bound supplements, may finish a parcel.

    A carrier signature is a platform completion, not a personal confirmation.
    A current healthy locker inventory is stronger than that generic receipt;
    only a newer explicit withdrawal can supersede its dated waiting evidence.
    """
    if (parcel.get("manual_collected") or not parcel.get("tracking_number_complete")
            or parcel.get("carrier_conflict") or parcel.get("trace_lifecycle_conflict")):
        return
    native_pickup = _fengchao_taken_over_undated_receipt_hints(parcel, parts, bound_trace_events)
    if native_pickup is not None:
        parcel.update(status="collected", collected_at=native_pickup["collected_at"],
            updated_at=native_pickup["collected_at"], status_raw=native_pickup.get("status_raw", ""),
            completion_basis="native_pickup", completion_origin="recipient_withdrawal",
            status_conflict=False, status_conflict_message="")
        return
    if preserve_retired_native and not parcel.get("trace_sources"):
        # A new empty buyer-list placeholder is not physical evidence against
        # a controlled, explicit pickup flag. Keep its missing date missing.
        # Any bound supplemental transport leaves the normal conflict path.
        return
    if preserve_scoped_completion and not parcel.get("trace_sources"):
        # The caller compared the same account's scoped physical histories.
        # A newly observed but undated legacy row is not current inventory.
        return
    present = [p for p in parts if not p["absent"]]
    live = [p for p in present if not p.get("query_suspended")]
    current = live or present
    active = [p for p in current if p["status"] in {"pending", "in_transit", "exception"}]
    # Explicit current pickup inventory is different from an old code retained
    # in a shopping order. A generic carrier signature cannot hide that conflict.
    inventory = [p for p in live if p["status"] == "pending" and (
        p["provider"] == "fengchao" or p["provider"] == "cainiao" and (
            str(p.get("status_raw") or "").upper() == "AGENT_SIGN"
            or transport_status(str(p.get("status_raw") or "")) == "pending"
            or (node := transport_state_event(p.get("events"))) and node["status"] == "pending"))]
    def retain_waiting(candidates, message):
        waiting = max(candidates, key=lambda p: (p["status"] == "pending",
                      _actual_transport_time(p), p["provider"], p["account_id"], p["source_id"]))
        parcel.update(status="pending", collected_at="", status_raw=waiting.get("status_raw", ""),
                      updated_at=waiting.get("updated_at", ""), location=waiting.get("location", ""),
                      status_conflict=True, needs_review=True, status_conflict_message=message)
        if waiting["status"] != "pending":
            parcel.update(status=waiting["status"])
    terminal = transport_state_event(parcel.get("events"))
    if not terminal or terminal["status"] != "collected" or not (stamp := parcel_event_timestamp(terminal["time"])):
        if parcel["status"] == "collected" and active:
            # A source's typed pickup time can resolve an older, fully dated
            # waiting trace even when same-time source labels differ. Missing
            # dates, absent history and query order cannot supply that proof.
            completions = [p for p in present if p["status"] == "collected"
                           and parcel_event_timestamp(p.get("collected_at"))]
            completion_time = max((parcel_event_timestamp(p["collected_at"]) for p in completions), default=0)
            locker_pickup = any(p["provider"] == "fengchao" and
                                parcel_event_timestamp(p["collected_at"]) == completion_time for p in completions)
            if not (completion_time and all(_actual_transport_time(p) and
                    (_actual_transport_time(p) < completion_time or locker_pickup and p["provider"] == "pdd"
                     and _actual_transport_time(p) == completion_time) for p in active)):
                retain_waiting(inventory or active,
                    "来源的已取与未取记录存在冲突，实际时间尚不能确认先后；保留未取信息，请核对最新记录。")
        return
    matching = [e for e in parcel["events"] if isinstance(e, dict)
                and e.get("state_scope") != "unmatched_lifecycle"
                and parcel_event_timestamp(e.get("time")) == stamp]
    withdrawal = next((e for e in matching if transport_completion_kind(e) == "recipient_withdrawal"), None)
    kind = "recipient_withdrawal" if withdrawal else "carrier_receipt"
    if withdrawal:
        terminal = {**terminal, "time": withdrawal["time"], "text": _pdd_event_text(withdrawal)}
    if inventory and (kind != "recipient_withdrawal"
                      or any(not _actual_transport_time(p) or _actual_transport_time(p) >= stamp for p in inventory)):
        retain_waiting(inventory,
            "物流显示签收，但丰巢本轮仍返回柜内待取；已保留取件信息，待明确取走记录后自动更新。"
            if any(p["provider"] == "fengchao" for p in inventory) else
            "物流显示签收，但菜鸟本轮仍明确返回待取；已保留取件信息，待明确取走记录后自动更新。")
        return
    # An absent source may retain a genuine old completion, but must not hide
    # a current active record whose event date is unknown or no earlier.
    ignored_receive = set()
    if withdrawal and any(isinstance(event, dict)
            and parcel_event_timestamp(event.get("time") or event.get("at")) == stamp
            and _pdd_event_text(event) == _pdd_event_text(withdrawal)
            and transport_completion_kind(event) == "recipient_withdrawal"
            for event in bound_trace_events):
        candidates = _removed_inventory_eligibility(parcel, parts, withdrawal_at=stamp)
        # A real collection clock must follow every known active physical
        # node, including retired/undated mixed histories. Query clocks only
        # establish that a RECEIVE row was already cached before collection.
        known_dates = [parcel_event_timestamp(part.get("updated_at")) for part in parts
                       if part["status"] in {"pending", "in_transit", "exception"}]
        known_dates.extend(parcel_event_timestamp(event.get("time") or event.get("at"))
            for part in parts if part["status"] in {"pending", "in_transit", "exception"}
            for event in part.get("events") or [] if isinstance(event, dict)
            and event.get("state_scope") != "unmatched_lifecycle"
            and _pdd_event_text(event) and not _pdd_business_only(_pdd_event_text(event)))
        if candidates is not None and all(value < stamp for value in known_dates):
            ignored_receive = {key for part in active
                if (key := (part["provider"], part["account_id"], part["source_id"])) in candidates
                and not _actual_transport_time(part)
                and 0 < parcel_event_timestamp(part.get("seen_at")) < stamp}
    uncertain_active = [p for p in active if (not _actual_transport_time(p) or _actual_transport_time(p) >= stamp)
                        and (p["provider"], p["account_id"], p["source_id"]) not in ignored_receive]
    if uncertain_active:
        retain_waiting(uncertain_active,
            "来源的已取与未取记录存在冲突，实际时间尚不能确认先后；保留未取信息，请核对最新记录。")
        return
    parcel.update(status="collected", collected_at=terminal["time"], updated_at=terminal["time"],
                  status_raw=terminal["text"], completion_origin=kind)


def _pdd_resolved_relative_nodes(previous, incoming):
    """Match one source node's relative display with its newly supplied date.

    Exact text and second-level clock must match one unique absolute event from
    the same shipment response. No observation date or guessed year is used.
    """
    dated = {}
    for event in incoming if isinstance(incoming, list) else []:
        text = _pdd_event_text(event)
        stamp = parcel_event_timestamp(event.get("time")) if isinstance(event, dict) else 0
        if text and stamp:
            clock = datetime.fromtimestamp(stamp, timezone(timedelta(hours=8))).strftime("%H:%M:%S")
            dated.setdefault((text, clock), {}).setdefault(stamp, []).append(event)
    result = []
    for event in previous if isinstance(previous, list) else []:
        item = dict(event) if isinstance(event, dict) else event
        relative = re.fullmatch(r"(?:今天|昨天)\s+(\d{2}:\d{2}:\d{2})", str(event.get("time") or "")) if isinstance(event, dict) else None
        if relative:
            candidates = dated.get((_pdd_event_text(event), relative.group(1)), {})
            if len(candidates) == 1:
                same_time = next(iter(candidates.values()))
                compatible = all(not event.get(key) or not candidate.get(key) or event[key] == candidate[key]
                                 for candidate in same_time for key in ("stage", "status", "pdd_status", "pddStatus"))
                if compatible:
                    item["time"] = same_time[0]["time"]
        result.append(item)
    return result


def _pdd_partial_payload(previous, incoming, was_absent, *, assistant_scope=""):
    """Retain same-shipment evidence when a PDD capture lacks later details."""
    if not isinstance(previous, dict) or previous.get("source_id") != incoming.get("source_id"):
        return incoming
    def full_track(value):
        value = "".join(str(value or "").upper().split())
        return value if re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{4,79}", value) and value not in {
            "UNKNOWN", "NONE", "NULL", "UNDEFINED", "NO_WAYBILL", "NO-WAYBILL", "NEEDSMS"} else ""
    old_track, new_track = full_track(previous.get("tracking_number")), full_track(incoming.get("tracking_number"))
    old_order, new_order = previous.get("order_id"), incoming.get("order_id")
    same_order = (isinstance(old_order, str) and old_order.strip() and isinstance(new_order, str)
                  and old_order.strip() == new_order.strip())
    scoped_identity = (assistant_scope in ASSISTANT_SCOPES
        and previous.get("source_scope") == incoming.get("source_scope") == assistant_scope
        and incoming.get("source_id", "").startswith(assistant_scope + ":")
        and not (old_order and new_order and old_order != new_order))
    if not old_track or old_track != new_track or not (same_order or scoped_identity):
        return incoming
    def carrier(value):
        value = str(value or "").strip().lower()
        aliases = {"zto": "中通", "zhongtong": "中通", "中通快递": "中通", "中通速递": "中通",
                   "sto": "申通", "shentong": "申通", "申通快递": "申通",
                   "sf": "顺丰", "shunfeng": "顺丰", "顺丰快递": "顺丰", "顺丰速运": "顺丰",
                   "jd": "京东", "jdl": "京东", "jingdong": "京东", "京东快递": "京东", "京东物流": "京东",
                   "yt": "圆通", "yuantong": "圆通", "圆通快递": "圆通", "圆通速递": "圆通",
                   "yunda": "韵达", "韵达快递": "韵达", "jt": "极兔", "j&t": "极兔", "jtexpress": "极兔", "极兔快递": "极兔", "极兔速递": "极兔"}
        return "" if value in {"", "未知", "未知快递", "其他", "其它", "其他快递", "其它快递", "承运商待确认", "待确认", "暂无", "unknown", "other", "none", "null"} else aliases.get(value, value)
    old_carrier, new_carrier = carrier(previous.get("carrier")), carrier(incoming.get("carrier"))
    if old_carrier and new_carrier and old_carrier != new_carrier:
        return incoming
    old = dict(previous)
    incoming = _pdd_transport_projection(incoming)
    old["events"] = _pdd_resolved_relative_nodes(old.get("events"), incoming.get("events"))
    legacy_collection = old.get("status") == "collected" and not _pdd_collected_evidence(old)
    if legacy_collection:
        # Keep business-only history in the order flow rather than preserving
        # the old parser's unproven physical terminal state or timestamp.
        old["status"], old["collected_at"], old["updated_at"] = "unknown", "", ""
        events = old.get("events") if isinstance(old.get("events"), list) else []
        workflow = [event for event in events if _pdd_business_only(_pdd_event_text(event))]
        old["events"] = [event for event in events if not _pdd_business_only(_pdd_event_text(event))]
        old["order_events"] = list(old.get("order_events") or []) + workflow
        if _pdd_business_only(str(old.get("status_raw") or "")):
            old["order_events"].append({"time": "", "text": old["status_raw"]})
            old["status_raw"] = ""
    def transport_time(payload):
        stamps = [parcel_event_timestamp(payload.get("updated_at")), parcel_event_timestamp(payload.get("collected_at"))]
        for event in payload.get("events") or []:
            if isinstance(event, dict) and not _pdd_business_only(_pdd_event_text(event)):
                stamps.append(parcel_event_timestamp(event.get("time") or event.get("at")))
        return max(stamps)
    old_status, new_status = old.get("status", "unknown"), incoming.get("status", "unknown")
    old_time, new_time = transport_time(old), transport_time(incoming)
    physical_states = {"pending", "in_transit", "exception", "collected"}
    if old_status == "collected":
        use_new = new_status == "collected" and bool(new_time) and new_time >= old_time
        # A real, explicitly corrected/redelivered shipment is not waybill
        # reuse. Allow only a chronologically proven latest physical reopen;
        # ordinary later movement, query time and business order text cannot
        # revoke the recipient's previous withdrawal.
        latest = transport_state_event(incoming.get("events"))
        actual_old_time = _actual_transport_time(old)
        if (new_status in {"pending", "in_transit", "exception"} and latest
                and latest["status"] == new_status and actual_old_time
                and parcel_event_timestamp(latest["time"]) > actual_old_time
                and re.search(r"退回|退件|重派|重新派|再次派|二次派|重新配送|再次配送|二次配送|重新发货|重寄|改派|转寄|纠正|更正|撤回签收|撤销签收|取消签收", latest["text"])):
            use_new = True
    elif new_status == "collected":
        explicit_time = parcel_event_timestamp(incoming.get("collected_at")) or parcel_event_timestamp(incoming.get("updated_at"))
        use_new = not (old_time and explicit_time and explicit_time < old_time)
    elif old_status in physical_states:
        use_new = new_status in physical_states and (not old_time or bool(new_time) and new_time >= old_time)
    else:
        use_new = not (old_time and new_time and new_time < old_time)
    winner = incoming if use_new else old
    merged = {**old, **incoming}
    for field in ("carrier", "owner", "phone", "phone_origin", "title", "location", "thumbnail_url"):
        if not merged.get(field):
            merged[field] = old.get(field, "")
    if not use_new and old.get("location"):
        merged["location"] = old["location"]
    merged["status"] = winner.get("status", "unknown")
    merged["status_raw"] = winner.get("status_raw") or (old.get("status_raw", "") if old_status == new_status else "")
    merged["updated_at"] = winner.get("updated_at") or old.get("updated_at", "")
    merged["collected_at"] = (winner.get("collected_at") or (old.get("collected_at", "") if old_status == "collected" else "")) if merged["status"] == "collected" else ""
    def available(payload):
        prompt = str(payload.get("status_raw") or "")
        return payload.get("status") not in ("collected", "exception") and (
            payload.get("status") == "pending" or any(term in prompt for term in ("待取件", "待自提", "已入柜", "已存放", "已暂存", "暂存至")))
    def code(payload):
        value = payload.get("pickup_code")
        value = value.strip() if isinstance(value, str) else ""
        return "" if value.lower() in {"needsms", "null", "none", "unknown", "undefined", "--", "暂无", "无", "待获取"} else value
    # An explicitly returned code can fill a missing instruction for an already
    # known pending parcel, even when this partial response omits its timestamp.
    # It cannot replace a conflicting newer code or revive an old collected code.
    fill_pending_code = (old_status == new_status == "pending" and not new_time
                         and (not code(old) or was_absent or code(old) == code(incoming)))
    merged["pickup_code"] = code(incoming) if (use_new or fill_pending_code) and available(incoming) else ""
    if merged["pickup_code"] and fill_pending_code and incoming.get("location"):
        merged["location"] = incoming["location"]
    if not merged["pickup_code"] and not was_absent and available(old) and available(merged):
        merged["pickup_code"] = code(old)
        if merged["pickup_code"]:
            merged["location"] = old.get("location", "")
    if merged["status"] == "collected":
        merged["pickup_code"] = ""
    parts = [{**payload, "provider": "pdd", "account_id": "", "source_id": incoming["source_id"], "account_label": ""}
             for payload in (old, incoming)]
    for field in ("events", "order_events"):
        merged[field] = [{**{"time": event["time"], "text": event["text"]},
                          **({"stage": event["stage"], "stage_origin": event["stage_origin"]} if event.get("stage") else {}),
                          **({"stages": [{"stage": stage["stage"], "origin": stage["origin"]} for stage in event["stages"]]} if event.get("stages") else {})}
                         for event in merge_source_events(parts, field)]
    return _pdd_transport_projection(merged)


class Store:
    # Keep serialized public projections, rather than a second graph of Python
    # dictionaries for every transport event. One small, bounded cache per
    # process saves repeat decrypt/merge work without retaining credentials.
    PROJECTION_CACHE_BYTES = 8 * 1024 * 1024
    RETIRED_NORMALIZATION_CACHE_BYTES = 4 * 1024 * 1024

    def __init__(self, directory):
        self.root = Path(directory)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        key_path = self.root / "encryption.key"
        if not key_path.exists():
            key_path.write_bytes(Fernet.generate_key())
            key_path.chmod(0o600)
        self.cipher = Fernet(key_path.read_bytes())
        access_path = self.root / "household-access.key"
        if not access_path.exists():
            access_path.write_text(secrets.token_urlsafe(15), encoding="utf-8")
            access_path.chmod(0o600)
        self.access_code = access_path.read_text(encoding="utf-8").strip()
        self.db = sqlite3.connect(self.root / "hub.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS accounts (
          id TEXT PRIMARY KEY, provider TEXT NOT NULL, label TEXT NOT NULL,
          owner TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
          credentials TEXT, credentials_version INTEGER NOT NULL DEFAULT 0,
          auth_state TEXT NOT NULL DEFAULT 'unknown', auth_version INTEGER NOT NULL DEFAULT -1,
          enabled INTEGER NOT NULL DEFAULT 1,
          status TEXT NOT NULL DEFAULT 'not_connected', message TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL, last_attempt TEXT, last_success TEXT,
          source_scope_revision INTEGER NOT NULL DEFAULT 0,
          parcel_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS source_parcels (
          account_id TEXT NOT NULL REFERENCES accounts(id), source_id TEXT NOT NULL,
          payload TEXT NOT NULL, seen_at TEXT NOT NULL, absent INTEGER NOT NULL DEFAULT 0,
          superseded INTEGER NOT NULL DEFAULT 0,
          source_scope TEXT NOT NULL DEFAULT '',
          PRIMARY KEY(account_id, source_id)
        );
        CREATE TABLE IF NOT EXISTS manual_pickups (
          id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
          created_at TEXT NOT NULL, collected_at TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS open_manual_pickup
          ON manual_pickups(fingerprint) WHERE collected_at = '';
        CREATE TABLE IF NOT EXISTS overrides (
          parcel_id TEXT PRIMARY KEY, collected INTEGER NOT NULL, changed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS override_aliases (
          parcel_id TEXT NOT NULL, alias_id TEXT NOT NULL,
          PRIMARY KEY(parcel_id,alias_id)
        );
        CREATE TABLE IF NOT EXISTS override_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          parcel_id TEXT NOT NULL, collected INTEGER NOT NULL, changed_at TEXT NOT NULL,
          origin_id TEXT NOT NULL, parent_event INTEGER, ordered INTEGER NOT NULL DEFAULT 1,
          UNIQUE(parcel_id,parent_event)
        );
        CREATE INDEX IF NOT EXISTS override_event_target ON override_events(parcel_id,collected);
        CREATE TRIGGER IF NOT EXISTS record_override_insert AFTER INSERT ON overrides
        BEGIN
          INSERT INTO override_events(parcel_id,collected,changed_at,origin_id)
            VALUES(NEW.parcel_id,NEW.collected,NEW.changed_at,NEW.parcel_id);
          INSERT OR IGNORE INTO override_events(parcel_id,collected,changed_at,origin_id,parent_event)
            SELECT alias_id,0,NEW.changed_at,NEW.parcel_id,
              (SELECT MAX(id) FROM override_events WHERE parcel_id=NEW.parcel_id
               AND origin_id=NEW.parcel_id AND parent_event IS NULL)
            FROM override_aliases WHERE parcel_id=NEW.parcel_id AND NEW.collected=0;
        END;
        CREATE TRIGGER IF NOT EXISTS record_override_update AFTER UPDATE ON overrides
        BEGIN
          INSERT INTO override_events(parcel_id,collected,changed_at,origin_id)
            VALUES(NEW.parcel_id,NEW.collected,NEW.changed_at,NEW.parcel_id);
          INSERT OR IGNORE INTO override_events(parcel_id,collected,changed_at,origin_id,parent_event)
            SELECT alias_id,0,NEW.changed_at,NEW.parcel_id,
              (SELECT MAX(id) FROM override_events WHERE parcel_id=NEW.parcel_id
               AND origin_id=NEW.parcel_id AND parent_event IS NULL)
            FROM override_aliases WHERE parcel_id=NEW.parcel_id AND NEW.collected=0;
        END;
        CREATE TABLE IF NOT EXISTS phones (
          id TEXT PRIMARY KEY, owner TEXT NOT NULL, phone TEXT UNIQUE NOT NULL,
          note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS account_phone_links (
          account_id TEXT PRIMARY KEY REFERENCES accounts(id), phone_id TEXT REFERENCES phones(id),
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS activity (
          id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, account_id TEXT,
          level TEXT NOT NULL, message TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
          digest TEXT PRIMARY KEY, expires REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS place_aliases (
          id TEXT PRIMARY KEY, display_name TEXT NOT NULL, aliases TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        """)
        # Existing NAS databases predate session generations. Preserve their
        # encrypted sessions and records while adding an initial generation.
        if "credentials_version" not in {row[1] for row in self.db.execute("PRAGMA table_info(accounts)")}:
            self.db.execute("ALTER TABLE accounts ADD COLUMN credentials_version INTEGER NOT NULL DEFAULT 0")
        auth_columns = {row[1] for row in self.db.execute("PRAGMA table_info(accounts)")}
        migrate_auth = "auth_state" not in auth_columns or "auth_version" not in auth_columns
        if "auth_state" not in auth_columns:
            self.db.execute("ALTER TABLE accounts ADD COLUMN auth_state TEXT NOT NULL DEFAULT 'unknown'")
        if "auth_version" not in auth_columns:
            self.db.execute("ALTER TABLE accounts ADD COLUMN auth_version INTEGER NOT NULL DEFAULT -1")
        if "identity_payload" not in auth_columns:
            self.db.execute("ALTER TABLE accounts ADD COLUMN identity_payload TEXT")
        if "identity_version" not in auth_columns:
            self.db.execute("ALTER TABLE accounts ADD COLUMN identity_version INTEGER NOT NULL DEFAULT -1")
        if migrate_auth:
            for row in self.db.execute("SELECT * FROM accounts").fetchall():
                account = dict(row)
                account["has_credentials"] = bool(account.pop("credentials"))
                self.db.execute("UPDATE accounts SET auth_state=?,auth_version=? WHERE id=?",
                                (legacy_login_evidence(account), account["credentials_version"], account["id"]))
        if "superseded" not in {row[1] for row in self.db.execute("PRAGMA table_info(source_parcels)")}:
            self.db.execute("ALTER TABLE source_parcels ADD COLUMN superseded INTEGER NOT NULL DEFAULT 0")
        if "source_scope_revision" not in auth_columns:
            self.db.execute("ALTER TABLE accounts ADD COLUMN source_scope_revision INTEGER NOT NULL DEFAULT 0")
        if "source_scope" not in {row[1] for row in self.db.execute("PRAGMA table_info(source_parcels)")}:
            self.db.execute("ALTER TABLE source_parcels ADD COLUMN source_scope TEXT NOT NULL DEFAULT ''")
        self.db.execute("""CREATE TABLE IF NOT EXISTS account_source_scopes (
          account_id TEXT NOT NULL REFERENCES accounts(id), source_scope TEXT NOT NULL,
          enabled INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'not_queried',
          credentials_version INTEGER NOT NULL DEFAULT -1,
          success_revision INTEGER NOT NULL DEFAULT -1,
          last_attempt TEXT, last_success TEXT, message TEXT NOT NULL DEFAULT '',
          PRIMARY KEY(account_id,source_scope))""")
        if "credentials_version" not in {row[1] for row in self.db.execute("PRAGMA table_info(account_source_scopes)")}:
            self.db.execute("ALTER TABLE account_source_scopes ADD COLUMN credentials_version INTEGER NOT NULL DEFAULT -1")
        if "success_revision" not in {row[1] for row in self.db.execute("PRAGMA table_info(account_source_scopes)")}:
            # A pre-migration success has no proven configuration revision.
            # Never backfill old ready clocks into new negative permissions.
            self.db.execute("ALTER TABLE account_source_scopes ADD COLUMN success_revision INTEGER NOT NULL DEFAULT -1")
        # The existing public toggle writes enabled directly. Fence paused
        # in-flight work and invalidate old observations without changing that
        # API, credentials, clocks or any default/unconfigured provider.
        self.db.execute("""CREATE TRIGGER IF NOT EXISTS account_scopes_enabled_fence
          AFTER UPDATE OF enabled ON accounts
          WHEN OLD.enabled IS NOT NEW.enabled AND OLD.source_scope_revision>0
          BEGIN
            UPDATE account_source_scopes SET status='not_queried',
              message='账号启停状态已改变，等待本范围重新查询' WHERE account_id=NEW.id;
            UPDATE accounts SET source_scope_revision=source_scope_revision+1 WHERE id=NEW.id;
          END""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS source_traces (
          account_id TEXT NOT NULL REFERENCES accounts(id), source_id TEXT NOT NULL,
          payload TEXT NOT NULL, fetched_at TEXT NOT NULL,
          PRIMARY KEY(account_id,source_id))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS pdd_waybill_details (
          account_id TEXT NOT NULL, source_id TEXT NOT NULL, tracking_number TEXT NOT NULL,
          carrier TEXT NOT NULL, payload TEXT NOT NULL, fetched_at TEXT NOT NULL,
          PRIMARY KEY(account_id,source_id))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS parcel_trace_supplements (
          parcel_id TEXT PRIMARY KEY, tracking_number TEXT NOT NULL, carrier TEXT NOT NULL,
          anchor_account_id TEXT NOT NULL, anchor_source_id TEXT NOT NULL,
          query_account_id TEXT NOT NULL REFERENCES accounts(id),
          payload TEXT NOT NULL, fetched_at TEXT NOT NULL)""")
        # Existing actions have timestamps but no reliable same-second write
        # order. Preserve them without pretending the migration observed it.
        self.db.execute("""INSERT INTO override_events(parcel_id,collected,changed_at,origin_id,ordered)
          SELECT o.parcel_id,o.collected,o.changed_at,o.parcel_id,0 FROM overrides o
          WHERE NOT EXISTS(SELECT 1 FROM override_events e WHERE e.parcel_id=o.parcel_id
            AND e.origin_id=o.parcel_id AND e.parent_event IS NULL)""")
        self.db.commit()

        # Preserve the old initial display for existing households. Later newly
        # registered numbers append to this independent saved manual order.
        with self.lock, self.db:
            ids = [row[0] for row in self.db.execute("SELECT id FROM phones ORDER BY owner,phone,id")]
            initial = {"mode": "manual", "revision": 0, "manual_ids": ids}
            self.db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('phone_sorting',?)",
                            (json.dumps(initial),))
        self._projection_revision = None
        self._projection_cache = {}
        self._retired_source_cache = OrderedDict()
        self._retired_source_cache_bytes = 0
        self._retired_plan_revision = None

    def encode(self, obj):
        return self.cipher.encrypt(json.dumps(obj, ensure_ascii=False).encode()).decode()

    def decode(self, text):
        return json.loads(self.cipher.decrypt(text.encode())) if text else {}

    def query(self, sql, values=()):
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, values).fetchall()]

    def write(self, sql, values=()):
        with self.lock, self.db:
            return self.db.execute(sql, values)

    def _present_account(self, row, phones, *, secret=False, scope_rows=None):
        row = dict(row)
        scope_revision = row.pop("source_scope_revision", 0)
        payload = row.pop("identity_payload", None)
        version = row.pop("identity_version", -1)
        identity = self.decode(payload) if payload and version == row["credentials_version"] else {}
        row["login_identity"] = present_login_identity(identity, row["phone"],
            phones, confirmed=identity.get("confirmed_by_user") is True)
        row["has_credentials"] = bool(row["credentials"])
        if secret:
            row["credentials"] = self.decode(row["credentials"])
            row["account_identity"] = identity
        else:
            row.pop("credentials")
            row["phone"] = mask_phone(row["phone"])
        if scope_revision:
            scope_rows = scope_rows or []
            row["source_scope_revision"] = scope_revision
            row["source_scopes"] = [{key: source[key] for key in
                ("source_scope", "enabled", "status", "last_attempt", "last_success", "message")}
                for source in scope_rows]
            status, message = query_scope_summary(scope_rows)
            row["source_scope_query"] = {"status": status, "message": message}
        return row

    def account(self, account_id, secret=False):
        with self.lock:
            rows = self.query("SELECT * FROM accounts WHERE id=?", (account_id,))
            if not rows:
                raise KeyError(account_id)
            scopes = (self.source_scopes(account_id) if rows[0]["source_scope_revision"] else None)
            return self._present_account(rows[0], self.query("SELECT id,owner,phone FROM phones"), secret=secret,
                                         scope_rows=scopes)

    def accounts(self):
        # A dashboard/scheduler list needs two reads, not two more SQL queries
        # for every account. Credential ciphertext is never decrypted here.
        with self.lock:
            rows = self.query("SELECT * FROM accounts ORDER BY created_at")
            phones = self.query("SELECT id,owner,phone FROM phones")
            scopes = {}
            if any(row["source_scope_revision"] for row in rows):
                for source in self.query("""SELECT s.*,a.credentials_version AS current_credentials_version,
                  a.auth_state AS current_auth_state,a.auth_version AS current_auth_version,a.status AS current_account_status
                  FROM account_source_scopes s JOIN accounts a ON a.id=s.account_id ORDER BY source_scope"""):
                    source = effective_scope_state(source)
                    scopes.setdefault(source["account_id"], []).append(source)
            return [self._present_account(row, phones, scope_rows=scopes.get(row["id"])) for row in rows]

    @contextmanager
    def _scope_atomic(self):
        """Scope writes compose with an existing caller transaction."""
        if not self.db.in_transaction:
            # SQLite's Python context manager does not begin on SELECT. Lock
            # before reading the revision so another connection cannot update
            # the configuration between the CAS read and its first write.
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.db.rollback()
                raise
            else:
                self.db.commit()
            return
        name = "source_scope_" + secrets.token_hex(6)
        self.db.execute("SAVEPOINT " + name)
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK TO " + name)
            self.db.execute("RELEASE " + name)
            raise
        else:
            self.db.execute("RELEASE " + name)

    def source_scopes(self, account_id, *, _global_override=True):
        rows = self.query("""SELECT s.*,a.credentials_version AS current_credentials_version,
          a.auth_state AS current_auth_state,a.auth_version AS current_auth_version,a.status AS current_account_status
          FROM account_source_scopes s JOIN accounts a ON a.id=s.account_id
          WHERE s.account_id=? ORDER BY source_scope""", (account_id,))
        return [effective_scope_state(row, global_override=_global_override) for row in rows]

    def configure_source_scopes(self, account_id, active_scopes, *, expected_version, expected_scope_revision=0):
        """Opt in explicitly; never changes credentials or account enabled.

        Empty scope means the existing shopping collector. Pausing it preserves
        its own clock and facts while the same account runs another scope.
        """
        active = validate_active_scopes(active_scopes)
        if type(expected_version) is not int or type(expected_scope_revision) is not int:
            raise ValueError("Expected source scope versions are required")
        with self.lock, self._scope_atomic():
            row = self.db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if row is None or row["credentials_version"] != expected_version or row["source_scope_revision"] != expected_scope_revision:
                return False
            if row["provider"] != "pdd":
                raise ValueError("Source scopes currently support PDD only")
            existing = self.source_scopes(account_id)
            if expected_scope_revision and {item["source_scope"] for item in existing if item["enabled"]} == active:
                return {"revision": expected_scope_revision, "active_scopes": sorted(active)}
            for scope in sorted(SOURCE_SCOPES):
                initial_status = (row["status"] if scope == "" and row["status"] not in
                    {"connected", "not_connected", "unknown", "syncing"} else "not_queried")
                self.db.execute("""INSERT INTO account_source_scopes
                  (account_id,source_scope,enabled,status,last_attempt,last_success,message,credentials_version)
                  VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(account_id,source_scope)
                  DO UPDATE SET enabled=excluded.enabled,
                    status=CASE WHEN account_source_scopes.enabled=0 AND excluded.enabled=1
                      THEN 'not_queried' ELSE account_source_scopes.status END,
                    message=CASE WHEN account_source_scopes.enabled=0 AND excluded.enabled=1
                      THEN '查询范围已恢复，等待本轮查询' ELSE account_source_scopes.message END""", (
                    account_id, scope, int(scope in active), initial_status,
                    row["last_attempt"] if scope == "" else None,
                    row["last_success"] if scope == "" else None,
                    row["message"] if scope == "" else "", row["credentials_version"]))
            revision = expected_scope_revision + 1
            self.db.execute("UPDATE accounts SET source_scope_revision=? WHERE id=?", (revision, account_id))
            # Configuration is query state, never proof of successful auth.
            if row["auth_state"] == "authenticated" and row["auth_version"] == row["credentials_version"]:
                status, message = query_scope_summary(self.source_scopes(account_id, _global_override=False))
                self.db.execute("UPDATE accounts SET status=?,message=? WHERE id=?", (status, message, account_id))
            return {"revision": revision, "active_scopes": sorted(active)}

    def scope_failure(self, account_id, source_scope, kind, message, *, expected_version, expected_scope_revision):
        """A module query failure does not automatically revoke global login."""
        scope = validate_source_scope(source_scope)
        if type(expected_version) is not int or type(expected_scope_revision) is not int:
            raise ValueError("Expected source scope versions are required")
        allowed = {"auth_expired", "verification_required", "rate_limited", "schema", "upstream_error", "terms_required", "network_error"}
        if kind not in allowed or not isinstance(message, str):
            raise ValueError("Invalid source scope failure")
        with self.lock, self._scope_atomic():
            current = self.db.execute("SELECT provider,credentials_version,source_scope_revision,enabled,auth_state,auth_version,status FROM accounts WHERE id=?", (account_id,)).fetchone()
            if (current is None or current["provider"] != "pdd" or current["credentials_version"] != expected_version
                    or current["source_scope_revision"] != expected_scope_revision or not expected_scope_revision or not current["enabled"]):
                return False
            if ((current["auth_state"] in {"expired", "verification"} and current["auth_version"] == current["credentials_version"])
                    or current["status"] in AUTH_FAILURE_KINDS | VERIFICATION_FAILURE_KINDS):
                return False
            state = self.db.execute("SELECT enabled FROM account_source_scopes WHERE account_id=? AND source_scope=?", (account_id, scope)).fetchone()
            if state is None or not state["enabled"]:
                return False
            stamp = now()
            self.db.execute("""UPDATE account_source_scopes SET status=?,message=?,last_attempt=?,credentials_version=?
              WHERE account_id=? AND source_scope=?""", (kind, message[:250], stamp, expected_version, account_id, scope))
            status, summary = query_scope_summary(self.source_scopes(account_id, _global_override=False))
            self.db.execute("UPDATE accounts SET status=?,message=?,last_attempt=? WHERE id=?", (status, summary, stamp, account_id))
            return True

    def _phone_sorting_locked(self):
        ids = [row[0] for row in self.db.execute("SELECT id FROM phones ORDER BY rowid")]
        row = self.db.execute("SELECT value FROM settings WHERE key='phone_sorting'").fetchone()
        try:
            saved = json.loads(row[0]) if row else {}
        except (ValueError, TypeError):
            saved = {}
        current = canonical_order(saved, ids)
        if current != saved:
            current["revision"] += 1
            self.db.execute("INSERT INTO settings(key,value) VALUES('phone_sorting',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (json.dumps(current),))
        return current

    def phone_sorting(self):
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            return self._phone_sorting_locked()

    def family_order(self, parcels=None):
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            configuration = self._phone_sorting_locked()
            if parcels is None:
                parcels = self._records("parcel", persist_override_history=False) if configuration["mode"] == "pending_desc" else ()
            return {"phone_sorting": configuration,
                    "phones": sort_phones(self.query("SELECT * FROM phones"), configuration, parcels)}

    def save_phone_sorting(self, mode, revision, phone_ids=None):
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            current = self._phone_sorting_locked()
            updated = changed_order(current, mode, revision, phone_ids)
            self.db.execute("UPDATE settings SET value=? WHERE key='phone_sorting'", (json.dumps(updated),))
            return updated

    def add_account(self, provider, label, owner="", phone=""):
        account_id = secrets.token_hex(8)
        self.write("INSERT INTO accounts(id,provider,label,owner,phone,created_at) VALUES(?,?,?,?,?,?)",
                   (account_id, provider, label, owner, phone, now()))
        self.log(account_id, "info", "账号已添加，等待平台授权")
        return self.account(account_id)

    def import_phones(self, rows):
        """Validate the whole batch before writing; never guess masked numbers.

        Error messages contain row numbers/field names, never submitted values.
        Existing different owners require explicit correction outside this import.
        """
        errors = []
        pending = {}
        duplicates = 0

        def failed():
            return {"ok": False, "created": 0, "updated": 0, "unchanged": 0,
                    "duplicates": duplicates, "row_errors": errors}

        if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
            errors.append({"row": 0, "field": "rows", "message": "每批须提供 1 至 100 行号码记录。"})
            return failed()
        for number, item in enumerate(rows, 1):
            if not isinstance(item, dict):
                errors.append({"row": number, "field": "row", "message": "此行必须包含手机号和所属家人。"})
                continue
            before = len(errors)
            phone = exact_phone(item.get("phone"))
            owner = item.get("owner")
            note = item.get("note")
            if not phone:
                errors.append({"row": number, "field": "phone", "message": "请输入完整大陆手机号，可带 +86；不支持尾号或掩码。"})
            if not isinstance(owner, str) or not 1 <= len(owner.strip()) <= 50:
                errors.append({"row": number, "field": "owner", "message": "所属家人须为 1 至 50 个字符。"})
            if note is not None and (not isinstance(note, str) or len(note.strip()) > 200):
                errors.append({"row": number, "field": "note", "message": "备注须为不超过 200 个字符的文本。"})
            if len(errors) != before:
                continue
            owner = owner.strip()
            note = note.strip() if note is not None else None
            if phone in pending:
                previous = pending[phone]
                if previous[1] != owner:
                    errors.append({"row": number, "field": "owner", "message": "此号码在本批有不同所属家人，请核对后重新导入。"})
                elif previous[2] != note:
                    errors.append({"row": number, "field": "note", "message": "此号码重复出现且备注不同，请合并后重新导入。"})
                else:
                    duplicates += 1
                continue
            pending[phone] = (number, owner, note)
        if errors:
            return failed()
        with self.lock, self.db:
            existing = {}
            for row in self.db.execute("SELECT id,phone,owner,note FROM phones"):
                canonical = exact_phone(row["phone"])
                if canonical in pending:
                    existing.setdefault(canonical, []).append(dict(row))
            for phone, (number, owner, _) in pending.items():
                matches = existing.get(phone, [])
                if len(matches) > 1:
                    errors.append({"row": number, "field": "phone", "message": "号码簿已有此号码的重复记录，请先核对。"})
                elif matches and matches[0]["owner"] != owner:
                    errors.append({"row": number, "field": "owner", "message": "此号码已有不同所属家人，原归属未修改，请先核对号码簿。"})
            if errors:
                return failed()
            counts = {"created": 0, "updated": 0, "unchanged": 0}
            for phone, (_, owner, note) in pending.items():
                matches = existing.get(phone, [])
                if not matches:
                    self.db.execute("INSERT INTO phones(id,owner,phone,note) VALUES(?,?,?,?)",
                                    (secrets.token_hex(8), owner, phone, note or ""))
                    counts["created"] += 1
                    continue
                previous = matches[0]
                final_note = previous["note"] if note is None else note
                if previous["phone"] == phone and previous["note"] == final_note:
                    counts["unchanged"] += 1
                else:
                    self.db.execute("UPDATE phones SET phone=?,note=? WHERE id=?",
                                    (phone, final_note, previous["id"]))
                    counts["updated"] += 1
            return {"ok": True, **counts, "duplicates": duplicates, "row_errors": []}

    def save_credentials(self, account_id, credentials, expected_version=None, *, confirmed=False,
                         account_identity=None, bind_phone_id=None, identity_confirmed=False):
        if type(confirmed) is not bool or confirmed and (not isinstance(credentials, dict) or not credentials):
            raise ValueError("Invalid login confirmation")
        with self.lock, self.db:
            current = self.db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if current is None or expected_version is not None and current["credentials_version"] != expected_version:
                return False
            phone = None
            if bind_phone_id is not None:
                phone = self.db.execute("SELECT * FROM phones WHERE id=?", (bind_phone_id,)).fetchone()
                if phone is None:
                    raise ValueError("Unknown destination phone")
            identity = normalize_identity(account_identity)
            identity["confirmed_by_user"] = identity_confirmed is True
            cursor = self.db.execute("""UPDATE accounts SET credentials=?,credentials_version=credentials_version+1,
              status='connected',message='已授权，等待首次真实查询',auth_state=?,auth_version=credentials_version+1,
              identity_payload=?,identity_version=credentials_version+1 WHERE id=?
              AND (? IS NULL OR credentials_version=?)""",
              (self.encode(credentials), "authenticated" if confirmed else "unknown", self.encode(identity), account_id, expected_version, expected_version))
            if cursor.rowcount and phone is not None:
                self.db.execute("""INSERT INTO account_phone_links(account_id,phone_id,updated_at) VALUES(?,?,?)
                  ON CONFLICT(account_id) DO UPDATE SET phone_id=excluded.phone_id,updated_at=excluded.updated_at""",
                  (account_id, bind_phone_id, now()))
                moved = current["phone"] != phone["phone"]
                self.db.execute("UPDATE accounts SET phone=?,owner=?,label=? WHERE id=?",
                    (phone["phone"], phone["owner"] if moved else current["owner"],
                     f"{phone['owner']} · { {'cainiao':'菜鸟','fengchao':'丰巢','jd':'京东','pdd':'拼多多'}.get(current['provider'],current['provider'])}" if moved else current["label"], account_id))
            return bool(cursor.rowcount)

    def begin_sync(self, account_id, expected_version):
        with self.lock, self.db:
            cursor = self.db.execute("""UPDATE accounts SET status='syncing',last_attempt=?
              WHERE id=? AND credentials_version=? AND enabled=1""", (now(), account_id, expected_version))
            return bool(cursor.rowcount)

    def log(self, account_id, level, message):
        # Messages are controlled summaries, never upstream payloads or exception reprs.
        self.write("INSERT INTO activity(at,account_id,level,message) VALUES(?,?,?,?)",
                   (now(), account_id, level, message[:300]))

    def success(self, account_id, result: SyncResult, expected_version=None, *, expected_scope_revision=None):
        scope = validate_source_scope(getattr(result, "source_scope", ""))
        stamp = now()
        with self.lock, self._scope_atomic():
            current = self.db.execute("SELECT credentials_version,provider,source_scope_revision,enabled FROM accounts WHERE id=?", (account_id,)).fetchone()
            if current is None or (expected_version is not None and current[0] != expected_version):
                return False
            managed = bool(current["source_scope_revision"])
            if scope and (current["provider"] != "pdd" or not managed):
                raise ValueError("Assistant scopes require explicit PDD configuration")
            if managed:
                if (type(expected_version) is not int or type(expected_scope_revision) is not int
                        or current["source_scope_revision"] != expected_scope_revision or not current["enabled"]):
                    return False
                state = self.db.execute("SELECT enabled FROM account_source_scopes WHERE account_id=? AND source_scope=?",
                                        (account_id, scope)).fetchone()
                if state is None or not state["enabled"]:
                    return False
            elif expected_scope_revision not in (None, 0):
                return False
            if scope and type(result.complete) is not bool:
                raise ValueError("Scoped completeness must be explicit")
            if (scope == "assistant_pickup" and result.complete is True
                    and any(p.status == "pending" and pickup_text_terminal(p.status_raw) for p in result.parcels)):
                raise ValueError("Complete pickup inventory contradicts explicit recipient terminal text")
            observations = inventory_observations(result, provider=current["provider"], account_id=account_id,
                credentials_version=current["credentials_version"], scope_revision=current["source_scope_revision"],
                observed_at=stamp)
            observations.update(pickup_text_conflict_observations(result, provider=current["provider"], account_id=account_id,
                credentials_version=current["credentials_version"], scope_revision=current["source_scope_revision"], observed_at=stamp))
            if any(parcel.source_id in observations and (not _complete_tracking(parcel.tracking_number)
                    or _complete_tracking(parcel.tracking_number) == _complete_tracking(parcel.order_id))
                    for parcel in result.parcels):
                raise ValueError("Inventory observations require a complete physical waybill")
            # Validate the complete result before mutating absence or clocks.
            ids = set()
            for parcel in result.parcels:
                if not isinstance(parcel.source_id, str) or not parcel.source_id:
                    raise ValueError("Missing stable source id")
                if managed and parcel.source_id in ids:
                    raise ValueError("Duplicate source id in one result")
                if scope and not parcel.source_id.startswith(scope + ":"):
                    raise ValueError("Source id does not match its declared scope")
                ids.add(parcel.source_id)
            identifiers = sorted(ids)
            for offset in range(0, len(identifiers), 500):
                part = identifiers[offset:offset + 500]
                rows = self.db.execute("SELECT source_scope FROM source_parcels WHERE account_id=? AND source_id IN ("
                                       + ",".join("?" for _ in part) + ")", (account_id, *part)).fetchall()
                if any(row["source_scope"] != scope for row in rows):
                    raise ValueError("A source id cannot change scope")
            # Capture prior presence before a complete list marks missing rows.
            # Otherwise a regressive response would accidentally revoke the
            # last known pending code as though it had already been absent.
            prior_sources = ({row["source_id"]: dict(row) for row in self.db.execute(
                "SELECT source_id,payload,absent,seen_at FROM source_parcels WHERE account_id=? AND source_scope=?", (account_id, scope))}
                if current["provider"] == "fengchao" or result.complete and current["provider"] == "pdd" else {})
            for parcel in result.parcels:
                if parcel.source_id not in observations or parcel.source_id not in prior_sources:
                    continue
                before = self.decode(prior_sources[parcel.source_id]["payload"])
                old_track, new_track = _complete_tracking(before.get("tracking_number")), _complete_tracking(parcel.tracking_number)
                old_carrier, new_carrier = _trace_carrier_key(before.get("carrier")), _trace_carrier_key(parcel.carrier)
                if (old_track and new_track and old_track != new_track
                        or old_carrier and new_carrier and old_carrier != new_carrier
                        or before.get("order_id") and parcel.order_id and before["order_id"] != parcel.order_id):
                    # A reused stable source id cannot overwrite the old
                    # physical identity and then assert native inventory for it.
                    raise ValueError("Inventory source identity changed")
            # Absence is never evidence of collection. Keep the previous record with a warning.
            if result.complete:
                # Always scoped, even after rollback to the legacy empty scope.
                self.db.execute("UPDATE source_parcels SET absent=1 WHERE account_id=? AND source_scope=?", (account_id, scope))
                if current["provider"] == "jd":
                    authoritative = {}
                    for parcel in result.parcels:
                        if isinstance(parcel.order_id, str) and parcel.order_id.strip():
                            authoritative.setdefault(parcel.order_id.strip(), set()).add(parcel.source_id)
                    if authoritative:
                        old_rows = self.db.execute("SELECT source_id,payload FROM source_parcels WHERE account_id=? AND source_scope=?",
                                                   (account_id, scope)).fetchall()
                        for old in old_rows:
                            order = jd_order_id(self.decode(old["payload"]), old["source_id"])
                            if order in authoritative and old["source_id"] not in authoritative[order]:
                                # Explicit replacement, not collection. Keep the
                                # original encrypted history exactly as stored.
                                self.db.execute("UPDATE source_parcels SET superseded=1 WHERE account_id=? AND source_id=?",
                                                (account_id, old["source_id"]))
                elif current["provider"] == "pdd":
                    # PDD has no legacy source-id inference. Only an explicit
                    # parent order plus an actual new waybill can retire that
                    # same account's old order-only projection. Physical
                    # shipments remain visible until their own evidence does.
                    physical_orders = {
                        parcel.order_id.strip() for parcel in result.parcels
                        if isinstance(parcel.order_id, str) and parcel.order_id.strip()
                        and isinstance(parcel.tracking_number, str) and parcel.tracking_number.strip()
                    }
                    if physical_orders:
                        current_sources = {parcel.source_id for parcel in result.parcels}
                        old_rows = self.db.execute("SELECT source_id,payload FROM source_parcels WHERE account_id=? AND source_scope=?",
                                                   (account_id, scope)).fetchall()
                        for old in old_rows:
                            payload = self.decode(old["payload"])
                            explicit_order = payload.get("order_id")
                            if (isinstance(explicit_order, str) and explicit_order.strip() in physical_orders
                                    and record_kind("pdd", payload) == "order"
                                    and old["source_id"] not in current_sources):
                                self.db.execute("UPDATE source_parcels SET superseded=1 WHERE account_id=? AND source_id=?",
                                                (account_id, old["source_id"]))
            for parcel in result.parcels:
                if not parcel.source_id:
                    raise ValueError("Missing stable source id")
                payload = asdict(parcel)
                if current["provider"] == "fengchao":
                    previous = prior_sources.get(parcel.source_id)
                    marker = observe_locker_clock(account_id=account_id, version=current["credentials_version"],
                        incoming=payload, previous=self.decode(previous["payload"]) if previous else None,
                        previous_seen_at=previous["seen_at"] if previous else "", observed_at=stamp,
                        complete=result.complete is True and bool(current["enabled"]),
                        previous_present=previous is not None and previous["absent"] == 0,
                        status_reported=isinstance(parcel, FengchaoParcel)
                            and parcel._locker_status_reported is True)
                    if marker is not None:
                        payload[LOCKER_MARKER] = marker
                if scope:
                    payload["source_scope"] = scope
                if current["provider"] == "pdd":
                    previous = (prior_sources.get(parcel.source_id) if result.complete else self.db.execute(
                        "SELECT payload,absent FROM source_parcels WHERE account_id=? AND source_id=?",
                        (account_id, parcel.source_id)).fetchone())
                    if previous:
                        before = self.decode(previous["payload"])
                        if not result.complete:
                            payload = _pdd_partial_payload(before, payload, bool(previous["absent"]), assistant_scope=scope)
                        elif scope in ASSISTANT_SCOPES:
                            payload = _pdd_partial_payload(before, payload, bool(previous["absent"]), assistant_scope=scope)
                        elif (before.get("order_id") and before.get("order_id") == payload.get("order_id")
                              and _complete_tracking(before.get("tracking_number"))
                              and _complete_tracking(before.get("tracking_number")) == _complete_tracking(payload.get("tracking_number"))):
                            # A complete list is not permission to discard a
                            # proven withdrawal from this same order. Reuse the
                            # guarded same-shipment merge for lifecycle conflicts
                            # and an older/undated response losing a proven end.
                            candidate = _pdd_partial_payload(before, payload, bool(previous["absent"]))
                            prior = _pdd_transport_projection(before)
                            prior_time = _actual_transport_time(prior)
                            incoming_time = _actual_transport_time(payload)
                            physical_regression = (prior.get("status") in {"collected", "pending", "in_transit", "exception"}
                                and (prior.get("status") != "collected" or _pdd_collected_evidence(prior)) and prior_time
                                and (not incoming_time or incoming_time < prior_time)
                                and candidate.get("status") == prior.get("status"))
                            if candidate.get("trace_lifecycle_conflict") or physical_regression:
                                payload = candidate
                # Do not inherit a previous row's observation when this exact
                # result did not explicitly grant it (including same-second
                # complete or partial responses). Old missing rows retain only
                # archived evidence; absent/status/clock fences revoke its use.
                payload.pop(INVENTORY_MARKER, None)
                if parcel.source_id in observations:
                    payload[INVENTORY_MARKER] = observations[parcel.source_id]
                cached_source = self.db.execute("""SELECT s.payload FROM source_parcels s
                  JOIN source_traces t ON t.account_id=s.account_id AND t.source_id=s.source_id
                  WHERE s.account_id=? AND s.source_id=?""", (account_id, parcel.source_id)).fetchone()
                if cached_source:
                    previous_payload = self.decode(cached_source["payload"])
                    old_track = _complete_tracking(previous_payload.get("tracking_number"))
                    new_track = _complete_tracking(payload.get("tracking_number"))
                    old_carrier = _trace_carrier_key(previous_payload.get("carrier"))
                    new_carrier = _trace_carrier_key(payload.get("carrier"))
                    if (old_track and new_track and old_track != new_track
                            or old_carrier and new_carrier and old_carrier != new_carrier):
                        # Stable source IDs are not permission to attach an old
                        # physical shipment's trace to a new waybill/carrier.
                        self.db.execute("DELETE FROM source_traces WHERE account_id=? AND source_id=?",
                                        (account_id, parcel.source_id))
                source_stamp = stamp
                if current["provider"] == "fengchao":
                    prior = prior_sources.get(parcel.source_id)
                    prior_seen = locker_clock(prior["seen_at"]) if prior else None
                    current_seen = locker_clock(stamp)
                    if prior_seen is not None and current_seen is not None and prior_seen > current_seen:
                        # Retain the real prior observation high-water during
                        # wall-clock rollback. Account.last_success still uses
                        # this round's actual stamp, so freshness is withheld
                        # until the clock recovers; no logistics time changes.
                        source_stamp = prior["seen_at"]
                self.db.execute("""INSERT INTO source_parcels(account_id,source_id,payload,seen_at,absent,superseded,source_scope)
                  VALUES(?,?,?,?,0,0,?) ON CONFLICT(account_id,source_id) DO UPDATE SET
                  payload=excluded.payload,seen_at=excluded.seen_at,absent=0,superseded=0""",
                                (account_id, parcel.source_id, self.encode(payload), source_stamp, scope))
            warning = "；".join(result.warnings)[:250]
            status = "ready" if result.complete else "partial"
            if managed:
                self.db.execute("""UPDATE account_source_scopes SET status=?,message=?,last_attempt=?,last_success=?,credentials_version=?,success_revision=?
                  WHERE account_id=? AND source_scope=?""", (status, warning or "联网查询成功", stamp, stamp, current[0], expected_scope_revision, account_id, scope))
                status, warning = query_scope_summary(self.source_scopes(account_id, _global_override=False))
            parcel_count = sum(record_kind(current["provider"], asdict(p)) == "parcel" for p in result.parcels)
            self.db.execute("""UPDATE accounts SET status=?,message=?,last_attempt=?,last_success=?,parcel_count=?,
              auth_state='authenticated',auth_version=? WHERE id=?""",
                            (status, warning or "联网查询成功", stamp, stamp, parcel_count, current[0], account_id))
            if result.credentials:
                self.db.execute("UPDATE accounts SET credentials=? WHERE id=?", (self.encode(result.credentials), account_id))
            if result.account_identity is not None:
                identity = normalize_identity(result.account_identity)
                if any(identity[k] for k in ("provider_account_id", "alias", "phone_verified_full", "phone_masked")):
                    old = self.db.execute("SELECT identity_payload,identity_version FROM accounts WHERE id=?", (account_id,)).fetchone()
                    previous = self.decode(old[0]) if old[0] and old[1] == current[0] else {}
                    same = (identity["provider_account_id"] and identity["provider_account_id"] == previous.get("provider_account_id"))
                    if same:
                        # Weaker subsequent observations cannot erase an OTP proof.
                        if not identity["phone_verified_full"] and previous.get("phone_verified_full"):
                            identity.update(phone_verified_full=previous["phone_verified_full"],
                                            phone_masked=previous.get("phone_masked", ""), evidence=previous["evidence"])
                        identity["confirmed_by_user"] = previous.get("confirmed_by_user") is True
                    self.db.execute("UPDATE accounts SET identity_payload=?,identity_version=? WHERE id=?",
                                    (self.encode(identity), current[0], account_id))
            self.db.execute("INSERT INTO activity(at,account_id,level,message) VALUES(?,?,?,?)",
                            (stamp, account_id, "info" if result.complete else "warning",
                             f"联网查询返回 {len(result.parcels)} 条记录" + ("，部分数据待核对" if not result.complete else "")))
        return True

    def failure(self, account_id, kind, message, expected_version=None, credentials_update=None):
        with self.lock, self._scope_atomic():
            current = self.db.execute("SELECT credentials_version,source_scope_revision FROM accounts WHERE id=?", (account_id,)).fetchone()
            if current is None or (expected_version is not None and current[0] != expected_version):
                return False
            self.db.execute("UPDATE accounts SET status=?,message=?,last_attempt=? WHERE id=?", (kind, message[:250], now(), account_id))
            auth_state = ("expired" if kind in AUTH_FAILURE_KINDS else
                          "verification" if kind in VERIFICATION_FAILURE_KINDS else None)
            if auth_state is not None:
                self.db.execute("UPDATE accounts SET auth_state=?,auth_version=? WHERE id=?",
                                (auth_state, current[0], account_id))
            if current["source_scope_revision"]:
                # An account-wide failed query cannot leave another scope's
                # old ready flag looking freshly verified after recovery.
                self.db.execute("""UPDATE account_source_scopes SET status='not_queried',
                  message='平台查询异常，等待本范围重新核验' WHERE account_id=?""", (account_id,))
            # A verified response can rotate authorization before a later page
            # fails. Save only that session, in the same generation-checked
            # transaction; the parcel snapshot and error state stay intact.
            if isinstance(credentials_update, dict) and credentials_update:
                self.db.execute("UPDATE accounts SET credentials=? WHERE id=?",
                                (self.encode(credentials_update), account_id))
            self.db.execute("INSERT INTO activity(at,account_id,level,message) VALUES(?,?,?,?)",
                            (now(), account_id, "warning", message[:300]))
        return True

    def trace_cache(self, account_id, source_id):
        rows = self.query("SELECT payload,fetched_at FROM source_traces WHERE account_id=? AND source_id=?",
                          (account_id, source_id))
        return {"events": self.decode(rows[0]["payload"]), "fetched_at": rows[0]["fetched_at"]} if rows else None

    def save_trace(self, account_id, source_id, events, expected_version):
        if (not isinstance(events, list) or not events or len(events) > 2000
                or not all(isinstance(e, dict) and isinstance(e.get("text"), str) and e["text"].strip()
                           and isinstance(e.get("time", ""), str) for e in events)):
            raise ValueError("Invalid trace events")
        with self.lock, self.db:
            row = self.db.execute("SELECT credentials_version,provider,label FROM accounts WHERE id=?", (account_id,)).fetchone()
            source = self.db.execute("SELECT superseded FROM source_parcels WHERE account_id=? AND source_id=?",
                                     (account_id, source_id)).fetchone()
            if row is None or row[0] != expected_version or source is None or source[0]:
                return False
            previous = self.db.execute("SELECT payload FROM source_traces WHERE account_id=? AND source_id=?",
                                       (account_id, source_id)).fetchone()
            old_events = self.decode(previous["payload"]) if previous else []
            # A later fetch may return only part of the same source's
            # timeline. Keep actual older nodes, including withdrawals;
            # a new fetch time alone cannot revoke their evidence. Coalesce
            # the same physical node so a newly supplied source label is not
            # contradicted by its older, label-less copy at the same instant.
            events = merge_source_events([{
                "provider": row["provider"], "account_id": account_id,
                "source_id": source_id, "account_label": row["label"],
                "events": [*old_events, *events],
            }])
            if len(events) > 2000:
                raise ValueError("Trace history exceeds safe limit")
            self.db.execute("""INSERT INTO source_traces(account_id,source_id,payload,fetched_at) VALUES(?,?,?,?)
              ON CONFLICT(account_id,source_id) DO UPDATE SET payload=excluded.payload,fetched_at=excluded.fetched_at""",
                            (account_id, source_id, self.encode(events), now()))
        return True

    def pdd_waybill_detail(self, account_id, source_id, tracking_number):
        rows = self.query("""SELECT * FROM pdd_waybill_details WHERE account_id=? AND source_id=? AND tracking_number=?""",
                          (account_id, source_id, tracking_number))
        if not rows:
            return None
        return {**self.decode(rows[0]["payload"]), "fetched_at": rows[0]["fetched_at"]}

    def save_pdd_waybill_detail(self, account_id, source_id, tracking_number, carrier, result, version, revision):
        events = _supplement_events(result["events"]) if result["events"] else []
        with self.lock, self._scope_atomic():
            bound = self.db.execute("""SELECT s.payload FROM source_parcels s
              JOIN accounts a ON a.id=s.account_id
              JOIN account_source_scopes sc ON sc.account_id=s.account_id AND sc.source_scope=s.source_scope
              WHERE s.account_id=? AND s.source_id=? AND a.provider='pdd' AND a.enabled=1
                AND a.credentials_version=? AND a.source_scope_revision=?
                AND sc.enabled=1 AND s.absent=0 AND s.superseded=0
                AND s.source_scope IN ('assistant_pickup','assistant_receive')""",
              (account_id, source_id, version, revision)).fetchone()
            if not bound:
                return False
            record = self.decode(bound["payload"])
            if (_complete_tracking(record.get("tracking_number")) != tracking_number
                    or _trace_carrier_key(record.get("carrier")) != _trace_carrier_key(carrier)):
                return False
            prior = self.pdd_waybill_detail(account_id, source_id, tracking_number) or {}
            # Partial provider responses cannot delete an earlier real trace.
            payload = {"alias": result["alias"], "carrier_ref": result["carrier_ref"],
                       "events": _supplement_events([*prior.get("events", []), *events]) if prior.get("events") or events else []}
            self.db.execute("""INSERT INTO pdd_waybill_details(account_id,source_id,tracking_number,carrier,payload,fetched_at)
              VALUES(?,?,?,?,?,?) ON CONFLICT(account_id,source_id) DO UPDATE
              SET tracking_number=excluded.tracking_number,carrier=excluded.carrier,payload=excluded.payload,
                  fetched_at=excluded.fetched_at""",
              (account_id, source_id, tracking_number, _trace_carrier_key(carrier), self.encode(payload), now()))
            return True

    def supplemental_trace_cache(self, parcel_id):
        """Return a still-bound historical supplement without requiring a new login."""
        with self.lock:
            rows = self.query("SELECT * FROM parcel_trace_supplements WHERE parcel_id=?", (parcel_id,))
            if not rows:
                return None
            row = rows[0]
            parcels = self._records("parcel", persist_override_history=False)
            parcel = next((p for p in parcels if p["id"] == parcel_id), None)
            anchors = {(r["account_id"], r["source_id"]): r for r in self.query(
                "SELECT account_id,source_id,superseded FROM source_parcels")}
            accounts = {r["id"]: r for r in self.query("SELECT id,provider,label FROM accounts")}
            carriers = {p["carrier"] for p in parcels if p["tracking_number"] == row["tracking_number"] and p["carrier"]}
            if not _supplement_matches(row, parcel, anchors, accounts, carriers):
                return None
            try:
                events = _supplement_events(self.decode(row["payload"]))
            except (InvalidToken, ValueError, TypeError):
                return None
            return {"events": events,
                    **{key: row[key] for key in ("fetched_at", "query_account_id", "tracking_number", "carrier",
                                                "anchor_account_id", "anchor_source_id")}}

    def save_supplemental_trace(self, parcel_id, tracking_number, carrier, anchor_account_id,
                                anchor_source_id, query_account_id, events, expected_version):
        events = _supplement_events(events)
        if (not isinstance(expected_version, int) or isinstance(expected_version, bool)
                or expected_version < 0 or not _complete_tracking(tracking_number)
                or not isinstance(carrier, str) or not carrier.strip()
                or not all(isinstance(value, str) and value and len(value) <= 512 for value in
                           (parcel_id, anchor_account_id, anchor_source_id, query_account_id))):
            return False
        binding = {"parcel_id": parcel_id, "tracking_number": _complete_tracking(tracking_number),
                   "carrier": carrier.strip(), "anchor_account_id": anchor_account_id,
                   "anchor_source_id": anchor_source_id, "query_account_id": query_account_id}
        with self.lock, self.db:
            # Reserve the SQLite snapshot before identity/CAS checks. The read
            # projection below skips ledger maintenance and cannot commit early.
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            query = self.db.execute("SELECT * FROM accounts WHERE id=?", (query_account_id,)).fetchone()
            if (query is None or query["provider"] != "cainiao" or not query["enabled"]
                    or not query["credentials"] or query["credentials_version"] != expected_version):
                return False
            parcels = self._records("parcel", persist_override_history=False)
            parcel = next((p for p in parcels if p["id"] == parcel_id), None)
            anchors = {(r["account_id"], r["source_id"]): r for r in self.query(
                "SELECT account_id,source_id,superseded FROM source_parcels")}
            carriers = {p["carrier"] for p in parcels if p["tracking_number"] == binding["tracking_number"] and p["carrier"]}
            if not _supplement_matches(binding, parcel, anchors, {query_account_id: dict(query)}, carriers):
                return False
            prior = self.db.execute("SELECT * FROM parcel_trace_supplements WHERE parcel_id=?", (parcel_id,)).fetchone()
            if prior and all(prior[key] == binding[key] for key in binding):
                try:
                    old_events = _supplement_events(self.decode(prior["payload"]))
                except (InvalidToken, ValueError, TypeError):
                    old_events = []
                # A shorter response is not evidence that earlier real nodes
                # ceased to exist. Do not relabel history from another query
                # account/anchor as if this binding had observed it.
                merged = {(event["time"], event["text"]): event for event in [*old_events, *events]}
                if len(merged) > 2000:
                    raise ValueError("Invalid supplemental trace events")
                events = list(merged.values())
            self.db.execute("""INSERT INTO parcel_trace_supplements
              (parcel_id,tracking_number,carrier,anchor_account_id,anchor_source_id,query_account_id,payload,fetched_at)
              VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(parcel_id) DO UPDATE SET
              tracking_number=excluded.tracking_number,carrier=excluded.carrier,
              anchor_account_id=excluded.anchor_account_id,anchor_source_id=excluded.anchor_source_id,
              query_account_id=excluded.query_account_id,payload=excluded.payload,fetched_at=excluded.fetched_at""",
                            (*[binding[key] for key in ("parcel_id", "tracking_number", "carrier", "anchor_account_id",
                                                       "anchor_source_id", "query_account_id")], self.encode(events), now()))
        return True

    def mobile_report_snapshot(self):
        """One consistent merged snapshot, without decrypted account secrets.

        Release the reentrant store lock before font loading/image generation.
        Rendering never queries providers or holds SQLite locks during IO.
        """
        with self.lock:
            return {"parcels": self.parcels(), "accounts": self.accounts()}

    def add_manual_pickup(self, *, code, location, phone_id="", title=""):
        """Store an explicit household pickup outside provider source state."""
        code, location, title = (value.strip() for value in (code, location, title))
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 -]{0,39}", code)
                or code.casefold() in {"needsms", "null", "none", "unknown", "undefined", "true", "false", "0"}):
            raise ValueError("请填写实际取件码")
        if not location or len(location) > 120 or len(title) > 100 or re.search(r"[\x00-\x1f\x7f]", location + title):
            raise ValueError("请核对取件地点和物品名称")
        fields = {"code": code, "location": location, "phone_id": phone_id, "title": title}
        # Match an exact repeat click only within the manual list. No platform
        # waybill, status, or prior manual receipt is updated by this operation.
        fingerprint = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        with self.lock, self.db:
            if phone_id and not self.db.execute("SELECT 1 FROM phones WHERE id=?", (phone_id,)).fetchone():
                raise ValueError("这个家人号码已移除，请重新选择")
            existing = self.db.execute(
                "SELECT id FROM manual_pickups WHERE fingerprint=? AND collected_at=''", (fingerprint,)).fetchone()
            if existing:
                return existing["id"], False
            item_id = "manual-" + secrets.token_hex(12)
            self.db.execute("INSERT INTO manual_pickups(id,fingerprint,payload,created_at) VALUES(?,?,?,?)",
                            (item_id, fingerprint, self.encode(fields), now()))
            return item_id, True

    def _manual_pickup_records(self):
        rows = self.query("SELECT * FROM manual_pickups ORDER BY created_at DESC")
        if not rows:
            return []
        phones = {row["id"]: row for row in self.query("SELECT id,owner,phone FROM phones")}
        records = []
        for row in rows:
            fields = self.decode(row["payload"])
            person = phones.get(fields["phone_id"])
            collected = bool(row["collected_at"])
            action = {"kind": "none", "label": "本人确认已取", "reason": "此取件码由家人手动添加。"} if collected else {
                      "kind": "ready", "label": "手动待取", "reason": "此取件码由家人手动添加。"}
            records.append({
                "id": row["id"], "provider": "manual", "record_kind": "parcel", "title": fields["title"],
                "carrier": "手动添加", "tracking_number": "", "tracking_number_complete": False,
                "pickup_code": "" if collected else fields["code"], "location": fields["location"],
                "status": "collected" if collected else "pending", "status_raw": action["label"],
                "pickup_action": action, "events": [], "order_events": [],
                "owner": person["owner"] if person else "家人", "phone": mask_phone(person["phone"]) if person else "",
                "recipient_phone_ids": [person["id"]] if person else [], "collected_at": row["collected_at"],
                "seen_at": row["created_at"], "updated_at": row["created_at"], "absent": False,
                "manual_collected": collected, "manual_collected_at": row["collected_at"],
                "sources": [], "pickup_code_sources": [], "query_suspended": False,
                "needs_review": False, "status_conflict": False, "carrier_conflict": False,
                "owner_conflict": False, "pickup_code_conflict": False, "pickup_code_needs_review": False,
                "manual_override_needs_review": False,
            })
        return records

    def parcels(self):
        # Keep current alias evidence consistent with this parcel projection.
        with self.lock:
            return timely_locker_records(self._cached_records("parcel"), as_of=now())

    def orders(self):
        """Order-only information has its own projection, never pickup status."""
        with self.lock:
            return self._cached_records("order")

    def _projection_token(self):
        # total_changes sees this connection's writes, including direct SQL;
        # data_version also detects maintenance by another SQLite connection.
        return (self.db.total_changes, self.db.execute("PRAGMA data_version").fetchone()[0],
                read_query_source_plan(self.root)[1])

    def _cached_records(self, kind):
        def build(*, persist_override_history):
            records = self._records(kind, persist_override_history=persist_override_history)
            if kind == "parcel":
                return self._manual_pickup_records() + records
            return records

        # Never publish an uncommitted transaction into the process cache: a
        # rollback would otherwise leave a projection that was never durable.
        if self.db.in_transaction:
            return build(persist_override_history=False)
        before = self._projection_token()
        if before != self._projection_revision:
            self._projection_cache.clear()
            self._projection_revision = before
        cached = self._projection_cache.get(kind)
        if cached is not None:
            # JSON decoding makes a fully independent graph for callers that
            # add phone/location/UI metadata. No caller can mutate our cache.
            return json.loads(cached)
        records = build(persist_override_history=True)
        after = self._projection_token()
        # _records may maintain proven override-alias lineage itself. Cache
        # its completed revision, but not a concurrent external DB revision.
        if before[1:] == after[1:] and not self.db.in_transaction:
            if after != self._projection_revision:
                self._projection_cache.clear()
                self._projection_revision = after
            blob = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(blob) <= self.PROJECTION_CACHE_BYTES:
                occupied = sum(len(value) for key, value in self._projection_cache.items() if key != kind)
                if occupied + len(blob) > self.PROJECTION_CACHE_BYTES and kind == "parcel":
                    self._projection_cache.clear()
                    occupied = 0
                if occupied + len(blob) <= self.PROJECTION_CACHE_BYTES:
                    self._projection_cache[kind] = blob
        return records

    def account_history(self, account_id):
        """Read only this source account on demand, outside live pickup views.

        Disabled credentials and all source ciphertext stay in the database;
        history is not polling work and cannot write override lineage, invent
        absence, or turn an old pickup code into a current instruction.
        """
        with self.lock:
            if not self.query("SELECT id FROM accounts WHERE id=?", (account_id,)):
                raise KeyError(account_id)
            result = {}
            for kind, name in (("parcel", "parcels"), ("order", "orders")):
                records = self._records(kind, persist_override_history=False,
                                        account_id=account_id, include_disabled=True)
                for record in records:
                    record.update(history_only=True, current_pickup=False)
                    record["pickup_code_sources"] = [{**source, "eligible": False, "fallback_eligible": False}
                                                     for source in record.get("pickup_code_sources", [])]
                result[name] = records
            return {"history_only": True, "account_id": account_id, **result}

    def place_aliases(self):
        """Separate local display preferences; never rewrite parcel sources."""
        with self.lock:
            rows = self.query("SELECT * FROM place_aliases ORDER BY created_at,id")
            for row in rows:
                row["aliases"] = json.loads(row["aliases"])
            validate_groups(rows)
            return rows

    def save_place_alias(self, body, group_id=""):
        with self.lock, self.db:
            existing = self.place_aliases()
            if group_id and not any(row["id"] == group_id for row in existing):
                return None
            data = validate_group(body, existing, group_id)
            timestamp = now()
            if group_id:
                self.db.execute("UPDATE place_aliases SET display_name=?,aliases=?,updated_at=? WHERE id=?",
                                (data["display_name"], json.dumps(data["aliases"], ensure_ascii=False), timestamp, group_id))
            else:
                group_id = secrets.token_hex(16)
                self.db.execute("INSERT INTO place_aliases VALUES(?,?,?,?,?)",
                                (group_id, data["display_name"], json.dumps(data["aliases"], ensure_ascii=False), timestamp, timestamp))
            return next(row for row in self.place_aliases() if row["id"] == group_id)

    def delete_place_alias(self, group_id):
        with self.lock, self.db:
            return self.db.execute("DELETE FROM place_aliases WHERE id=?", (group_id,)).rowcount == 1

    def set_collected(self, parcel_id, collected):
        """Validate current identity and record one user action under one lock."""
        with self.lock:
            if isinstance(parcel_id, str) and parcel_id.startswith("manual-"):
                try:
                    return self.write("""UPDATE manual_pickups SET collected_at=
                        CASE WHEN ? AND collected_at<>'' THEN collected_at ELSE ? END WHERE id=?""",
                                      (collected, now() if collected else "", parcel_id)).rowcount == 1
                except sqlite3.IntegrityError:
                    raise ValueError("同一取件信息已有待取记录") from None
            if parcel_id not in {parcel["id"] for parcel in self._records("parcel")}:
                return False
            self.write("""INSERT INTO overrides(parcel_id,collected,changed_at) VALUES(?,?,?)
              ON CONFLICT(parcel_id) DO UPDATE SET collected=excluded.collected,changed_at=excluded.changed_at""",
                       (parcel_id, int(collected), now()))
            return True

    def _override_history(self, compatibility, overrides):
        """Persist only cancellation lineage across proven identity changes.

        Active aliases are rebuilt from the current unambiguous projection.
        Historical cancellations remain on their old exact targets after a
        split; positive actions never travel through this history.
        """
        pairs = {(current, alias) for current, evidence in compatibility.items()
                 for alias in evidence["safe"] if alias in overrides}
        with self.lock, self.db:
            existing = {(row[0], row[1]) for row in self.db.execute("SELECT parcel_id,alias_id FROM override_aliases")}
            if pairs != existing:
                self.db.execute("DELETE FROM override_aliases")
                self.db.executemany("INSERT INTO override_aliases(parcel_id,alias_id) VALUES(?,?)", sorted(pairs))
            # Backfill a cancellation when an identity becomes provably related
            # only after the user undid it (also covers pre-migration undos).
            for current, evidence in compatibility.items():
                members = {current} | {alias for alias in evidence["safe"] if alias in overrides}
                if len(members) < 2:
                    continue
                placeholders = ",".join("?" for _ in members)
                cancellations = list(self.db.execute(
                    f"SELECT * FROM override_events WHERE collected=0 AND parcel_id IN ({placeholders})", tuple(members)))
                for event in cancellations:
                    root = event["parent_event"] or event["id"]
                    for target in members - {event["parcel_id"], event["origin_id"]}:
                        self.db.execute("""INSERT OR IGNORE INTO override_events
                          (parcel_id,collected,changed_at,origin_id,parent_event,ordered) VALUES(?,0,?,?,?,?)""",
                                        (target, event["changed_at"], event["origin_id"], root, event["ordered"]))
            return [dict(row) for row in self.db.execute("SELECT * FROM override_events ORDER BY id")]

    def _normalized_source(self, row, cached, *, retired=False):
        key = None
        if retired:
            digest = hashlib.sha256()
            for value in (row["provider"], row["payload"], cached["payload"] if cached else "",
                          cached["fetched_at"] if cached else "", str(bool(row.get("absent"))), row.get("seen_at") or "",
                          str(row["current_credentials_version"])):
                digest.update(value.encode("utf-8"))
                digest.update(b"\x00")
            key = digest.digest()
            value = self._retired_source_cache.get(key)
            if value is not None:
                self._retired_source_cache.move_to_end(key)
                return json.loads(value)
        parcel = self.decode(row["payload"])
        locker_marker = parcel.pop(LOCKER_MARKER, None)
        parcel.pop("_locker_status_reported", None)
        parcel.pop("_locker_clock", None)
        if row["provider"] == "fengchao":
            validated = validated_observation(locker_marker, account_id=row["account_id"],
                version=row["current_credentials_version"], parcel=parcel, seen_at=row["seen_at"])
            if validated is not None:
                parcel["_locker_clock"] = validated
        # Derived permissions come only from this row and its fenced marker.
        # Older or imported payload fields cannot grant current stock/closure.
        for flag in ("_current_inventory", "_scope_text_conflict", "_historical_inventory_removed",
                     "_inventory_historical_taken", "_current_inventory_removed", "_current_inventory_removed_at"):
            parcel.pop(flag, None)
        observation = parcel.pop(INVENTORY_MARKER, None)
        current_inventory = inventory_observation_is_current(row, observation)
        text_conflict = inventory_observation_is_text_conflict(row, observation)
        if row.get("source_scope") in ASSISTANT_SCOPES:
            parcel["source_scope"] = row["source_scope"]
        else:
            parcel.pop("source_scope", None)
        if cached:
            parcel["events"] = list(parcel.get("events") or []) + self.decode(cached["payload"])
            parcel["trace_refreshed_at"] = cached["fetched_at"]
        parcel = (_pdd_transport_projection(parcel) if row["provider"] == "pdd"
                  else _carrier_transport_projection(row["provider"], parcel))
        if inventory_observation_matches_source(row, observation):
            # The controlled marker records former full pickup membership.
            # Only a later complete sweep of this exact scope can set absent;
            # partial/failure/auth/config changes never manufacture that fact.
            # Its historical role cannot grant a current code/fold permission.
            if (observation["basis"] == INVENTORY_BASIS and row.get("absent")
                    and row.get("seen_at") == observation["observed_at"]
                    and not pickup_text_terminal(observation["pending"]["status_raw"])):
                parcel["_historical_inventory_removed"] = True
            # Preserve a terminal fact even if a later full native inventory
            # omits this row. The archival marker itself grants no freshness.
            parcel["_inventory_historical_taken"] = bool(parcel.get("status") == "collected"
                and _pdd_collected_evidence(parcel) and parcel_event_timestamp(parcel.get("collected_at")))
        if current_inventory:
            parcel.update(observation["pending"], status="pending", collected_at="", _current_inventory=True)
        elif text_conflict:
            parcel.update(observation["pending"], status="pending", collected_at="", _scope_text_conflict=True)
        if inventory_observation_was_removed(row, observation):
            parcel["_current_inventory_removed"] = True
            parcel["_current_inventory_removed_at"] = row["scope_last_success"]
        if row["provider"] == "pdd" and row.get("source_scope") in ASSISTANT_SCOPES:
            # Older encrypted assistant rows can contain a native display
            # label in pick_code. Compare the explicit code, while leaving
            # that stored observation and its original logistics untouched.
            parcel["pickup_code"] = normalize_assistant_pickup_code(parcel.get("pickup_code"))
        if key is not None:
            value = json.dumps(parcel, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(value) <= self.RETIRED_NORMALIZATION_CACHE_BYTES:
                while self._retired_source_cache and self._retired_source_cache_bytes + len(value) > self.RETIRED_NORMALIZATION_CACHE_BYTES:
                    _, old = self._retired_source_cache.popitem(last=False)
                    self._retired_source_cache_bytes -= len(old)
                self._retired_source_cache[key] = value
                self._retired_source_cache_bytes += len(value)
        return parcel

    def _records(self, kind, *, persist_override_history=True, account_id=None, include_disabled=False):
        if include_disabled and account_id is None:
            raise ValueError("Historical reads require one explicit account")
        conditions, values = ["s.superseded=0"], []
        retired_ids = frozenset()
        if account_id is None:
            retired_ids, plan_revision = read_query_source_plan(self.root)
            if plan_revision != self._retired_plan_revision:
                self._retired_source_cache.clear()
                self._retired_source_cache_bytes = 0
                self._retired_plan_revision = plan_revision
        if not include_disabled:
            if retired_ids:
                conditions.append("(a.enabled=1 OR a.id IN (" + ",".join("?" for _ in retired_ids) + "))")
                values.extend(sorted(retired_ids))
            else:
                conditions.append("a.enabled=1")
        if account_id is not None:
            conditions.append("a.id=?")
            values.append(account_id)
        rows = self.query("""SELECT s.*,a.provider,a.label,a.owner,a.phone,a.status AS account_status,a.enabled AS account_enabled,
          a.last_success,a.credentials_version AS current_credentials_version,a.auth_state AS current_auth_state,
          a.auth_version AS current_auth_version,a.source_scope_revision AS current_scope_revision,
          sc.enabled AS scope_enabled,sc.status AS scope_status,
          sc.credentials_version AS scope_credentials_version,sc.last_success AS scope_last_success,
          sc.success_revision AS scope_success_revision
          FROM source_parcels s JOIN accounts a ON a.id=s.account_id
          LEFT JOIN account_source_scopes sc ON sc.account_id=s.account_id AND sc.source_scope=s.source_scope
          WHERE """ + " AND ".join(conditions), tuple(values))
        records = []
        trace_rows = {(r["account_id"], r["source_id"]): r for r in self.query(
            "SELECT * FROM source_traces" + (" WHERE account_id=?" if account_id is not None else ""),
            (account_id,) if account_id is not None else ())}
        phone_rows = self.query("SELECT id,phone,owner FROM phones")
        phone_owners = {exact_phone(p["phone"]): p["owner"] for p in phone_rows
                        if exact_phone(p["phone"])}
        phone_ids = {}
        for phone in phone_rows:
            number = exact_phone(phone["phone"])
            if number:
                phone_ids.setdefault(number, set()).add(phone["id"])
        aliases = {"sf": "顺丰", "shunfeng": "顺丰", "顺丰速运": "顺丰", "顺丰快递": "顺丰",
                   "jd": "京东", "jdl": "京东", "jingdong": "京东", "京东物流": "京东", "京东快递": "京东",
                   "yt": "圆通", "yuantong": "圆通", "圆通速递": "圆通", "圆通快递": "圆通",
                   "zto": "中通", "zhongtong": "中通", "中通快递": "中通", "中通速递": "中通",
                   "sto": "申通", "shentong": "申通", "申通快递": "申通",
                   "yunda": "韵达", "韵达快递": "韵达", "jtexpress": "极兔", "极兔速递": "极兔",
                   "j&t": "极兔", "jt": "极兔", "极兔快递": "极兔"}
        unknown_carriers = {"", "未知", "未知快递", "承运商待确认", "其他", "其它", "其他快递", "其它快递",
                            "待确认", "暂无", "unknown", "other", "none", "null"}
        legacy_unknown_labels = {variant for label in unknown_carriers for variant in (label, label.upper(), label.title())}
        known = {}
        for row in rows:
            scope_suspended = (row["scope_enabled"] == 0
                or bool(row["source_scope"] and row["scope_enabled"] is None))
            suspended = bool(row["account_id"] in retired_ids and not row["account_enabled"] or scope_suspended)
            if row["scope_enabled"] is not None:
                effective = effective_scope_state({"status": row["scope_status"], "credentials_version": row["scope_credentials_version"],
                    "current_credentials_version": row["current_credentials_version"], "current_auth_state": row["current_auth_state"],
                    "current_auth_version": row["current_auth_version"], "current_account_status": row["account_status"]})
                row["account_status"] = effective["status"]
                row["scope_status"] = effective["status"]
                row["last_success"] = row["scope_last_success"]
            cached = trace_rows.get((row["account_id"], row["source_id"]))
            p = self._normalized_source(row, cached, retired=suspended)
            p["query_suspended"] = suspended
            # Authentication belongs to this read and credential version, never
            # to a decrypted payload or cached projection of an earlier login.
            p["_pickup_auth_current"] = bool(row["account_enabled"] == 1
                and row["current_auth_state"] == "authenticated"
                and row["current_auth_version"] == row["current_credentials_version"])
            if row["scope_enabled"] is not None or row["source_scope"]:
                p["source_scope"] = row["source_scope"]
                p["source_scope_enabled"] = row["scope_enabled"] == 1
                p["source_scope_status"] = "paused" if suspended else row["scope_status"] or "not_queried"
            if record_kind(row["provider"], p) != kind:
                continue
            p["record_kind"] = kind
            p["order_id"] = jd_order_id(p, row["source_id"]) if row["provider"] == "jd" else p.get("order_id", "")
            p["order_events"] = p.get("order_events") if isinstance(p.get("order_events"), list) else []
            if kind == "order":
                # Keep legacy information visible as order history, while the
                # encrypted original remains unchanged in source_parcels.
                legacy_events = p.get("events") if isinstance(p.get("events"), list) else []
                p["order_events"] = [*p["order_events"], *legacy_events]
                p["events"] = []
                p["status"] = "unknown"
                p["collected_at"] = ""
                p["pickup_code"] = ""
            track = "".join(str(p.get("tracking_number") or "").upper().split())
            # A masked suffix is display information, not a physical identity.
            # Do not use phone equality, a pickup code, or similar events to
            # compensate for a missing complete waybill.
            complete_track = bool(_complete_tracking(track))
            carrier = str(p.get("carrier") or "").strip()
            carrier = aliases.get(carrier.lower(), carrier)
            legacy_carrier = carrier
            if carrier.lower() in unknown_carriers:
                carrier = ""
            records.append((row, p, track, carrier, complete_track, legacy_carrier))
        if not include_disabled and (retired_ids or any(p.get("query_suspended") for _, p, *_ in records)):
            # Keep every nonterminal cached source. Also keep retired terminal
            # evidence for a waybill still present elsewhere: dropping that
            # evidence could resurrect a parcel which was already taken.
            live_tracks = {track for row, p, track, _, complete, _ in records
                           if complete and (not p["query_suspended"] or p["status"] != "collected")}
            records = [item for item in records if not item[1]["query_suspended"]
                       or kind == "parcel" and (item[1]["status"] != "collected" or item[2] in live_tracks)]
        for _, _, track, carrier, complete_track, _ in records:
            if complete_track and carrier:
                known.setdefault(track, set()).add(carrier)
        groups = {}
        override_compatibility = {}
        for row, p, track, carrier, complete_track, legacy_carrier in records:
            candidates = known.get(track, set()) if complete_track else set()
            carrier_conflict = bool(complete_track and not carrier and len(candidates) > 1)
            if complete_track and not carrier and len(candidates) == 1:
                carrier = next(iter(known[track]))
            # PDD can report one real shipment under several parent orders
            # without returning its carrier yet. Keep this fallback bounded
            # to that account and an exact complete waybill; it is never an
            # unknown-carrier identity shared with another account/platform.
            pdd_scoped_identity = (f"pdd_unknown|{row['account_id']}|{track}"
                                   if kind == "parcel" and row["provider"] == "pdd" and complete_track else "")
            pdd_scoped_group = bool(pdd_scoped_identity and not candidates)
            identity = (f"order|{row['account_id']}|{p['order_id'] or p['source_id']}" if kind == "order"
                        else f"{carrier}|{track}" if complete_track and carrier
                        else pdd_scoped_identity if pdd_scoped_group else f"{row['account_id']}|{p['source_id']}")
            parcel_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
            compatibility = override_compatibility.setdefault(parcel_id, {"safe": set(), "unresolved": set()})
            if kind == "parcel":
                source_identity = f"{row['account_id']}|{p['source_id']}"
                legacy_identity = f"{legacy_carrier}|{track}" if track else source_identity
                legacy_ids = {hashlib.sha256(value.encode()).hexdigest()[:24] for value in (source_identity, legacy_identity)} - {parcel_id}
                if complete_track:
                    # The same source may now report a real carrier after it
                    # previously used an unknown label. These bounded legacy
                    # labels contain no competing known carrier; the full
                    # waybill must still resolve to exactly one current group.
                    legacy_ids.update(hashlib.sha256(f"{label}|{track}".encode()).hexdigest()[:24]
                                      for label in legacy_unknown_labels)
                    legacy_ids.discard(parcel_id)
                if pdd_scoped_identity:
                    # Later unique carrier evidence may inherit this exact
                    # account's previous group. A carrier conflict cannot.
                    legacy_ids.add(hashlib.sha256(pdd_scoped_identity.encode()).hexdigest()[:24])
                    legacy_ids.discard(parcel_id)
                if complete_track and carrier and len(candidates) == 1:
                    # A unique physical identity can safely retain a previous
                    # per-source/unknown-carrier manual action. Never spread
                    # an old masked or carrier-ambiguous merged action.
                    if pdd_scoped_identity:
                        scoped_ids = {hashlib.sha256(value.encode()).hexdigest()[:24]
                                      for value in (source_identity, pdd_scoped_identity)} - {parcel_id}
                        compatibility["safe"].update(scoped_ids)
                        compatibility["unresolved"].update(legacy_ids - scoped_ids)
                    else:
                        compatibility["safe"].update(legacy_ids)
                elif pdd_scoped_group:
                    # Only these currently proven member sources belong to
                    # the scoped fallback. Old generic '|waybill' marks may
                    # refer to another account and remain unresolved.
                    source_id = hashlib.sha256(source_identity.encode()).hexdigest()[:24]
                    compatibility["safe"].update({source_id} - {parcel_id})
                    compatibility["unresolved"].update(legacy_ids - {source_id})
                else:
                    compatibility["unresolved"].update(legacy_ids)
            p.update(id=parcel_id, carrier=carrier, tracking_number=track, account_id=row["account_id"],
                     account_label=row["label"], provider=row["provider"], seen_at=row["seen_at"],
                     absent=bool(row["absent"]), account_status="paused" if p["query_suspended"] else row["account_status"],
                     last_success=row["last_success"])
            p["tracking_number_complete"] = complete_track
            p["carrier_conflict"] = carrier_conflict
            p["carrier_candidates"] = sorted(candidates) if carrier_conflict else []
            recipient_number = (exact_phone(p.get("phone"))
                                if row["provider"] != "fengchao" or p.get("phone_origin") == "recipient" else "")
            local_owner = phone_owners.get(recipient_number)
            # Only the source's actual recipient number establishes a mapping.
            # The display fallback to an account login number below is not
            # evidence that this parcel belongs to that household number.
            p["recipient_phone_ids"] = sorted(phone_ids.get(recipient_number, set()))
            platform_owner = p.get("owner")
            p["owner"] = local_owner or platform_owner or row["owner"] or row["label"]
            p["owner_origin"] = "phonebook" if local_owner else ("platform" if platform_owner else "account")
            p["phone"] = mask_phone(p.get("phone") or row["phone"])
            groups.setdefault(parcel_id, []).append(p)
        overrides = {r["parcel_id"]: r for r in self.query("SELECT * FROM overrides")}
        history = ((self._override_history(override_compatibility, overrides) if persist_override_history
                    else self.query("SELECT * FROM override_events ORDER BY id")) if kind == "parcel" else [])
        supplements = ({r["parcel_id"]: r for r in self.query("SELECT * FROM parcel_trace_supplements")}
                       if kind == "parcel" and account_id is None else {})
        pdd_details = ({(r["account_id"], r["source_id"]): r for r in self.query("SELECT * FROM pdd_waybill_details")}
                       if kind == "parcel" and account_id is None else {})
        supplement_accounts = ({r["id"]: r for r in self.query("SELECT id,provider,label FROM accounts")}
                               if supplements else {})
        supplement_anchors = {(r["account_id"], r["source_id"]): r for r in rows}
        own_events = {}
        cancellations = {}
        for event in history:
            if event["parent_event"] is None:
                own_events[(event["parcel_id"], event["collected"], event["changed_at"])] = event
            if event["collected"] == 0:
                cancellations.setdefault(event["parcel_id"], []).append(event)
        result = []
        for parcel_id, parts in groups.items():
            # Previously, any historical 'collected' won even against a current
            # pending locker record. Prefer present evidence and its freshness;
            # a source disappearing from a snapshot is not pickup confirmation.
            parts.sort(key=lambda p: (not p["absent"], not p.get("query_suspended"), p["seen_at"]), reverse=True)
            all_present = [p for p in parts if not p["absent"]]
            live_present = [p for p in all_present if not p.get("query_suspended")]
            live_informative = [p for p in live_present if p["status"] != "unknown"]
            present = (live_informative or all_present) if any(p.get("query_suspended") for p in parts) else all_present
            present_states = {p["status"] for p in present}
            confirmed_collection = [p for p in present if p["status"] == "collected"
                                    and parcel_event_timestamp(p.get("collected_at"))]
            # An explicit pickup time remains stronger than another source's
            # unknown state, regardless of which account was polled last.
            # Active evidence normally keeps observation-freshness behavior;
            # the narrow dated-PDD exception below still requires review.
            resolved_collection = bool(confirmed_collection and present_states <= {"collected", "unknown"})
            preserved_retired_native = False
            preserved_scoped_completion = False
            retired_native = [p for p in all_present if p.get("query_suspended") and p["status"] == "collected"
                              and p.get("completion_basis") == "native_pickup"
                              and not parcel_event_timestamp(p.get("collected_at"))]
            if (not resolved_collection and retired_native and live_present
                    and all(_empty_transport_placeholder(p) for p in live_present)
                    and not any(p.get("query_suspended") and p["status"] != "collected"
                                and _known_active_transport_time(p) for p in all_present)):
                # Plan-only guard against retirement priority resurrecting a
                # proven pickup when the enabled source provides no logistics.
                # Real active transport/inventory keeps the original rules.
                confirmed_collection, resolved_collection = retired_native, True
                preserved_retired_native = True
            retired_completions = [p for p in all_present if p.get("query_suspended") and p["status"] == "collected"
                                   and parcel_event_timestamp(p.get("collected_at"))]
            live_active = [p for p in live_present if p["status"] in {"pending", "in_transit", "exception"}]
            cached_active = [p for p in all_present if p.get("query_suspended")
                             and p["status"] in {"pending", "in_transit", "exception"}]
            if retired_completions and (live_active or cached_active):
                retired_time = max(parcel_event_timestamp(p["collected_at"]) for p in retired_completions)
                if (all(_actual_transport_time(p) and _actual_transport_time(p) < retired_time for p in live_active)
                        and all(_known_active_transport_time(p) < retired_time for p in cached_active)):
                    # Retirement stops polling; it cannot erase a genuine,
                    # later recipient pickup already observed for this waybill.
                    # Undated retired inventory is not a new inventory vote;
                    # dated later cache activity still keeps the conflict.
                    confirmed_collection, resolved_collection = retired_completions, True
            if not resolved_collection:
                archived_completions = [p for p in parts if p["absent"] and p.get("_inventory_historical_taken")]
                scoped_completed = _scoped_completion_guard([*all_present, *archived_completions])
                if scoped_completed:
                    confirmed_collection, resolved_collection = scoped_completed, True
                    preserved_scoped_completion = True
            older_pdd_activity = False
            if not resolved_collection:
                active = [p for p in present if p["status"] not in ("collected", "unknown")]
                other_collections = [p for p in confirmed_collection if p["provider"] != "pdd"]
                if (active and other_collections
                        and all(p["provider"] == "pdd" and p["status"] in ("pending", "in_transit") for p in active)):
                    collection_time = max(parcel_event_timestamp(p["collected_at"]) for p in other_collections)
                    older_pdd_activity = all(_pdd_active_before_collection(p, collection_time) for p in active)
                    if older_pdd_activity:
                        # A new query can return an old PDD cabinet code. Its
                        # complete dated transport history cannot overturn a
                        # later explicit pickup from another current source.
                        confirmed_collection = other_collections
                        resolved_collection = True
            if resolved_collection:
                chosen = max(confirmed_collection, key=lambda p: (
                    parcel_event_timestamp(p.get("collected_at")),
                    parcel_event_timestamp(p.get("updated_at")),
                    p["provider"], p["account_id"], p["source_id"],
                ))
            else:
                chosen = parts[0]
                if live_present and not live_informative:
                    cached_facts = [p for p in all_present if p.get("query_suspended")
                                    and p["status"] not in {"unknown", "collected"}]
                    if cached_facts:
                        # A new list placeholder with no physical state does
                        # not revoke the last known code or transport stage.
                        chosen = max(cached_facts, key=lambda p: (
                            p["status"] == "pending" and bool(p.get("pickup_code")),
                            _actual_transport_time(p), p["seen_at"], p["source_id"]))
            movement_conflict = movement_unordered = False
            if not resolved_collection:
                movement_sources = [p for p in present if p["provider"] == "pdd" and p["status"] == "in_transit"
                                    and (event := transport_state_event(p.get("events")))
                                    and event["status"] == "in_transit" and parcel_event_timestamp(event["time"])]
                other_active = [p for p in present if p["provider"] != "pdd" and p["status"] in ("pending", "exception", "collected")]
                if movement_sources and other_active:
                    movement_conflict = True
                    moving_time = max(_actual_transport_time(p) for p in movement_sources)
                    later_other = [p for p in other_active if _actual_transport_time(p) > moving_time]
                    if later_other and all(_actual_transport_time(p) for p in other_active):
                        # An old PDD departure cannot replace another source's
                        # explicitly newer active pickup/exception state.
                        chosen = max(later_other, key=lambda p: (_actual_transport_time(p), p["seen_at"]))
                    else:
                        # Conflicting current sources are not resolved by the
                        # order in which accounts happened to be queried.
                        movement_unordered = True
            best = dict(chosen)
            if movement_unordered:
                best.update(status="unknown", collected_at="", updated_at="")
            best["recipient_phone_ids"] = sorted({phone_id for part in parts for phone_id in part["recipient_phone_ids"]})
            mapped = [p for p in parts if p["owner_origin"] == "phonebook"]
            mapped_owners = {p["owner"] for p in mapped}
            best["owner_conflict"] = len(mapped_owners) > 1
            if len(mapped_owners) == 1:
                # A newer source may mask the number. Preserve the explicit
                # household mapping from another source for the same waybill.
                best["owner"] = mapped[0]["owner"]
                best["phone"] = mapped[0]["phone"]
                best["owner_origin"] = "phonebook"
            elif best["owner_conflict"]:
                best["owner"] = "归属待核对"
            for field in ("location", "title"):
                if not best.get(field):
                    best[field] = next((p[field] for p in parts if p.get(field)), "")
            # Only the exact merged physical parcel may supply artwork. Conflicting
            # images stay blank; no code/title/phone-based image association.
            from .product_media import product_thumbnail
            pictures = {value for part in parts if (value := product_thumbnail(part.get("thumbnail_url")))}
            best["thumbnail_url"] = next(iter(pictures)) if len(pictures) == 1 else ""
            # A code is a source-specific pickup instruction, not status or
            # identity evidence. Keep all code provenance, but select only a
            # present, healthy, pending/explicitly available source for display.
            code_sources = []
            code_parts = []
            fallback_parts = []
            for part in parts:
                value = part.get("pickup_code")
                value = value.strip() if isinstance(value, str) else ""
                if not value or value.lower() in {"needsms", "null", "none", "unknown", "undefined", "--", "暂无", "无", "待获取"}:
                    continue
                prompt = str(part.get("status_raw") or "")
                explicit_pickup = any(term in prompt for term in ("待取件", "待自提", "已入柜", "已存放", "已暂存", "暂存至"))
                available = (not part["absent"] and part["status"] not in ("collected", "exception")
                             and (part["status"] == "pending" or explicit_pickup))
                eligible = available and part["account_status"] in ("ready", "syncing", "connected")
                code_sources.append({"provider": part["provider"], "label": part["account_label"],
                                     "account_id": part["account_id"], "source_id": part["source_id"],
                                     "pickup_code": value, "location": part.get("location") or "",
                                     "status": part["status"], "absent": part["absent"],
                                     "health": part["account_status"], "eligible": eligible, "fallback_eligible": available,
                                     "query_suspended": part.get("query_suspended", False),
                                     **({"source_scope": part["source_scope"], "source_scope_enabled": part["source_scope_enabled"],
                                         "source_scope_status": part["source_scope_status"], "last_success": part["last_success"]}
                                        if "source_scope" in part else {}),
                                     "seen_at": part["seen_at"], "event_at": part.get("updated_at") or ""})
                if eligible:
                    code_parts.append((part, value))
                elif available:
                    fallback_parts.append((part, value))
            using_fallback = not code_parts and bool(fallback_parts)
            if using_fallback:
                # A failed new query does not revoke the last known pickup
                # instruction. Keep it visible with explicit stale provenance.
                code_parts = fallback_parts
            code_parts.sort(key=lambda entry: (bool(entry[0].get("_current_inventory")), parcel_event_timestamp(entry[0].get("updated_at")),
                                              entry[0]["seen_at"], entry[0]["provider"], entry[0]["account_id"],
                                              entry[0]["source_id"]), reverse=True)
            best["pickup_code"] = code_parts[0][1] if code_parts else ""
            best["pickup_code_source"] = ({key: code_parts[0][0][key] for key in ("provider", "account_id", "source_id")}
                                          if code_parts else None)
            if code_parts and code_parts[0][0].get("location"):
                best["location"] = code_parts[0][0]["location"]
            best["pickup_code_sources"] = code_sources
            if chosen["provider"] == "pdd" and best["status"] == "in_transit" and not code_parts:
                event = transport_state_event(chosen.get("events"))
                if event and event["status"] == "in_transit" and parcel_event_timestamp(event["time"]):
                    best["location"] = ""
            best["pickup_code_needs_review"] = using_fallback
            partial_codes = using_fallback and all(part["account_status"] == "partial" for part, _ in code_parts)
            best["pickup_code_message"] = (
                "本次查询尚未完整结束，显示已取得的取件码，请核对。" if partial_codes
                else "来源本次查询异常，显示最后有效待取码，请核对。" if using_fallback else ""
            )
            if using_fallback and code_parts and code_parts[0][0].get("source_scope_enabled") is False:
                best["pickup_code_message"] = "该来源范围已停查，显示上次取件码；其他范围更新不会核验此码。"
            elif using_fallback and code_parts and code_parts[0][0].get("query_suspended"):
                best["pickup_code_message"] = "来源已停用，显示上次取件码；尚未被启用账号重新核验，请先核对。"
            elif using_fallback and code_parts and all(part.get("source_scope_status") == "not_queried" for part, _ in code_parts):
                best["pickup_code_message"] = "该查询范围尚未取得本轮结果，显示上次取件码，请核对。"
            best["pickup_code_conflict"] = len({value for _, value in code_parts}) > 1
            best["pickup_code_conflict_message"] = ("不同当前来源提供了不同取件码，请核对来源后领取。"
                                                      if best["pickup_code_conflict"] else "")
            best["carrier_conflict"] = any(part.get("carrier_conflict") for part in parts)
            best["carrier_candidates"] = sorted({candidate for part in parts for candidate in part.get("carrier_candidates", [])})
            best["events"] = merge_source_events(parts)
            best["order_events"] = merge_source_events(parts, "order_events")
            best["sources"] = [{"provider": p["provider"], "label": p["account_label"], "account_id": p["account_id"], "source_id": p["source_id"],
                                 "seen_at": p["seen_at"], "status": p["status"], "absent": p["absent"],
                                 "health": p["account_status"], "status_raw": p.get("status_raw") or "",
                                 **({"source_scope": p["source_scope"], "source_scope_enabled": p["source_scope_enabled"],
                                     "source_scope_status": p["source_scope_status"], "last_success": p["last_success"]}
                                    if "source_scope" in p else {}),
                                 "query_suspended": p.get("query_suspended", False)} for p in parts]
            # Old pending evidence can be superseded by a present collected
            # record. In the opposite direction, retain the new pending/unknown
            # status and surface the contradictory historical collected source.
            best["status_conflict"] = (
                movement_conflict or ("collected" in present_states and len(present_states) > 1)
                or (best["status"] != "collected" and any(p["status"] == "collected" for p in parts))
                or any(p.get("trace_lifecycle_conflict") for p in parts)
            )
            if any(p.get("trace_lifecycle_conflict") for p in parts):
                best["status_conflict_message"] = "本订单已有明确取走记录；数月后出现新的运输记录，疑似运单复用，已保留原取走状态。后续异常节点仅供核对，不作为当前待取。"
            elif movement_unordered:
                best["status_conflict_message"] = "当前来源的物流阶段不一致，尚不能确认先后，请核对各来源。"
            elif movement_conflict:
                best["status_conflict_message"] = "其他来源有更晚的实际物流节点，已保留该状态，请核对来源。"
            elif best["status_conflict"] and older_pdd_activity:
                best["status_conflict_message"] = "其他来源已有更晚取件时间，拼多多仅返回较早物流节点；请核对来源。"
            elif best["status_conflict"] and preserved_scoped_completion:
                best["status_conflict_message"] = "同一账号的来源范围已有明确取走记录；另一个范围只返回更早或无日期的信息，已保留实际取走状态。"
            elif best["status_conflict"] and resolved_collection and "unknown" in present_states:
                best["status_conflict_message"] = "已有来源记录取件时间，其他来源状态不明；请核对来源。"
            else:
                best["status_conflict_message"] = (
                    "平台取件状态不一致，请核对来源；已保留最新有效状态。" if best["status_conflict"] else ""
                )
            compatibility = override_compatibility[parcel_id]
            applicable_ids = {parcel_id} | compatibility["safe"]
            override_candidates = []
            for identity in applicable_ids:
                if identity in overrides:
                    action = dict(overrides[identity])
                    event = own_events.get((identity, action["collected"], action["changed_at"]))
                    action["_ordered"] = bool(event and event["ordered"])
                    action["_sequence"] = event["id"] if event and event["ordered"] else 0
                    override_candidates.append((identity, action))
                for event in cancellations.get(identity, []):
                    override_candidates.append((event["origin_id"], {
                        "collected": 0, "changed_at": event["changed_at"], "_ordered": bool(event["ordered"]),
                        "_sequence": (event["parent_event"] or event["id"]) if event["ordered"] else 0,
                    }))
            selected_override = max(override_candidates, key=lambda item: (
                # New ledger entries prove real action order even if the NAS
                # clock moves backwards. Migration entries prove only time.
                item[1]["_ordered"], item[1]["_sequence"], parcel_event_timestamp(item[1].get("changed_at")),
                not item[1]["collected"], item[0] == parcel_id, str(item[1].get("changed_at") or ""),
            ), default=None)
            unresolved_override = any(identity in overrides for identity in compatibility["unresolved"])
            best["manual_override_needs_review"] = unresolved_override
            best["manual_override_message"] = ("历史手工取件标记无法唯一对应当前包裹，未自动套用，请核对。"
                                                if unresolved_override else "")
            best["manual_override_from_legacy"] = bool(selected_override and selected_override[0] != parcel_id)
            best["manual_override_changed_at"] = selected_override[1]["changed_at"] if selected_override else ""
            review_without_codes = (best["status_conflict"] or best["owner_conflict"]
                                    or best["carrier_conflict"] or any(p["tracking_number"] and not p["tracking_number_complete"] for p in parts)
                                    or unresolved_override
                                    or all(p["absent"] for p in parts)
                                    or any((not p.get("query_suspended") or not live_present)
                                           and p["account_status"] not in ("ready", "syncing", "connected")
                                           and not (p["provider"] == "pdd" and p["account_status"] == "partial"
                                                    and p["status"] == "collected" and transport_completion_event(p.get("events")))
                                           for p in parts))
            best["needs_review"] = review_without_codes or best["pickup_code_conflict"]
            best["manual_collected"] = kind == "parcel" and bool(selected_override and selected_override[1].get("collected"))
            if best["manual_collected"]:
                best["status"] = "collected"
                best["collected_at"] = selected_override[1]["changed_at"]
            # This is an upstream current-state warning, not a duration guess
            # or a fabricated transport event. Keep each source's observation
            # time and health separate from the unknown retention start time.
            best["trace_sources"] = []
            extra_events = []
            supplement = supplements.get(parcel_id)
            if supplement and _supplement_matches(supplement, best, supplement_anchors, supplement_accounts,
                                                  known.get(best["tracking_number"], set())):
                try:
                    extra_events = _supplement_events(self.decode(supplement["payload"]))
                except (InvalidToken, ValueError, TypeError):
                    extra_events = []
                if extra_events:
                    query_account = supplement_accounts[supplement["query_account_id"]]
                    extra = {"provider": "cainiao", "account_id": query_account["id"],
                             "source_id": "supplement:" + parcel_id, "account_label": query_account["label"],
                             "events": extra_events}
                    best["events"] = merge_source_events([*parts, extra])
                    best["trace_sources"] = [{"provider": "cainiao", "label": query_account["label"],
                                              "account_id": query_account["id"], "fetched_at": supplement["fetched_at"],
                                              "event_count": len(extra_events)}]
            _reconcile_transport_completion(best, parts, preserve_retired_native=preserved_retired_native,
                                            preserve_scoped_completion=preserved_scoped_completion,
                                            bound_trace_events=extra_events)
            retired_courier_resolved = _current_locker_over_retired_courier_pickup(best, parts, extra_events)
            if retired_courier_resolved:
                best.update(status_conflict=False, status_conflict_message="")
            inventory_warning = None if retired_courier_resolved else _inventory_conflict_projection(best, parts)
            removed_warning = _removed_inventory_projection(best, parts) if not inventory_warning else None
            if best["status"] == "collected":
                best["pickup_code"] = ""
                best["pickup_code_source"] = None
                best["pickup_code_sources"] = [{**source, "eligible": False, "fallback_eligible": False}
                                               for source in best["pickup_code_sources"]]
                best["pickup_code_needs_review"] = best["pickup_code_conflict"] = False
                best["pickup_code_message"] = best["pickup_code_conflict_message"] = ""
                best["needs_review"] = review_without_codes or best["status_conflict"]
            best["pickup_attention_sources"] = [
                {"kind": "retained", "label": "丰巢滞留中", "provider": "fengchao",
                 "status_text": part["status_raw"].strip(), "account_id": part["account_id"],
                 "source_id": part["source_id"], "source_label": part["account_label"],
                 "health": part["account_status"], "seen_at": part["seen_at"]}
                for part in parts if best["status"] == "pending" and part["provider"] == "fengchao"
                and not part["absent"] and part["status"] == "pending"
                and isinstance(part.get("status_raw"), str) and part["status_raw"].strip() == "滞留中"]
            best["pickup_attention"] = ({"kind": "retained", "label": "丰巢滞留中"}
                                        if best["pickup_attention_sources"] else None)
            best["pickup_verification"] = inventory_warning or removed_warning or pickup_verification(best)
            best["query_suspended"] = bool(best["status"] != "collected"
                and not inventory_warning
                and any(p.get("query_suspended") for p in parts) and (
                not live_present or chosen.get("query_suspended")
                or code_parts and code_parts[0][0].get("query_suspended")))
            best["query_suspended_message"] = ("来源已停用，显示上次物流；待启用账号核对。"
                                                if best["query_suspended"] else "")
            if best["query_suspended"] and any(p.get("source_scope_enabled") is False for p in parts):
                best["query_suspended_message"] = "该来源范围已停查，显示上次物流，需重新查询此范围核对。"
            best["pickup_action"] = build_pickup_action(best, parts)
            best["logistics_display"] = build_logistics_display(best, parts)
            best["locker_timing"] = build_locker_timing(best, parts, as_of=now())
            timer = best["locker_timing"]
            if timer and not timer["stale"] and timer["kind"] == "retained" and not best["pickup_attention"]:
                best["pickup_attention"] = {"kind": "retained", "label": "丰巢滞留中", "provider": "fengchao"}
            if timer and not timer["stale"] and timer["kind"] in {"estimated", "awaiting_platform"}:
                # Only a validated native clock projection can supersede an
                # older sibling-account retention warning. Source originals
                # remain in sources for inspection.
                best["pickup_attention"] = None
                best["pickup_attention_sources"] = []
            # Add observed PDD detail to the display after resolving pickup
            # state. A description or nickname cannot establish pickup or
            # write a verified family phone association.
            if pdd_details and best["tracking_number_complete"] and not best["carrier_conflict"]:
                details = [(part, pdd_details[(part["account_id"], part["source_id"])]) for part in parts
                           if part["provider"] == "pdd" and (part["account_id"], part["source_id"]) in pdd_details]
                details = [(part, row) for part, row in details if row["tracking_number"] == best["tracking_number"]
                           and row["carrier"] == _trace_carrier_key(best["carrier"])]
                aliases = set()
                timeline = {(event["time"], event["text"]): event for event in best["events"]}
                for part, row in details:
                    try:
                        detail = self.decode(row["payload"])
                    except (InvalidToken, ValueError, TypeError):
                        continue
                    if detail.get("alias"):
                        aliases.add(detail["alias"])
                    trace_label = {"provider": "pdd", "label": "拼多多物流详情"}
                    for event in detail["events"]:
                        existing = timeline.setdefault((event["time"], event["text"]), {**event, "sources": []})
                        if trace_label not in existing["sources"]:
                            existing["sources"].append(trace_label)
                    if detail["events"]:
                        best["trace_sources"].append({**trace_label, "account_id": part["account_id"],
                            "fetched_at": row["fetched_at"], "event_count": len(detail["events"])})
                if details:
                    best["events"] = sorted(timeline.values(), key=lambda event: parcel_event_timestamp(event["time"]), reverse=True)
                if len(aliases) == 1:
                    best["pdd_recipient_alias"] = next(iter(aliases))
            best.pop("_locker_clock", None)
            best.pop(LOCKER_MARKER, None)
            best.pop("_locker_status_reported", None)
            best.pop("_pickup_auth_current", None)
            best.pop("_current_inventory", None)
            best.pop("_inventory_historical_taken", None)
            best.pop("_scope_text_conflict", None)
            best.pop("_current_inventory_removed", None)
            best.pop("_current_inventory_removed_at", None)
            best.pop("_historical_inventory_removed", None)
            result.append(best)
        return sorted(result, key=lambda p: p["seen_at"], reverse=True)
