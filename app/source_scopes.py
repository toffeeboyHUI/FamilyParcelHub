"""Controlled, opt-in PDD query scopes. No provider calls or authorization."""
import re
from .account_health import AUTH_FAILURE_KINDS, VERIFICATION_FAILURE_KINDS, _query_time

ASSISTANT_SCOPES = frozenset({"assistant_receive", "assistant_pickup"})
SOURCE_SCOPES = frozenset({"", *ASSISTANT_SCOPES})
SCOPE_LABELS = {"": "购物查询", "assistant_receive": "亲友收件", "assistant_pickup": "亲友待取"}
INVENTORY_MARKER = "_scope_inventory_observation"
INVENTORY_BASIS = "pdd_assistant_pickup_complete_snapshot"
TEXT_CONFLICT_BASIS = "pdd_assistant_pickup_typed_text_conflict"
GLOBAL_QUERY_FAILURES = AUTH_FAILURE_KINDS | VERIFICATION_FAILURE_KINDS | frozenset({"unauthorized", "captcha",
    "rate_limit", "rate_limited", "schema", "network_error", "upstream_error", "error", "unavailable"})


def normalize_assistant_pickup_code(value):
    """Canonicalize a numeric code's label in the explicit assistant field.

    Keep leading zeroes and exact numeric segments. This is not a free-text
    extractor: additional instructions, nonnumeric values and other labels
    remain untouched. Callers restrict this to controlled assistant sources.
    """
    labeled = (re.fullmatch(r"取件码[ \u3000]*[:：]?[ \u3000]*([0-9]+(?:-[0-9]+){0,5})", value)
               if isinstance(value, str) else None)
    return labeled.group(1) if labeled else value


def pickup_text_terminal(text):
    """Only strict recipient withdrawal/delivery, never a generic receipt."""
    if not isinstance(text, str) or not text:
        return False
    from .providers.pinduoduo import transport_status, transport_completion_kind
    if transport_status(text) != "collected":
        return False
    return bool(transport_completion_kind({"text": text}) == "recipient_withdrawal"
        or re.search(r"(?:本人|收件人|客户)(?:已|已经)?签收|(?:已|已经)(?:派送|送达|投递)至(?:本人|收件人|客户|您|你)", text))


def inventory_observations(result, *, provider, account_id, credentials_version, scope_revision, observed_at):
    """Build immutable, private pending snapshots before history normalization."""
    identifiers = getattr(result, "current_inventory_source_ids", ())
    if type(identifiers) is not tuple or any(not isinstance(value, str) or not value for value in identifiers):
        raise ValueError("Inventory source ids must be an explicit tuple")
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("Inventory source ids must be unique")
    if not identifiers:
        return {}
    if provider != "pdd" or result.source_scope != "assistant_pickup" or result.complete is not True or not scope_revision:
        raise ValueError("Inventory observations require complete configured PDD pickup scope")
    rows = {parcel.source_id: parcel for parcel in result.parcels}
    observations = {}
    limits = {"pickup_code": 128, "location": 512, "status_raw": 4000, "updated_at": 120}
    for source_id in identifiers:
        item = rows.get(source_id)
        if item is None or item.status != "pending" or item.record_kind != "parcel":
            raise ValueError("Inventory id must name a pending parcel in this result")
        if pickup_text_terminal(item.status_raw):
            raise ValueError("Inventory contradicts explicit recipient terminal text")
        pending = {}
        for field, limit in limits.items():
            value = getattr(item, field)
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError("Invalid inventory pending snapshot")
            pending[field] = value
        observations[source_id] = {"basis": INVENTORY_BASIS, "account_id": account_id, "source_id": source_id,
            "source_scope": "assistant_pickup", "credentials_version": credentials_version,
            "scope_revision": scope_revision, "observed_at": observed_at, "pending": pending}
    return observations


def pickup_text_conflict_observations(result, *, provider, account_id, credentials_version, scope_revision, observed_at):
    """A partial row's conflict snapshot is not current inventory permission.

    Preserve its new code independently of same-source old completion merging;
    the read projection must show uncertainty, never silently close or grant
    stock authority. No new Parcel or SyncResult public field is introduced.
    """
    if (provider != "pdd" or result.source_scope != "assistant_pickup"
            or result.complete is not False or not scope_revision):
        return {}
    observations = {}
    limits = {"pickup_code": 128, "location": 512, "status_raw": 4000, "updated_at": 120}
    for item in result.parcels:
        if item.status != "pending" or item.record_kind != "parcel" or not pickup_text_terminal(item.status_raw):
            continue
        pending = {field: getattr(item, field) for field in limits}
        if any(not isinstance(pending[key], str) or len(pending[key]) > limit for key, limit in limits.items()):
            raise ValueError("Invalid conflict pending snapshot")
        observations[item.source_id] = {"basis": TEXT_CONFLICT_BASIS, "account_id": account_id,
            "source_id": item.source_id, "source_scope": "assistant_pickup",
            "credentials_version": credentials_version, "scope_revision": scope_revision,
            "observed_at": observed_at, "pending": pending}
    return observations


