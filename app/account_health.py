"""Safe, shared query-state wording for the web and read-only mobile feed."""

from __future__ import annotations

from datetime import datetime
import re


_PDD_CAPTURE_SUMMARY = re.compile(
    r"^本轮观察 ([0-9]{1,6}) 单，取得详情 ([0-9]{1,6}) 单、运输轨迹 ([0-9]{1,6}) 件；旧记录和已有详情已保留。")
_ABSOLUTE_QUERY_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})\Z")
AUTH_FAILURE_KINDS = frozenset({"auth", "auth_expired", "authentication", "auth_required", "expired"})
VERIFICATION_FAILURE_KINDS = frozenset({"verification", "verification_required"})
_JD_PARTIAL_LIST = re.compile(r"^京东已返回订单列表，其中 ([1-9][0-9]{0,5}) 个独立业务详情暂不支持；")
_ASSISTANT_RECEIVE_SUMMARY = re.compile(r"^收件清单本轮([0-9]{1,3})条（(首屏|分页观察)，非全量）。(?:$|；)")
_JD_MISSING_ORDER_LIST = "京东订单响应缺少有效 orderList，不能确认本次同步完整。"
_JD_PUBLIC_MISSING_LIST = "京东本次未取得可识别的订单列表，暂不能确认有无新订单；已有记录保留。"


def _jd_public_query_reason(message: str) -> str:
    # Only remove the adapter's controlled appended diagnostics. Store.message
    # remains untouched for maintenance; ordinary explanatory parentheses stay.
    reason = message.partition("（阶段 ")[0].rstrip()
    return _JD_PUBLIC_MISSING_LIST if reason == _JD_MISSING_ORDER_LIST else reason


def _query_time(value):
    if not isinstance(value, str) or len(value) > 80 or not _ABSOLUTE_QUERY_TIME.fullmatch(value):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp if 2000 <= stamp.year <= 2100 else None
    except ValueError:
        return None


def _pdd_partial_round(account, message):
    """Evidence of the last successful capture, never a permanent session claim.

    The PDD parser emits this controlled summary only after its authenticated
    capture/page checks. Store.success writes partial and both timestamps in the
    same transaction. A saved credential, an old last_success, or a generic
    incomplete/pagination failure alone does not establish this evidence.
    """
    if account.get("provider") != "pdd" or account.get("status") != "partial":
        return None
    match = _PDD_CAPTURE_SUMMARY.match(message)
    attempted, succeeded = _query_time(account.get("last_attempt")), _query_time(account.get("last_success"))
    if not match or attempted is None or succeeded is None or attempted != succeeded:
        return None
    if any(text in message for text in ("登录状态需要核对", "登录态已失效", "登录已失效", "要求人工安全验证", "尚未确认登录")):
        return None
    orders, details, _ = (int(value) for value in match.groups())
    if not 0 <= details <= orders <= 10000:
        return None
    if "拼多多订单分页尚未完整结束。" in message:
        return "范围未查全"
    # The parser can state the concrete missing-shipping count without also
    # repeating a generic pagination-ended warning. The authenticated summary
    # and same-round timestamps above are still mandatory.
    if re.search(r"(?:^|[。；、])\s*[1-9][0-9]{0,5} 条运输详情待确认(?:[。；]|$)", message):
        return "详情待补齐"
    if "列表分页已明确结束，本轮仍有信息待确认。" in message:
        missing_detail = details < orders or any(text in message for text in (
            "部分拼多多订单尚未取得详情", "部分拼多多运单尚未取得物流详情",
            "部分订单详情尚未取得", "部分真实运单物流详情尚未取得",
            "详情查询时间预算已用完", "详情请求未完整结束", "部分详情响应尚未取得",
            "本轮查询时间预算已用完"))
        if missing_detail:
            return "详情待补齐"
    return "查询未完整"


def _same_success_round(account):
    attempted, succeeded = _query_time(account.get("last_attempt")), _query_time(account.get("last_success"))
    return attempted if attempted is not None and attempted == succeeded else None


