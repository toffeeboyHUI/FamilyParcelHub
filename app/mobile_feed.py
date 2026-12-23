"""Whitelisted read-only Android snapshots; no upstream or household secrets."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from .product_media import product_thumbnail
from .product_media import product_thumbnail
from .locker_timing import public_locker_timing
from .logistics_display import public_logistics_display
from .pickup_places import location_groups
from .account_health import account_login_state, account_query_health
from .account_attention import build_account_attention
from .phone_order import canonical_order, MODES, MAX_REVISION
from .storage import exact_phone, now
from .account_health import _query_time


_SOURCE_SCOPES = frozenset({"", "assistant_receive", "assistant_pickup"})
_ASSISTANT_SCOPES = _SOURCE_SCOPES - {""}
_SCOPE_STATES = frozenset({"ready", "partial", "not_queried", "syncing", "paused", "connected", "waiting",
    "auth", "auth_expired", "authentication", "auth_required", "expired", "verification", "verification_required",
    "rate_limit", "rate_limited", "network", "network_error", "schema", "protocol", "upstream", "upstream_error",
    "error", "unavailable", "unsupported", "config", "invalid_input", "captcha", "unknown"})


def _assistant_provenance(parcel):
    def assistant(source):
        if not isinstance(source, dict) or source.get("provider") != "pdd":
            return False
        scope, source_id = source.get("source_scope"), source.get("source_id")
        return (isinstance(scope, str) and scope in _ASSISTANT_SCOPES
            or isinstance(source_id, str) and any(source_id.startswith(value + ":") for value in _ASSISTANT_SCOPES))
    return (assistant(parcel) or any(assistant(value) for name in ("sources", "pickup_code_sources")
            for value in (parcel.get(name) if isinstance(parcel.get(name), list) else []))
            or assistant(parcel.get("pickup_code_source")))


def _scope_time(value):
    return value if _query_time(value) is not None else ""


def _scope_source(source):
    scope = source.get("source_scope")
    enabled, status = source.get("source_scope_enabled"), source.get("source_scope_status")
    if (source.get("provider") != "pdd" or not isinstance(scope, str) or scope not in _SOURCE_SCOPES
            or type(enabled) not in (bool, int) or enabled not in (0, 1)
            or not isinstance(status, str) or status not in _SCOPE_STATES):
        return {}
    return {"source_scope": scope, "source_scope_enabled": enabled == 1,
        "source_scope_status": status, "last_success": _scope_time(source.get("last_success"))}


def _account_scopes(account):
    revision, rows = account.get("source_scope_revision"), account.get("source_scopes")
    if (account.get("provider") != "pdd" or type(revision) is not int or not 0 < revision <= 9007199254740991
            or not isinstance(rows, list) or len(rows) > 3):
        return {}
    output, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            return {}
        scope, enabled, status = row.get("source_scope"), row.get("enabled"), row.get("status")
        if (not isinstance(scope, str) or scope not in _SOURCE_SCOPES or scope in seen
                or type(enabled) not in (bool, int) or enabled not in (0, 1)
                or not isinstance(status, str) or status not in _SCOPE_STATES):
            return {}
        seen.add(scope)
        output.append({"source_scope": scope, "enabled": enabled == 1, "status": status,
            "last_attempt": _scope_time(row.get("last_attempt")), "last_success": _scope_time(row.get("last_success")),
            "message": _text(row.get("message"), 250)})
    return {"source_scope_revision": revision, "source_scopes": output}


def link_account_phones(accounts, phones, account_numbers, links):
    """Use the same explicit/full-number ownership for LAN and remote views."""
    by_number = {exact_phone(phone.get("phone")): phone["id"] for phone in phones if exact_phone(phone.get("phone"))}
    phone_ids = {phone["id"] for phone in phones}
    result = []
    for account in accounts:
        account_id = account["id"]
        explicit = account_id in links
        full = exact_phone(account_numbers.get(account_id, ""))
        phone_id = links[account_id] if explicit else by_number.get(full)
        phone_id = phone_id if phone_id in phone_ids else None
        result.append({**account, "phone_full": full, "phone_id": phone_id,
                       "identity_source": ("explicit" if explicit else "exact_phone") if phone_id else None})
    return result


def present_phone(parcel, phones, account_numbers):
    recipients = set(parcel.get("recipient_phone_ids") or [])
    full, kind = "", "platform"
    assistant = _assistant_provenance(parcel)
    if len(recipients) > 1:
        kind = "ambiguous"
    elif len(recipients) == 1:
        full = next((exact_phone(p["phone"]) for p in phones if p["id"] in recipients), "")
        kind = "recipient"
        if assistant and not full:
            kind = "unknown"
    elif assistant:
        kind = "unknown"
    elif ((parcel.get("provider") == "fengchao" and parcel.get("phone_origin") == "account")
          or parcel.get("provider") == "pdd"):
        number = exact_phone(account_numbers.get(parcel.get("account_id"), ""))
        if number and (parcel.get("phone") == number[:3] + "••••" + number[-4:]
                       or parcel.get("provider") == "pdd" and not parcel.get("phone")):
            full, kind = number, "account"
    result = {**parcel, "phone_full": full, "phone_display_kind": kind}
    if assistant and not full and kind == "unknown":
        # This is a display projection only. The query principal's old label
        # is not evidence of who receives a family-bound assistant parcel.
        alias = parcel.get("pdd_recipient_alias")
        result["owner"] = f"{alias}（拼多多备注）" if isinstance(alias, str) and alias else ""
    if assistant and not full and parcel.get("phone_origin") != "recipient":
        # Store's display fallback may contain the query principal's mask.
        # Removing that mask is not discarding a reported recipient number.
        result["phone"] = ""
    return result


def _text(value, limit=4000):
    return value[:limit] if isinstance(value, str) else ""


def _fields(value, names, limit=4000):
    return {name: _text(value.get(name), limit) for name in names}


def _list(value):
    return value if isinstance(value, list) else []


def _public_family_phone(value):
    phone = {"id": _text(value.get("id"), 80), "owner": _text(value.get("owner"), 80),
             "phone": exact_phone(value.get("phone"))}
    note = value.get("note")
    if not isinstance(note, str):
        return phone
    note = re.sub(r"(?<![0-9])(1[0-9]{2})[0-9]{4}([0-9]{4})(?![0-9])", r"\1****\2", note)[:200].strip()
    if note:
        phone["note"] = note
    return phone


def build_mobile_feed(snapshot, *, interval=900, generated_at=None, account_numbers=None, place_aliases=None):
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("parcels"), list):
        raise ValueError("Invalid mobile feed snapshot")
    phones = [_public_family_phone(p) for p in _list(snapshot.get("phones")) if isinstance(p, dict)]
    accounts = [a for a in _list(snapshot.get("accounts")) if isinstance(a, dict)]
    numbers = account_numbers if account_numbers is not None else {
        a.get("id"): exact_phone(a.get("phone_full")) for a in accounts}
    parcels = location_groups([present_phone(p, phones, numbers) for p in snapshot["parcels"] if isinstance(p, dict)],
                              manual_groups=place_aliases or ())
    output = []
    for parcel in parcels:
        item = _fields(parcel, ("id", "title", "tracking_number", "carrier", "status", "owner", "phone", "phone_full",
                                "phone_display_kind", "pickup_code", "location", "location_group_id", "location_display",
                                "location_merge_reason", "updated_at", "seen_at", "status_raw", "collected_at"))
        item["thumbnail_url"] = product_thumbnail(parcel.get("thumbnail_url"))
        item["thumbnail_url"] = product_thumbnail(parcel.get("thumbnail_url"))
        item["thumbnail_url"] = product_thumbnail(parcel.get("thumbnail_url"))
        item["thumbnail_url"] = product_thumbnail(parcel.get("thumbnail_url"))
        item["status_conflict_message"] = _text(parcel.get("status_conflict_message"), 600)
        item["query_suspended"] = parcel.get("query_suspended") is True
        item["query_suspended_message"] = _text(parcel.get("query_suspended_message"), 600)
        item["completion_origin"] = parcel.get("completion_origin") if parcel.get("completion_origin") in {"carrier_receipt", "recipient_withdrawal"} else ""
        item["completion_basis"] = "native_pickup" if parcel.get("completion_basis") == "native_pickup" else ""
        item["location_manual_group_id"] = _text(parcel.get("location_manual_group_id"), 40)
        item["location_original_names"] = [_text(v, 512) for v in _list(parcel.get("location_original_names")) if isinstance(v, str)]
        item["location_alias_sources"] = [
            {"name": _text(v.get("name"), 512), "kind": v["kind"], "group_id": _text(v.get("group_id"), 40)}
            for v in _list(parcel.get("location_alias_sources"))
            if isinstance(v, dict) and v.get("kind") in ("manual", "same_parcel_same_code", "same_name", "original")
            and isinstance(v.get("name"), str)
        ]
        for flag in ("needs_review", "absent", "manual_collected", "pickup_code_needs_review", "pickup_code_conflict",
                     "status_conflict", "owner_conflict", "carrier_conflict", "manual_override_needs_review",
                     "tracking_number_complete"):
            item[flag] = parcel.get(flag) is True
        item["recipient_phone_ids"] = [_text(v, 80) for v in _list(parcel.get("recipient_phone_ids")) if isinstance(v, str)]
        item["location_aliases"] = [_text(v, 512) for v in _list(parcel.get("location_aliases")) if isinstance(v, str)]
        action = parcel.get("pickup_action")
        item["pickup_action"] = None
        if (isinstance(action, dict) and action.get("kind") in
                {"ready", "code_missing", "review", "records_only", "none"}):
            item["pickup_action"] = {
                "kind": action["kind"], "label": _text(action.get("label"), 80),
                "reason": _text(action.get("reason"), 240)}
        item["locker_timing"] = public_locker_timing(parcel.get("locker_timing"))
        item["logistics_display"] = public_logistics_display(parcel.get("logistics_display"), parcel.get("status"))
        attention = parcel.get("pickup_attention")
        item["pickup_attention"] = (_fields(attention, ("kind", "label"), 80) if isinstance(attention, dict) else None)
        verification = parcel.get("pickup_verification")
        item["pickup_verification"] = None
        if (parcel.get("status") == "pending" and not parcel.get("manual_collected") and not parcel.get("absent")
                and isinstance(verification, dict) and verification.get("kind") == "receipt_uncertain"):
            item["pickup_verification"] = {
                "kind": "receipt_uncertain", "label": _text(verification.get("label"), 80),
                "message": _text(verification.get("message"), 600), "event_time": _text(verification.get("event_time"), 80)}
        item["events"] = []
        for event in _list(parcel.get("events"))[:2000]:
            if not isinstance(event, dict):
                continue
            entry = _fields(event, ("time", "text", "stage", "stage_origin"))
            if event.get("state_scope") in {"unmatched_lifecycle", "courier_collection"}:
                entry["state_scope"] = event["state_scope"]
            entry["sources"] = [_fields(s, ("provider", "label"), 100) for s in _list(event.get("sources")) if isinstance(s, dict)]
            entry["stages"] = [_fields(s, ("stage", "origin", "provider", "label"), 100)
                               for s in _list(event.get("stages")) if isinstance(s, dict)]
            item["events"].append(entry)
        for name, fields in (
                ("sources", ("provider", "label", "account_id", "source_id", "status", "seen_at", "health", "status_raw")),
                ("trace_sources", ("provider", "label", "account_id", "fetched_at")),
                ("pickup_attention_sources", ("provider", "source_label", "status_text", "seen_at", "health")),
                ("pickup_code_sources", ("provider", "label", "account_id", "source_id", "status", "health", "pickup_code", "location", "event_at", "seen_at"))):
            item[name] = []
            for source in parcel.get(name, []) if isinstance(parcel.get(name), list) else []:
                if isinstance(source, dict):
                    entry = _fields(source, fields)
                    for flag in ("absent", "eligible", "fallback_eligible", "query_suspended"):
                        if flag in source:
                            entry[flag] = source[flag] is True
                    if name in {"sources", "pickup_code_sources"}:
                        entry.update(_scope_source(source))
                    item[name].append(entry)
        output.append(item)
    account_views = []
    phone_ids = {phone["id"] for phone in phones if phone["id"]}
    for account in accounts:
        entry = _fields(account, ("provider", "label", "owner", "status", "last_attempt", "last_success", "message"))
        entry["id"] = _text(account.get("id"), 80)
        assigned = _text(account.get("phone_id"), 80)
        entry["phone_id"] = assigned if assigned in phone_ids else ""
        for flag in ("has_credentials", "enabled"):
            value = account.get(flag)
            entry[flag] = type(value) in (bool, int) and value == 1
        entry["query_health"] = account_query_health(account)
        identity = account.get("login_identity")
        if isinstance(identity, dict) and identity.get("status") in {"matched", "masked_consistent", "unverified", "mismatch", "confirmed"}:
            entry["login_identity"] = _fields(identity, ("status", "target_phone", "reported_phone", "account_name", "message",
                "suggested_phone_id", "suggested_owner", "suggested_phone"), 400)
            for flag in ("can_move", "same_account"):
                entry["login_identity"][flag] = identity.get(flag) is True
        entry["login_state"] = account_login_state(account)
        entry.update(_account_scopes(account))
        account_views.append(entry)
    result = {"schema_version": 1, "generated_at": generated_at or snapshot.get("generated_at") or now(), "interval": max(300, int(interval)),
              "accounts": account_views,
              "phones": phones, "parcels": output, "attention": build_account_attention(accounts, parcels)}
    refresh = snapshot.get("refresh")
    if isinstance(refresh, dict):
        status = _fields(refresh, ("id", "state", "started_at", "updated_at", "completed_at", "message"), 500)
        for field in ("total", "completed", "succeeded", "failed", "skipped"):
            value = refresh.get(field, 0)
            status[field] = max(0, min(10000, value)) if type(value) is int else 0
        result["refresh"] = status
    intervals = snapshot.get("query_intervals")
    if isinstance(intervals, dict):
        result["query_intervals"] = {provider: max(300, min(86400, seconds))
                                     for provider, seconds in intervals.items()
                                     if provider in {"cainiao", "fengchao", "jd", "pdd"} and type(seconds) is int}
    sorting = snapshot.get("phone_sorting")
    if (isinstance(sorting, dict) and isinstance(sorting.get("mode"), str) and sorting["mode"] in MODES
            and type(sorting.get("revision")) is int and 0 <= sorting["revision"] < MAX_REVISION):
        result["phone_sorting"] = canonical_order(sorting, [phone["id"] for phone in phones])
    return result


def write_mobile_feed(directory, snapshot, *, interval=900, account_numbers=None, place_aliases=None):
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    feed = build_mobile_feed(snapshot, interval=interval, account_numbers=account_numbers, place_aliases=place_aliases)
    blob = json.dumps(feed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target, prefix=".feed-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, target / "latest.json")
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return {"generated_at": feed["generated_at"], "parcel_count": len(feed["parcels"]), "bytes": len(blob)}
