"""Shared, display-only account attention for the web and mobile snapshot.

Authentication evidence, query completeness and possible pickup impact are
separate. A failed query never revokes a session or discards a pickup code.
All wording is controlled here; arbitrary provider messages are not copied.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re

from .account_health import account_login_state, account_query_health, _query_time
from .place_aliases import current_pickup


_PROVIDERS = frozenset({"cainiao", "fengchao", "jd", "pdd"})
_FLAGS = ("pickup_code_conflict", "pickup_code_needs_review", "status_conflict", "owner_conflict", "carrier_conflict",
          "manual_override_needs_review")


def _text(value, maximum=80):
    return value[:maximum] if isinstance(value, str) else ""


def _rows(value):
    return (row for row in value if isinstance(row, dict)) if isinstance(value, list) else ()


def _current(parcel, clock):
    if (not isinstance(parcel.get("status"), str) or parcel.get("status") not in {"pending", "in_transit"} or parcel.get("absent")
            or parcel.get("manual_collected") or parcel.get("record_kind") == "order"):
        return False
    # Reuse the web/App semantics: no fetch timestamp substitution, and any
    # undated/relative text node keeps a pending parcel currently visible.
    return parcel.get("status") == "in_transit" or current_pickup(parcel, now=clock)


def _source_ids(parcel):
    sources = list(_rows(parcel.get("sources")))
    ids = {_text(source.get("account_id")) for source in sources if not source.get("absent")}
    if not sources and not parcel.get("absent"):
        ids.add(_text(parcel.get("account_id")))
    return ids - {""}


def _covered_elsewhere(parcel, account_id, accounts):
    code = _text(parcel.get("pickup_code"), 160).strip()
    if (parcel.get("status") != "pending" or not code or not parcel.get("tracking_number_complete")
            or any(parcel.get(flag) for flag in _FLAGS)):
        return False
    present = _source_ids(parcel)
    for source in _rows(parcel.get("pickup_code_sources")):
        other = _text(source.get("account_id"))
        account = accounts.get(other)
        if (other == account_id or other not in present or account is None
                or source.get("status") != "pending" or source.get("absent")
                or source.get("eligible") is not True or not isinstance(source.get("health"), str)
                or source.get("health") not in {"ready", "success"}
                or _text(source.get("pickup_code"), 160).strip() != code):
            continue
        if (account_query_health(account)["kind"] == "ready"
                and account_login_state(account)["kind"] == "authenticated"):
            return True
    return False


def _partial_scope(account):
    message = account.get("message")
    message = message if isinstance(message, str) else ""
    if "拼多多订单分页尚未完整结束。" in message:
        return "订单列表未全部返回，可能遗漏尚未出现在清单的新包裹；后台会按计划继续查询。", True
    if account.get("provider") == "jd" and re.match(
            r"^京东已返回订单列表，其中 [1-9][0-9]{0,5} 个独立业务详情暂不支持；", message):
        return "京东订单列表已返回，部分独立业务暂不支持物流详情；已有包裹保留。", False
    return "本轮部分物流详情尚未返回，已有取件码和轨迹保留；后台会继续补查。", False


def build_account_attention(accounts, parcels, *, clock=None):
    """Compute once from deduplicated physical parcels and current auth metadata.

    Counts are linked records, not a claim that each record failed. Unknown
    coverage must never be described as zero parcels or no pickup impact.
    """
    clock = clock or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        raise ValueError("attention clock must include its timezone")
    by_id = {_text(a.get("id")): a for a in _rows(accounts)
             if _text(a.get("id")) and isinstance(a.get("provider"), str) and a["provider"] in _PROVIDERS}
    linked = {identity: {} for identity in by_id}
    for parcel in _rows(parcels):
        identity = _text(parcel.get("id"))
        if not identity or not _current(parcel, clock):
            continue
        for account_id in _source_ids(parcel) & by_id.keys():
            linked[account_id][identity] = parcel
    items = []
    for account_id, account in by_id.items():
        login, query = account_login_state(account), account_query_health(account)
        saved = type(account.get("has_credentials")) in (bool, int) and account["has_credentials"] == 1
        if not saved or (login["kind"] not in {"expired", "verification"}
                         and query["kind"] in {"unconnected", "ready", "waiting", "syncing"}):
            continue
        current = list(linked[account_id].values())
        pending = [p for p in current if p.get("status") == "pending"]
        covered = sum(_covered_elsewhere(p, account_id, by_id) for p in pending)
        moving = sum(p.get("status") == "in_transit" for p in current)
        pickup = len(pending) > covered
        impact = "pickup" if pickup else "coverage"
        kind, tone, action = "query", "warning", "retry"
        if query["kind"] == "paused":
            if not current:
                continue
            kind, tone, action, title = "paused", "info", "inspect", "自动查询已暂停"
            impact = "none"
            reason = "此账号已停用，不会自动更新；历史资料保留，可在账号管理恢复查询。"
        elif login["kind"] == "expired" or query["kind"] == "auth":
            kind, tone, action, title = "login", "danger", "login", "登录已失效"
            reason = "平台明确要求重新登录；在此账号完成授权后才能继续查询。"
        elif login["kind"] == "verification" or query["kind"] == "verification":
            kind, tone, action, title = "verification", "danger", "verify", "需要本人验证"
            reason = "平台要求完成安全验证；在此账号的官方验证页处理。"
        elif query["kind"] == "partial":
            kind, title = "partial", "部分物流未返回"
            reason, incomplete_list = _partial_scope(account)
            if login["kind"] == "authenticated":
                reason = "已登录。" + reason
            if not current and not incomplete_list:
                # No known active rows does not prove that missing details
                # belong only to history. Keep this a quiet coverage notice.
                tone, impact, action = "info", "coverage", "inspect"
        else:
            title, reason = {
                "invalid_response": ("订单接口解析失败", "平台返回格式暂时无法识别；需要修复接口适配，已有清单保留。"),
                "network": ("联网查询失败", "NAS 本次未能连接平台；后台会稍后重试，已有清单保留。"),
                "rate_limit": ("平台限制查询频率", "后台正在降低查询频率；请等待下轮重试，避免连续刷新。"),
                "upstream": ("平台查询失败", "平台本次未返回可用结果；后台会稍后重试，已有清单保留。"),
                "unknown": ("查询状态需检查", "尚未确认可用查询结果；请查看最近查询记录。"),
            }.get(query["kind"], ("查询状态需检查", "尚未确认可用查询结果；请查看最近查询记录。"))
            if (query["kind"] == "invalid_response" and account.get("provider") == "jd"
                    and isinstance(account.get("message"), str)
                    and account["message"].startswith("京东订单响应缺少有效 orderList，不能确认本次同步完整。")):
                title = "京东未返回订单列表"
                reason = "平台本次没有提供可解析的订单列表；原因尚未确认，不能当作没有订单。已有记录保留，请核对下单账号与查询日期。"
            reason += "当前没有登录失效证据，无需因此重新登录。"
            if query["kind"] in {"rate_limit", "unknown"}:
                action = "inspect"
        if impact == "pickup":
            reason += f"关联 {len(pending)} 件当前待取，取件状态可能更新不全。"
        elif impact == "coverage":
            if covered:
                reason += f"已知 {covered} 件待取另有正常来源提供同码；新包裹覆盖仍需留意。"
            else:
                reason += "可能影响新包裹发现或在途更新，不代表没有包裹。"
        items.append({
            "account_id": account_id, "kind": kind, "tone": tone, "title": title, "reason": reason,
            "impact": impact, "action": action, "pending_count": len(pending), "in_transit_count": moving,
            "covered_count": covered,
            "last_attempt": account.get("last_attempt") if _query_time(account.get("last_attempt")) else "",
            "last_success": account.get("last_success") if _query_time(account.get("last_success")) else "",
        })
    priority = {"pickup": 0, "coverage": 1, "none": 2}
    items.sort(key=lambda item: (priority[item["impact"]], item["tone"] != "danger", item["account_id"]))
    return {"schema_version": 1,
            "action_count": sum(i["tone"] != "info" and i["action"] != "inspect" for i in items),
            "pickup_count": sum(i["impact"] == "pickup" for i in items),
            "coverage_count": sum(i["impact"] == "coverage" for i in items), "items": items}