def _assistant_pickup_round(account):
    """Only same-round ready pickup plus controlled first-screen evidence.

    A cached source, stale auth, missing clock or a failed enabled source never
    receives the positive label. This changes wording, not completeness/state.
    """
    if (account.get("provider") != "pdd" or account.get("status") != "partial"
            or type(account.get("source_scope_revision")) is not int or account["source_scope_revision"] <= 0
            or account_login_state(account)["kind"] != "authenticated"):
        return None
    stamp = _same_success_round(account)
    rows = account.get("source_scopes")
    if stamp is None or not isinstance(rows, list):
        return None
    active = [row for row in rows if isinstance(row, dict) and type(row.get("enabled")) in (bool, int) and row["enabled"] == 1]
    by_scope = {row.get("source_scope"): row for row in active}
    if len(active) != len(by_scope) or not {"assistant_receive", "assistant_pickup"} <= set(by_scope):
        return None
    if any(row.get("status") not in {"ready", "partial"} for row in active):
        return None
    pickup, receive = by_scope["assistant_pickup"], by_scope["assistant_receive"]
    if pickup.get("status") != "ready" or receive.get("status") != "partial":
        return None
    if any(_same_success_round(row) != stamp for row in (pickup, receive)):
        return None
    message = receive.get("message")
    match = _ASSISTANT_RECEIVE_SUMMARY.match(message) if isinstance(message, str) else None
    return (int(match.group(1)), match.group(2)) if match and int(match.group(1)) <= 300 else None


def legacy_login_evidence(account: dict) -> str:
    """One-time conservative migration of pre-metadata query outcomes.

    Saving/importing credentials resets query status to connected, so an old
    success timestamp alone cannot prove the current credential generation.
    Only the still-current, controlled successful outcome can be recovered.
    """
    if type(account.get("has_credentials")) not in (bool, int) or account["has_credentials"] != 1:
        return "unknown"
    status = account.get("status")
    status = status if isinstance(status, str) else ""
    if status in AUTH_FAILURE_KINDS:
        return "expired"
    if status in VERIFICATION_FAILURE_KINDS:
        return "verification"
    attempted, succeeded = _query_time(account.get("last_attempt")), _query_time(account.get("last_success"))
    if attempted is None or succeeded is None or attempted != succeeded:
        return "unknown"
    if status in {"ready", "success"} and account.get("provider") in {"cainiao", "fengchao", "jd", "pdd"}:
        return "authenticated"
    message = account.get("message")
    message = message if isinstance(message, str) else ""
    if _pdd_partial_round(account, message):
        return "authenticated"
    if (account.get("provider") == "jd" and status == "partial" and _JD_PARTIAL_LIST.match(message)
            and not any(word in message for word in ("登录失效", "尚未确认登录", "要求人工安全验证"))):
        return "authenticated"
    return "unknown"


def account_login_state(account: dict) -> dict[str, str]:
    """Last explicit login evidence, independent of query quality or pause.

    These three fixed strings contain no account message or credential data.
    A matching generation is mandatory; no lifetime or live-session guarantee
    is inferred from a saved cookie or from unrelated transport failures.
    """
    credentials = account.get("has_credentials")
    saved = type(credentials) in (bool, int) and credentials == 1
    no_credentials = type(credentials) in (bool, int) and credentials == 0
    status = account.get("status")
    status = status if isinstance(status, str) else ""
    if no_credentials:
        kind = "unconnected"
    elif not saved:
        kind = "unconfirmed"
    elif status in AUTH_FAILURE_KINDS:
        kind = "expired"
    elif status in VERIFICATION_FAILURE_KINDS:
        kind = "verification"
    else:
        version, evidence_version = account.get("credentials_version"), account.get("auth_version")
        evidence = account.get("auth_state")
        if (type(version) is int and version >= 0 and type(evidence_version) is int
                and evidence_version == version and isinstance(evidence, str)
                and evidence in {"authenticated", "expired", "verification"}):
            kind = evidence
        else:
            kind = "unconfirmed"
    label, tone = {
        "unconnected": ("未登录", "muted"),
        "authenticated": ("已登录", "success"),
        "expired": ("登录失效", "danger"),
        "verification": ("需要验证", "warning"),
        "unconfirmed": ("异常", "warning"),
    }[kind]
    return {"kind": kind, "label": label, "tone": tone}