def valid_inventory_observation(value):
    if not isinstance(value, dict) or set(value) != {"basis", "account_id", "source_id", "source_scope",
            "credentials_version", "scope_revision", "observed_at", "pending"}:
        return False
    if (not isinstance(value["basis"], str) or value["basis"] not in {INVENTORY_BASIS, TEXT_CONFLICT_BASIS}
            or value["source_scope"] != "assistant_pickup"):
        return False
    if (type(value["credentials_version"]) is not int or value["credentials_version"] < 0
            or type(value["scope_revision"]) is not int
            or value["scope_revision"] <= 0 or not isinstance(value["observed_at"], str) or not value["observed_at"]):
        return False
    pending = value["pending"]
    limits = {"pickup_code": 128, "location": 512, "status_raw": 4000, "updated_at": 120}
    return (isinstance(pending, dict) and set(pending) == set(limits)
            and all(isinstance(pending[key], str) and len(pending[key]) <= limit for key, limit in limits.items())
            and all(isinstance(value[key], str) and value[key] for key in ("account_id", "source_id")))


def inventory_observation_matches_source(row, value):
    return bool(valid_inventory_observation(value) and row.get("provider") == "pdd"
        and row.get("source_scope") == value["source_scope"] == "assistant_pickup"
        and row.get("account_id") == value["account_id"] and row.get("source_id") == value["source_id"])


def _observation_is_fresh(row, value, status):
    return bool(inventory_observation_matches_source(row, value)
        and row.get("account_enabled") == 1 and row.get("scope_enabled") == 1 and not row.get("absent")
        and row.get("scope_status") == status and row.get("current_auth_state") == "authenticated"
        and row.get("current_auth_version") == row.get("current_credentials_version")
        and row.get("current_credentials_version") == row.get("scope_credentials_version") == value["credentials_version"]
        and row.get("current_scope_revision") == value["scope_revision"]
        and row.get("scope_last_success") == row.get("seen_at") == value["observed_at"])


def inventory_observation_is_current(row, value):
    return bool(_observation_is_fresh(row, value, "ready") and value["basis"] == INVENTORY_BASIS
                and not pickup_text_terminal(value["pending"]["status_raw"]))


def inventory_observation_was_removed(row, value):
    """Prove only a later complete pickup list no longer contains this row.

    Scope observation clocks order snapshots; they are never pickup times.
    A failed/paused/new-auth scope cannot revoke a previously displayed code.
    """
    current_revision = row.get("current_scope_revision")
    if (not inventory_observation_matches_source(row, value) or value["basis"] != INVENTORY_BASIS
            or row.get("account_enabled") != 1 or row.get("scope_enabled") != 1
            or row.get("absent") != 1 or row.get("scope_status") != "ready"
            or row.get("current_auth_state") != "authenticated"
            or row.get("current_auth_version") != row.get("current_credentials_version")
            or not (row.get("current_credentials_version") == row.get("scope_credentials_version") == value["credentials_version"])
            or type(current_revision) is not int or current_revision <= 0
            or value["scope_revision"] > current_revision
            or type(row.get("scope_success_revision")) is not int
            or row.get("scope_success_revision") != current_revision
            or row.get("seen_at") != value["observed_at"]
            or pickup_text_terminal(value["pending"]["status_raw"])):
        return False
    latest, observed = _query_time(row.get("scope_last_success")), _query_time(row.get("seen_at"))
    return bool(latest is not None and observed is not None and latest > observed)


def inventory_observation_is_text_conflict(row, value):
    return bool(_observation_is_fresh(row, value, "partial") and value["basis"] == TEXT_CONFLICT_BASIS
                and pickup_text_terminal(value["pending"]["status_raw"]))


def effective_scope_state(row, *, global_override=True):
    """Old scope observations never become fresh under another auth version."""
    value = dict(row)
    if global_override and value.get("current_account_status") in GLOBAL_QUERY_FAILURES:
        value.update(status=value["current_account_status"], message="平台账号当前查询失败，保留范围上次信息")
    elif (global_override and value.get("current_auth_state") in {"expired", "verification"}
            and value.get("current_auth_version") == value.get("current_credentials_version")):
        value.update(status="auth_expired" if value["current_auth_state"] == "expired" else "verification_required",
                     message="平台账号需要重新授权或验证，保留范围上次信息")
    elif value.get("credentials_version") != value.get("current_credentials_version"):
        value.update(status="not_queried", message="账号授权已更新，等待本范围重新查询")
    return value


def validate_source_scope(value):
    if not isinstance(value, str) or value not in SOURCE_SCOPES:
        raise ValueError("Invalid source scope")
    return value


def validate_active_scopes(values):
    if not isinstance(values, (list, tuple, set, frozenset)) or len(values) > len(SOURCE_SCOPES):
        raise ValueError("Invalid active scopes")
    normalized = frozenset(validate_source_scope(value) for value in values)
    if len(normalized) != len(values):
        raise ValueError("Duplicate source scope")
    return normalized


def query_scope_summary(rows):
    """Query aggregation only; never substitutes for account authentication."""
    active = [row for row in rows if row["enabled"]]
    if not active:
        return "paused", "查询范围已暂停，保留上次信息"
    if all(row["status"] == "ready" for row in active):
        return "ready", "已启用查询范围本轮结果完整"
    if any(row["status"] == "syncing" for row in active):
        return "syncing", "已启用查询范围正在查询"
    missing = [SCOPE_LABELS[row["source_scope"]] for row in active if row["status"] == "not_queried"]
    failures = [row for row in active if row["status"] not in {"ready", "partial", "not_queried"}]
    if failures:
        # A module-specific failure must not enter the account-wide auth error
        # namespace and pause another otherwise-working query scope.
        return "partial", "查询范围异常：" + "、".join(SCOPE_LABELS[row["source_scope"]] for row in failures)
    if missing:
        return "partial", "查询范围尚未取得结果：" + "、".join(missing)
    return "partial", "已启用查询范围尚未全部取得完整结果"