def account_query_health(account: dict) -> dict[str, str]:
    """Saved credentials are not evidence that a query succeeded."""
    status = account.get("status")
    status = status if isinstance(status, str) else ""
    enabled = account.get("enabled")
    credentials = account.get("has_credentials")
    disabled = type(enabled) in (bool, int) and enabled == 0
    no_credentials = type(credentials) in (bool, int) and credentials == 0
    saved = type(credentials) in (bool, int) and credentials == 1
    if disabled:
        kind = "paused"
    elif status in {"verification", "verification_required"}:
        kind = "verification"
    elif status in {"auth", "auth_expired", "authentication", "auth_required", "expired"}:
        kind = "auth"
    elif no_credentials or status in {"new", "disconnected", "unconnected"}:
        kind = "unconnected"
    elif status in {"ready", "success"}:
        kind = "ready"
    elif status == "syncing":
        kind = "syncing"
    elif status in {"partial", "incomplete", "pagination"}:
        kind = "partial"
    elif status in {"rate_limit", "rate_limited"}:
        kind = "rate_limit"
    elif status in {"network", "network_error"}:
        kind = "network"
    elif status in {"schema", "protocol"}:
        kind = "invalid_response"
    elif status in {"upstream", "upstream_error", "error", "unavailable", "unsupported", "config", "invalid_input"}:
        kind = "upstream"
    elif status in {"connected", "waiting"} or (not status and saved):
        kind = "waiting"
    else:
        kind = "unknown"
    states = {
        "ready": ("查询正常", "success", "最近一次平台查询成功。", "按计划继续更新。"),
        "partial": ("查询未完整", "warning", "本轮尚未确认完整结果，已保留取得的包裹和历史记录。", "未查全本身不能证明掉线或安全验证；请查看具体原因，后台按计划继续查询。"),
        "auth": ("需重新登录", "danger", "平台明确要求重新授权。", "在对应账号完成官方登录，已有包裹会保留。"),
        "verification": ("需要验证", "danger", "平台要求本人完成安全验证。", "在对应账号的官方页面完成验证后再查询。"),
        "rate_limit": ("请求受限", "warning", "平台暂时限制查询频率。", "等待后台按退避计划重试，避免连续刷新。"),
        "network": ("网络失败", "warning", "本次未能完成网络请求，已保留上次数据。", "后台稍后重试；可检查 NAS 网络连接。"),
        "upstream": ("查询失败", "warning", "平台本次未返回可用结果，已保留上次数据。", "后台稍后重试；只有明确要求验证或重新登录时才需要处理授权。"),
        "invalid_response": ("解析失败", "warning", "平台返回的数据暂时无法完整识别，已保留上次数据。", "可稍后重试，持续失败时需要更新平台适配。"),
        "waiting": ("等待查询", "info", "授权已保存，尚未完成本次查询。", "等待后台查询，或使用查询按钮提交一次任务。"),
        "syncing": ("正在查询", "info", "正在读取平台包裹信息，已有清单继续显示。", "等待本轮完成，无需重复点击。"),
        "paused": ("已暂停", "muted", "这个账号已暂停自动查询。", "需要继续查询时，在账号管理中启用。"),
        "unconnected": ("未连接", "muted", "这个账号尚未保存平台授权。", "需要查询时完成一次对应平台的官方登录。"),
        "unknown": ("状态未知", "warning", "暂无可确认的查询结果。", "查看最近查询记录，保留现有包裹，不据此判断登录失效。"),
    }
    label, tone, default_reason, action = states[kind]
    # message is the existing controlled, public provider message; never inspect
    # credentials, cookies, raw responses, or arbitrary incoming health objects.
    message = account.get("message")
    reason = message.strip()[:1600] if isinstance(message, str) else ""
    if account.get("provider") == "jd":
        reason = _jd_public_query_reason(reason)
        if kind == "invalid_response":
            action = "保留当前登录，后台按计划重试；若持续失败，需要修复订单查询兼容，无需因此重新登录。"
    if kind == "partial":
        partial_round = _pdd_partial_round(account, reason)
        if partial_round:
            label = partial_round
            action = "最近一轮登录验证通过，无需因未查全而重新登录；后台按计划继续查询，后续若明确提示失效或本人验证，再处理授权。"
        if (account.get("provider") == "jd" and _same_success_round(account) is not None
                and account_login_state(account)["kind"] == "authenticated"
                and (match := _JD_PARTIAL_LIST.match(reason))):
            label = "订单已更新"
            reason = f"{int(match.group(1))}单详情暂不支持，其他可读订单/物流已更新；无需重新登录。"
            action = "后台按计划继续更新；独立业务记录保留在订单清单中。"
        if (account.get("provider") == "jd" and _same_success_round(account) is not None
                and account_login_state(account)["kind"] == "authenticated"
                and re.match(r"^京东订单列表已更新；[1-9][0-9]*单物流详情解析失败，", reason)):
            label = "部分物流解析失败"
            action = "无需因此重新登录；已更新可读订单，无法解析的物流保留旧记录，等待接口兼容修复。"
        assistant_count = _assistant_pickup_round(account)
        if assistant_count is not None:
            assistant_count, receive_mode = assistant_count
            label = "待取已更新"
            reason = f"待取清单已更新；收件清单本轮{assistant_count}条（{receive_mode}，非全量）；无需重新登录。"
            action = "后台按各查询范围的计划继续更新。"
    if kind in {"paused", "unconnected"}:
        reason = default_reason  # A previous successful/error message is stale here.
    return {"kind": kind, "label": label, "tone": tone,
            "reason": reason or default_reason, "action": action}
