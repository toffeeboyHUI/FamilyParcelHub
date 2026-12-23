"""Read-only PDD consumer capture parser and authenticated private browser RPC.

The worker drives the ordinary official website. This module never constructs
anti_content, contacts a signing service, or receives browser cookies.
"""
from __future__ import annotations

import ipaddress
import json
import math
import re
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from .base import Parcel, ProviderError, SyncResult

_TIMEOUT = httpx.Timeout(180.0, connect=10.0, pool=10.0, write=20.0)
_MAX_RESPONSE = 16 * 1024 * 1024
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")


def _account_identity(value: Any) -> dict[str, str]:
    """Only the authenticated worker's numeric user UID is a known principal."""
    if not isinstance(value, dict):
        _fail()
    principal = value.get("provider_account_id")
    principal = principal if isinstance(principal, str) and re.fullmatch(r"[1-9][0-9]{0,31}", principal) else ""
    # No bound-phone or nickname path has been verified for the orders page.
    return {"provider_account_id": principal, "alias": "", "phone_verified_full": "", "phone_masked": "",
            "evidence": "account_cookie" if principal else "authenticated_session"}
_KINDS = {"auth_expired", "verification_required", "rate_limited", "schema", "upstream_error"}
_MESSAGES = {
    "auth_expired": "拼多多浏览器登录已失效或绑定已更新，请重新连接；之前的记录已保留。",
    "verification_required": "拼多多要求人工安全验证，请在官方登录画面完成；之前的记录已保留。",
    "rate_limited": "拼多多查询过于频繁，已暂停重试；之前的记录已保留。",
    "schema": "拼多多查询结果结构或分页无法确认，未视为没有快递；之前的记录已保留。",
    "upstream_error": "拼多多浏览器查询暂未完成，请稍后重试；之前的记录已保留。",
    "expired": "拼多多登录画面已过期，请重新打开此账号的登录画面。",
    "qr_not_ready": "拼多多官方二维码尚未就绪或已失效，请重新获取，或打开网页验证。",
}
_AUTH_CODES = {40001, 40020, 43058, 54016, 54017}
_VERIFY_CODES = {40017, 45054, 54001, 54002, 54003, 54006}
_TRANSPORT_CODES = {"GOT", "SEND", "ARRIVAL", "DEPARTURE", "OTHER", "SIGNED", "IN_CABINET"}
_ORDER_CODES = {"CREATE", "CONFIRM", "PRINT", "PICK", "PAY", "PAID", "CANCEL"}
_WITHDRAWAL_TEXT = r"已取件|已领取|已取出|已取走|(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]|已.{0,12}取[出走].{0,5}签收"
_MOVING_TEXT = r"(?:已|正|正在)离开|(?:正|正在)?发往|(?:已|正在)运往|(?:已|正在)到达.{0,45}(?:转运中心|分拨中心|网点)|到达.{0,45}(?:分拣中心|转运中心|分拨中心)|运输中|正在运输|正在转运|派送中|正在派送|配送中|正在配送|派件中|继续派送|已揽收|已揽件|已发货|准备签收"
_DELIVERED_TEXT = r"(?:已|已经)送达|配送(?:已)?完成|(?:已|已经)完成配送|(?:已|已经)?派送成功|(?:已|已经)投递|(?:已|已经)派送至(?:本人|收件人|客户|您|你)"
_DELIVERY_NEGATIVE = r"(?:未|尚未|没有|未能|无法|不能|预计|预估|计划|待|等待|准备|即将|将于|正在).{0,16}(?:送达|完成配送|配送完成|派送成功|投递|派送至)|(?:配送|派送|投递)(?:尚未|未|没有|无法|不能).{0,6}(?:完成|成功)|(?:配送|派送|投递)(?:失败|不成功|未成功)|(?:预计|预估|计划|将于).{0,30}(?:配送(?:已)?完成|派送成功|投递)"
_TRANSIT_DELIVERY = r"(?:(?:已|已经)(?:送达|投递|派送)|(?:已|已经)?(?:到达|派送成功))(?:(?!收件人|本人|客户|您|你)[^，。；;]){0,60}(?:配送站|配送中心|分拣中心|分拨中心|转运中心|网点|营业部|物流中心|处理中心|营业点|营业站|快递营业厅)"
_DELIVERED_LABELS = {"已送达", "配送完成", "配送已完成", "已完成配送", "已派送成功", "派送成功", "已投递", "已派送至本人", "已派送至收件人", "已派送至客户", "DELIVERED"}
_HOME_PLACE_TEXT = r"(?:已|已经)放(?:置)?(?:在|至|到)[^，。；;\n]{0,40}?(?:家门口|门口)(?=$|[\s，。；;！!、\]】)）])"
_HOME_CONSENT = r"(?:客户|收件人|您|你)(?:已)?同意"
_HOME_UNCONFIRMED = r"(?:未经|未征得|未取得|未获得|未获|没有得到)[^，。；;]{0,8}(?:客户|收件人|您|你)(?:的)?同意|(?:客户|收件人|您|你)(?:尚未|未|没有|并未|不|并不)同意|(?:客户|收件人|您|你)(?:已)?同意[吗么?？]|(?:未|尚未|没有|未能|准备|正在|预计|计划|将要|即将).{0,6}(?:已|已经)?放(?:在|至|到|置)|(?:如果|若|如|是否|等待|待).{0,6}(?:客户|收件人|您|你)(?:已)?同意"
_HOME_OTHER_PLACE = r"快递柜|自提柜|柜机|驿站|代收点|服务站|自提点|门卫|保安|前台|中转|转运|分拣|分拨|配送站|配送中心|网点|营业厅|营业部|营业点"
_STAGE_LABELS = {"已签收", "签收成功", "快件签收", "已妥投", "妥投", "已投递", "派件中", "派送中", "配送中", "运输中", "已揽收", "已发货", "待取件", "待领取", "已入柜", "已入库", "已取件", "已领取", "已放家门口"} | _DELIVERED_LABELS
_CAPTURE_WARNINGS = {
    "本轮订单达到采集上限，未声称完整历史。": "本轮达到订单采集上限。",
    "本轮先查询已取得订单的物流详情，历史分页保留为部分结果。": "分页时间预算已用完，本轮转查已取得订单的详情。",
    "自然滚动未返回下一页或明确结束，保留为部分结果。": "自然滚动未返回下一页或结束标记。",
    "订单分页未推进，未把重复页面当作完整结果。": "分页游标未继续推进。",
    "部分订单未取得官方详情响应。": "部分订单详情尚未取得。",
    "部分真实运单未取得物流详情，未补造轨迹。": "部分真实运单物流详情尚未取得。",
    "拆包物流尚未逐一确认，保留为部分结果。": "部分拆包物流尚未逐一确认。",
    "本轮浏览器查询达到时间上限，已有记录继续保留。": "本轮查询时间预算已用完，下一轮继续轮转详情。",
    "拼多多订单请求未完整完成，原有记录已保留。": "部分官方请求未完整结束。",
    "相关订单请求尚未完整结束，本轮未覆盖原有加密会话。": "部分请求尚未完整结束，原有授权未覆盖。",
    "本轮会话更新未能保存，原有加密会话继续保留。": "本轮会话更新未保存，原有授权已保留。",
}


def _coverage_warnings(bundle: dict, terminal: bool, *, scope_explained: bool = False) -> list[str]:
    coverage = bundle.get("coverage")
    coverage = coverage if isinstance(coverage, dict) else {}
    paging = {"order_limit": "订单采集数量达到上限，尚未覆盖完整历史；这不代表登录失效。", "page_limit": "分页轮数达到上限。",
              "time_budget": "分页时间预算已用完。", "scroll_stalled": "自然滚动未返回后续页。",
              "cursor_stalled": "分页游标未继续推进。"}
    detail = {"time_budget": "详情查询时间预算已用完，下一轮继续轮转。",
              "network_error": "详情请求未完整结束。", "missing_responses": "部分详情响应尚未取得。"}
    paging_stop, detail_stop = coverage.get("pagination_stop"), coverage.get("detail_stop")
    output = ([] if terminal and scope_explained else ["列表分页已明确结束，本轮仍有信息待确认。"] if terminal else
              ["拼多多订单分页尚未完整结束。" + (paging.get(paging_stop, "") if isinstance(paging_stop, str) else "")])
    stop = detail.get(detail_stop) if isinstance(detail_stop, str) else None
    if stop and not (detail_stop == "missing_responses" and scope_explained):
        output.append(stop)
    rows = bundle.get("warnings")
    if isinstance(rows, list):
        for row in rows[:100]:
            if not isinstance(row, str) or row not in _CAPTURE_WARNINGS:
                continue
            if scope_explained and row == "部分真实运单未取得物流详情，未补造轨迹。":
                continue
            if row == "本轮订单达到采集上限，未声称完整历史。" and paging_stop == "order_limit":
                continue
            if row == "本轮浏览器查询达到时间上限，已有记录继续保留。" and detail_stop == "time_budget":
                continue
            output.append(_CAPTURE_WARNINGS[row])
    return list(dict.fromkeys(output))


def _fail(kind: str = "schema") -> None:
    raise ProviderError(kind, _MESSAGES[kind])


def _text(value: Any) -> str:
    return str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def _first(obj: dict, *names: str) -> str:
    return next((_text(obj.get(name)) for name in names if _text(obj.get(name))), "")


def _field(obj: dict, *names: str) -> Any:
    return next((obj[name] for name in names if name in obj), None)


def _number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,12}", value):
        return int(value)
    return None


def _failure_payload(raw: dict) -> None:
    for name in ("error_code", "errorCode", "errcode", "retcode", "errno"):
        if name in raw:
            code = _number(raw[name])
            if code in _AUTH_CODES:
                _fail("auth_expired")
            if code in _VERIFY_CODES:
                _fail("verification_required")
            if code not in (0, None) or code is None and raw[name] is not None:
                _fail("upstream_error")
    code = _number(raw.get("code"))
    if code in _AUTH_CODES:
        _fail("auth_expired")
    if code in _VERIFY_CODES:
        _fail("verification_required")
    if ("success" in raw and raw["success"] is not True) or ("ok" in raw and raw["ok"] is not True):
        _fail("upstream_error")
    if raw.get("error") or raw.get("error_msg") or raw.get("errorMsg"):
        _fail("upstream_error")


def _body(raw: Any, keys: tuple[str, ...]) -> dict:
    """Accept only known object envelopes, never arbitrary recursive matches."""
    if not isinstance(raw, dict):
        _fail()
    _failure_payload(raw)
    if any(key in raw for key in keys):
        return raw
    for wrapper in ("result", "data"):
        nested = raw.get(wrapper)
        if isinstance(nested, dict):
            _failure_payload(nested)
            if any(key in nested for key in keys):
                return nested
    _fail()


def _order_id(raw: dict) -> str:
    values = []
    for key in ("order_sn", "orderSn"):
        if key not in raw or raw[key] is None or raw[key] == "":
            continue
        value = _text(raw[key])
        if not value or len(value) > 128:
            _fail()
        values.append(value)
    if len(set(values)) > 1:
        _fail()
    return values[0] if values else ""


def _order_binding(raw: dict, expected: str) -> None:
    """An outer capture ID must never overwrite an explicit inner order ID."""
    actual = _order_id(raw)
    if actual and actual != expected:
        _fail()


def _tracking(raw: dict, order_id: str) -> str:
    values = [_text(raw[key]) for key in ("tracking_number", "trackingNumber", "tracking_no", "waybill_no") if key in raw and _text(raw[key])]
    if len(set(values)) > 1:
        _fail()
    value = values[0] if values else ""
    if value == order_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{4,79}", value):
        return ""
    return value


def _when(raw: dict) -> str:
    # Preserve complete source dates. Relative displayTime must not mask the
    # same node's actual timestamp/time; never date "today" using query time.
    display_keys = ("display_time", "displayTime", "time", "create_time", "createTime")
    for key in (*display_keys, "timestamp", "time_stamp", "timeStamp"):
        value = raw.get(key)
        if isinstance(value, str) and re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}[T ]\d{1,2}:\d{2}", value.strip()) and _stamp(value.strip()) is not None:
            return value.strip()
    for key in ("timestamp", "time_stamp", "timeStamp", "time", "create_time", "createTime"):
        value = raw.get(key)
        if isinstance(value, bool):
            continue
        try:
            numeric = float(value)
            if not math.isfinite(numeric):
                continue
            if numeric > 100_000_000_000:
                numeric /= 1000
            if 946684800 <= numeric <= 4133980800:
                return datetime.fromtimestamp(numeric, timezone(timedelta(hours=8))).isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return next((raw[key].strip() for key in display_keys if isinstance(raw.get(key), str) and raw[key].strip()), "")


def _stamp(value: str) -> float | None:
    if not re.match(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", value):
        return None
    try:
        date = datetime.fromisoformat(value.replace("/", "-").replace("Z", "+00:00"))
        return (date if date.tzinfo else date.replace(tzinfo=timezone(timedelta(hours=8)))).timestamp()
    except ValueError:
        return None


def _unconfirmed_home_placement(text: str) -> bool:
    return bool("门口" in text and re.search(_HOME_UNCONFIRMED, text))


def _consented_home_placement(text: str) -> bool:
    """A carrier's completed agreed doorstep drop, never personal pickup proof."""
    if "门口" not in text or _unconfirmed_home_placement(text):
        return False
    consent = re.search(_HOME_CONSENT, text)
    if not consent or re.match(r"[吗么?？]", text[consent.end():]):
        return False
    return any(not re.search(_HOME_OTHER_PLACE, match.group()) for match in re.finditer(_HOME_PLACE_TEXT, text))


def _status(text: str, code: str = "", pickup: str = "") -> str:
    if any(x in text for x in ("拒收", "退回", "丢失", "破损", "配送异常", "运输异常", "配送失败", "派送失败", "投递失败")):
        return "exception"
    not_collected = bool(re.search(r"(?:未|尚未|没有|非|待|等待|准备|即将).{0,5}(?:本人签收|签收|妥投|取件|领取|取出|取走)|签收(?:失败|未成功|不成功)", text) or re.search(_DELIVERY_NEGATIVE, text) or _unconfirmed_home_placement(text))
    explicit_recipient = bool(re.search(r"(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]", text))
    if explicit_recipient and not not_collected:
        return "collected"
    home_delivery = _consented_home_placement(text)
    personal_delivery = bool(re.search(r"(?:已|已经)(?:派送至|送达)(?:本人|收件人|客户|您|你)", text) or home_delivery) and not not_collected
    if re.search(r"(?:快递员|揽收员|寄件员|揽件员|派件员|配送员|上门|寄件).{0,8}(?:已)?(?:取件|取走|取出|领取)", text) and not personal_delivery:
        return "in_transit"
    # A recipient's actual withdrawal overrides a stale pickup code. A depot's
    # receipt of the parcel, however, is still awaiting recipient collection.
    recipient_collected = bool(re.search(_WITHDRAWAL_TEXT + r"|本人签收|本人.{0,3}已签收|客户已签收", text))
    if recipient_collected and not not_collected:
        return "collected"
    station_arrival = bool(re.search(r"(?:已到达|暂存|已存放|已送达|已送至|已投递|已派送(?:成功)?|派送成功|放入|入库)(?:(?!发往|前往|下一站|即将|准备)[^，。；;]){0,80}(?:代收点|驿站|服务站|自提点|快递柜|自提柜|柜机|丰巢)", text))
    # A cabinet name alone does not turn the carrier's final signature into
    # temporary storage. Explicit proxy receipt and collection instructions
    # remain pending; a platform completion is not a claim of personal proof.
    station_receipt = bool(re.search(r"代收(?!点)|代签|(?:签收人[:：\s]*|由)[^，。；;]{0,12}(?:门卫|保安|前台)|签收人[:：\s]*[^，。；;]{0,12}代收点", text))
    explicit_waiting = any(x in text for x in ("待取件", "待自提", "等待领取", "等待取件", "请取件", "请领取", "请自提", "请自取", "等待自提", "待自取")) or bool(re.search(r"(?:请|等待|待).{0,12}(?:取件(?!码)|领取|自提|自取)", text))
    explicit_waiting = explicit_waiting or bool(re.search(r"代收点|驿站|快递柜|自提柜|柜机|丰巢", text)
        and re.search(r"(?:收件人|您|客户|请)[^，。；;]{0,8}凭(?:取件码|提货码|码)[^，。；;]{0,50}(?:领取|取件(?!码))", text))
    signed_text = bool(re.search(r"已签收|签收成功|已由[^，。；;]{1,48}签收|(?:已|已经)妥投", text))
    explicit_storage = bool(re.search(r"已入柜|暂存|已存放|(?:放入|放在|存放在|入库).{0,80}(?:代收点|驿站|服务站|自提点|快递柜|自提柜|柜机|丰巢)|(?:自提柜|快递柜|柜机|丰巢).{0,20}(?:存放|入库)", text)) or signed_text and "已入库" in text
    if station_receipt or explicit_waiting:
        return "pending"
    if re.search(_TRANSIT_DELIVERY, text) and not re.search(_DELIVERY_NEGATIVE, text):
        return "in_transit"
    if explicit_storage:
        return "pending"
    if re.search(r"(?:已|已经)派送(?!成功|至(?:本人|收件人|客户|您|你))", text) and not station_arrival:
        return "in_transit"
    # A latest carrier movement node outranks a stale aggregate IN_CABINET or
    # SIGNED hint. Transit-centre inventory is not recipient pickup arrival.
    if re.search(_MOVING_TEXT, text):
        return "in_transit"
    if signed_text and not not_collected:
        return "collected"
    if station_arrival:
        return "pending"
    if re.search(_DELIVERED_TEXT, text) and not not_collected:
        return "collected"
    if home_delivery and not not_collected:
        return "collected"
    waiting = any(x in text for x in ("已入库", "存放在", "暂存", "已送至驿站", "已到驿站"))
    if waiting:
        return "pending" if pickup or code == "IN_CABINET" else "unknown"
    if not_collected:
        return "pending" if code == "IN_CABINET" else "in_transit" if code in _TRANSPORT_CODES - {"SIGNED", "IN_CABINET"} else "unknown"
    # A cabinet may retain its old pickup code after delivery. The actual
    # carrier completion node outranks that instruction; "凭取件码" describes
    # how a completed signature happened, not a new request to collect it.
    if code == "SIGNED":
        return "collected"
    if code == "IN_CABINET":
        return "pending"
    if code in _TRANSPORT_CODES:
        return "in_transit"
    return "unknown"


def transport_status(text: str, code: str = "") -> str:
    """Shared classification for explicit carrier evidence, never order state."""
    return "unknown" if _order_workflow_text(text) else _status(text, code)


def transport_event_status(event: Any) -> str:
    """Classify one physical node, using only actual source completion labels.

    Cached text-derived labels never establish completion. Explicit collection
    instructions, courier movement and negation retain their text precedence.
    An order's business completion is excluded even when paired with SIGNED.
    """
    if not isinstance(event, dict) or event.get("state_scope") == "unmatched_lifecycle":
        return "unknown"
    text = _first(event, "text", "info", "description", "desc", "context")
    if not text or _order_workflow_text(text):
        return "unknown"
    state = transport_status(text)
    source_stages = []
    if event.get("stage_origin") == "source":
        source_stages.append(event.get("stage"))
    if isinstance(event.get("stages"), list):
        source_stages.extend(stage.get("stage") for stage in event["stages"]
                             if isinstance(stage, dict) and stage.get("origin") == "source")
    source_stages.extend(event.get(key) for key in ("status_desc", "statusDesc", "status_name", "statusName", "status_text", "statusText", "status", "track_type"))
    if (event.get("state_scope") == "courier_collection" and state in {"collected", "unknown"}
            and ("已取件" in text or "已取件" in source_stages)
            and not re.search(r"本人|收件人|客户|您|你|签收|已取走|已领取", text)
            and not re.search(r"(?:未|尚未|没有|非|待|等待|准备|即将).{0,5}(?:取件|领取|取出|取走)", text)):
        return "in_transit"
    waiting_stage = any(isinstance(stage, str) and stage.strip() in {
        "待取件", "待领取", "已入柜"} for stage in source_stages)
    personal = state == "collected" and re.search(_WITHDRAWAL_TEXT + r"|本人签收|本人.{0,3}已签收|客户已签收", text)
    if waiting_stage and state in {"unknown", "collected"} and not personal:
        return "pending"
    if state != "unknown":
        return state
    code = _first(event, "real_status", "realStatus", "status", "pdd_status", "pddStatus").upper()
    complete = code == "SIGNED" or any(isinstance(stage, str) and stage.strip() in {
        "已签收", "签收成功", "快件签收", "已妥投", "妥投", "已取件", "已领取", *_DELIVERED_LABELS} for stage in source_stages)
    return transport_status(text, "SIGNED") if complete else state


def transport_completion_kind(event: Any) -> str:
    """Separate explicit recipient withdrawal from platform delivery receipt."""
    if transport_event_status(event) != "collected":
        return ""
    text = _first(event, "text", "info", "description", "desc", "context")
    if _consented_home_placement(text):
        return "carrier_receipt"
    withdrawal = re.search(_WITHDRAWAL_TEXT, text) and not re.search(
        r"非本人|不是本人|并非本人|未经本人|误签|错签|未实际|取件失败", text)
    return "recipient_withdrawal" if withdrawal else "carrier_receipt"


def pickup_location(text: Any) -> str:
    """Use only an explicit pickup-address instruction, never a transit city."""
    if not isinstance(text, str) or transport_status(text) != "pending":
        return ""
    match = re.search(r"取件地址\s*[:：]\s*([^，,。；;\n]{2,160})", text)
    if not match:
        return ""
    place = match[1].strip()
    return "" if re.fullmatch(r"[\d\s+()-]+", place) or re.search(r"客服电话|投诉|网点电话|电话[:：]", place) else place


def transport_stage(event: Any) -> dict[str, str]:
    """Keep explicit short labels; text-derived display labels never set status."""
    if not isinstance(event, dict):
        return {}
    for key in ("stage", "status_desc", "statusDesc", "status_name", "statusName", "status_text", "statusText", "status", "track_type"):
        label = event.get(key)
        if isinstance(label, str) and label.strip() in _STAGE_LABELS:
            if key == "stage" and event.get("stage_origin") == "derived":
                continue  # Recompute cached display guesses from the real text.
            origin = event.get("stage_origin") if key == "stage" else "source"
            return {"stage": label.strip(), "stage_origin": origin if origin in ("source", "derived") else "source"}
    text = _first(event, "text", "info", "description", "desc", "context")
    if not text or _order_workflow_text(text):
        return {}
    state, label = transport_status(text), ""
    code = _first(event, "real_status", "realStatus", "status", "pdd_status", "pddStatus").upper()
    negative_signature = bool(re.search(r"(?:未|尚未|没有|非|待|等待|准备|即将).{0,5}(?:本人签收|签收|妥投)|签收(?:失败|未成功|不成功)", text))
    if code == "SIGNED" and state in ("pending", "collected", "unknown") and not negative_signature:
        return {"stage": "已签收", "stage_origin": "source"}
    elif not negative_signature and re.search(r"已签收|签收成功|已由[^，。；;]{1,48}签收|(?:已|已经)妥投", text):
        label = "已签收"
    elif re.search(_DELIVERED_TEXT, text) and state == "collected":
        if re.search(r"配送(?:已)?完成|(?:已|已经)完成配送", text):
            label = "配送完成"
        elif re.search(r"派送成功", text):
            label = "派送成功"
        elif re.search(r"(?:已|已经)投递", text):
            label = "已投递"
        else:
            delivered_to = re.search(r"(?:已|已经)派送至(?:本人|收件人|客户|您|你)", text)
            label = delivered_to.group() if delivered_to else "已送达"
    elif _consented_home_placement(text) and state == "collected":
        label = "已放家门口"
    elif "已投递" in text:
        label = "已投递"
    elif state == "collected":
        label = "已取件"
    elif re.search(r"派件中|派送中|正在派送|配送中|正在配送|继续派送", text):
        label = "派件中"
    elif state == "pending":
        label = "待取件"
    elif state == "in_transit":
        label = "已揽收" if re.search(r"已揽收|已揽件", text) else "运输中"
    return {"stage": label, "stage_origin": "derived"} if label else {}


def transport_state_event(events: Any) -> dict[str, str] | None:
    """Return a chronologically supported latest real carrier node.

    Stored events may predate the parser fix. Multiple undated/partially dated
    nodes do not prove which happened last, so they cannot repair a terminal
    state. No observation time or business summary participates in this proof.
    """
    if not isinstance(events, list) or not events:
        return None
    physical = []
    for event in events:
        if not isinstance(event, dict):
            return None
        if event.get("state_scope") == "unmatched_lifecycle":
            continue
        text = _first(event, "text", "info", "description", "desc", "context")
        if not text:
            return None
        if _order_workflow_text(text):
            continue
        when = _when(event)
        if not when and isinstance(event.get("at"), str):
            when = event["at"].strip()
        physical.append({**event, "time": when, "text": text})
    if not physical or len(physical) > 1 and not all(_stamp(event["time"]) is not None for event in physical):
        return None
    latest = _latest(physical)
    newest = _stamp(latest["time"])
    state = transport_event_status(latest)
    if newest is not None and any(_stamp(event["time"]) == newest and transport_event_status(event) != state for event in physical):
        return None
    return {"time": latest["time"], "text": latest["text"], "status": state}


def transport_completion_event(events: Any) -> dict[str, str] | None:
    """Recover completion only from the latest unambiguous physical node."""
    event = transport_state_event(events)
    return {"time": event["time"], "text": event["text"]} if event and event["status"] == "collected" else None


def transport_lifecycle_conflict(events: Any) -> dict[str, Any] | None:
    """Flag possible later waybill reuse within one already-bound PDD order.

    A clear personal withdrawal is required. Every physical date must be real,
    and no later activity may start within 30 days or explicitly describe a
    return, redelivery or correction. The later nodes remain available for
    audit; this does not establish whose parcel the later activity concerns.
    Callers must already bind the same order and complete real waybill.
    """
    if not isinstance(events, list) or not 1 < len(events) <= 2000:
        return None
    physical = []
    for raw in events:
        if not isinstance(raw, dict):
            return None
        if raw.get("state_scope") == "unmatched_lifecycle":
            continue
        text = _first(raw, "text", "info", "description", "desc", "context")
        if not text:
            return None
        if _order_workflow_text(text):
            continue
        when = _when(raw) or _first(raw, "at")
        stamp = _stamp(when)
        if stamp is None or not re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}[T ]\d{1,2}:\d{2}", when):
            return None
        physical.append({"time": when, "text": text, "stamp": stamp, "status": transport_event_status(raw)})
    if len(physical) < 2:
        return None
    newest = max(row["stamp"] for row in physical)
    latest = [row for row in physical if row["stamp"] == newest]
    if len({row["status"] for row in latest}) != 1 or latest[0]["status"] not in {"pending", "in_transit"}:
        return None
    terminals = [row for row in physical if row["status"] == "collected" and re.search(_WITHDRAWAL_TEXT, row["text"])
                 and not re.search(r"非本人|不是本人|并非本人|未经本人|误签|错签|未实际|取件失败", row["text"])]
    if not terminals:
        return None
    completion = max(terminals, key=lambda row: row["stamp"])
    if any(row["stamp"] == completion["stamp"] and row["status"] != "collected" for row in physical):
        return None
    later = [row for row in physical if row["stamp"] > completion["stamp"]]
    if not later or min(row["stamp"] for row in later) - completion["stamp"] < 30 * 86400:
        return None
    reopen = r"退回|退货|退件|拒收|重派|重新派|再次派|二次派|重新配送|再次配送|二次配送|重新发货|重新发出|重寄|重新寄|改派|转寄|纠正|更正|误签|错签|签收异常|虚假签收|签收不实|未实际|未收到|撤回签收|撤销签收|取消签收"
    if any(re.search(reopen, row["text"]) for row in later):
        return None
    return {"kind": "post_collection_lifecycle",
            "completion": {key: completion[key] for key in ("time", "text")},
            "later": {key: latest[0][key] for key in ("time", "text", "status")}}


def transport_movement_conflict(events: Any) -> bool:
    """Undated or tied incompatible stages cannot establish latest movement."""
    if not isinstance(events, list):
        return False
    physical = [event for event in events if isinstance(event, dict)
                and event.get("state_scope") != "unmatched_lifecycle"
                and (text := _first(event, "text", "info", "description", "desc", "context"))
                and not _order_workflow_text(text)]
    states = [transport_event_status(event) for event in physical]
    if "in_transit" not in states or len(set(states)) < 2:
        return False
    stamps = [_stamp(_when(event) or _first(event, "at")) for event in physical]
    if any(stamp is None for stamp in stamps):
        return True
    latest = max(stamps)
    return len({state for state, stamp in zip(states, stamps) if stamp == latest}) > 1


def _order_workflow_text(text: str) -> bool:
    business = any(term in text for term in (
        "订单已提交", "下单成功", "支付成功", "付款成功", "商家备货", "等待商家发货", "订单已取消",
        "交易成功", "订单完成", "订单已完成", "订单关闭", "订单已关闭", "确认收货", "已收货",
    ))
    physical = bool(re.search(_WITHDRAWAL_TEXT + r"|已签收|签收成功|已由[^，。；;]{1,48}签收|(?:已|已经)妥投|本人签收|已揽收|运输中|派送中|配送中|已入库|待取件|" + _DELIVERED_TEXT, text) or _consented_home_placement(text))
    return business and not physical


def _events(rows: Any, *, order_only: bool = False, expected_order: str = "") -> tuple[list[dict], list[dict]]:
    if rows is None:
        return [], []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        _fail()
    transport, workflow = [], []
    for row in rows:
        if expected_order:
            _order_binding(row, expected_order)
        text = _first(row, "info", "text", "description", "content", "desc")
        if not text:
            _fail()
        code = _first(row, "real_status", "realStatus", "status", "pdd_status", "pddStatus").upper()
        event = {"time": _when(row), "text": text}
        if isinstance(row.get("state_scope"), str) and row["state_scope"] in {"unmatched_lifecycle", "courier_collection"}:
            event["state_scope"] = row["state_scope"]
        # PDD explicitly distinguishes order preparation from physical movement.
        is_order = order_only or code in _ORDER_CODES or _order_workflow_text(text)
        if not is_order:
            event.update(transport_stage(row))
        (workflow if is_order else transport).append(event)
    return _dedupe_events(transport), _dedupe_events(workflow)


def _dedupe_events(events: list[dict]) -> list[dict]:
    by_event = {}
    for event in events:
        identity = (event["time"], event["text"])
        if identity not in by_event:
            by_event[identity] = dict(event)
            continue
        old = by_event[identity]
        scopes = {old.get("state_scope"), event.get("state_scope")}
        if "courier_collection" in scopes:
            old["state_scope"] = "courier_collection"
        elif scopes != {"unmatched_lifecycle"}:
            old.pop("state_scope", None)
        stages = []
        for item in (old, event):
            candidates = list(item.get("stages") or [])
            if item.get("stage") and item.get("stage_origin") in ("source", "derived"):
                candidates.append({"stage": item["stage"], "origin": item["stage_origin"]})
            for stage in candidates:
                if isinstance(stage, dict) and stage.get("stage") in _STAGE_LABELS and stage.get("origin") in ("source", "derived") and stage not in stages:
                    stages.append(stage)
        if stages:
            chosen = next((stage for stage in stages if stage["origin"] == "source"), stages[0])
            old.update(stage=chosen["stage"], stage_origin=chosen["origin"])
            if len(stages) > 1:
                old["stages"] = stages
    unique = list(by_event.values())
    if unique and all(_stamp(e["time"]) is not None for e in unique):
        unique.sort(key=lambda event: _stamp(event["time"]))
    return unique


def _latest(events: list[dict]) -> dict:
    events = [event for event in events if event.get("state_scope") != "unmatched_lifecycle"]
    timed = [e for e in events if _stamp(e["time"]) is not None]
    # The official trace renderer takes traces[0] as its newest trace.
    return max(timed, key=lambda e: _stamp(e["time"])) if timed else (events[0] if events else {"time": "", "text": ""})


def _bootstrap_proof(bootstrap: Any, orders: list[dict]) -> tuple[int, str, bool]:
    if bootstrap is None:
        return 0, "", True
    if not isinstance(bootstrap, dict):
        _fail()
    _failure_payload(bootstrap)
    rows, count = bootstrap.get("orders"), bootstrap.get("count")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows) or type(count) is not int or count != len(rows) or not 0 <= count <= 300:
        _fail()
    proof = (bool(rows) and bootstrap.get("source") == "window.rawData.ordersStore.orders"
             and bootstrap.get("document_path") == "/orders.html"
             and bootstrap.get("endpoint") == "order_list_v4"
             and bootstrap.get("type") == "all"
             and bootstrap.get("use_v4_api") is True
             and bootstrap.get("next_offset_source") == "orders[-1].offset")
    # Validate the independent document's actual records, not merely a declared
    # count/cursor. The document itself is never sufficient authentication.
    by_id = {_order_id(order): order for order in orders}
    seen = set()
    for row in rows:
        _failure_payload(row)
        oid = _order_id(row)
        if not oid or oid in seen or oid not in by_id or by_id[oid] != row:
            _fail()
        seen.add(oid)
    next_value = bootstrap.get("next_offset")
    if next_value is not None and (isinstance(next_value, bool) or not isinstance(next_value, (str, int))):
        _fail()
    next_offset = _text(next_value)
    if rows:
        last_offset = rows[-1].get("offset")
        if isinstance(last_offset, bool) or not isinstance(last_offset, (str, int)) or not _text(last_offset) or _text(last_offset) == "0" or _text(last_offset) != next_offset:
            proof = False
    elif next_value not in (0, "", "0"):
        proof = False
    return count, next_offset, proof


def _validate_pages(pages: Any, order_count: int, *, bootstrap: Any = None, orders: list[dict] | None = None) -> bool:
    if not isinstance(pages, list) or not pages:
        _fail()
    bootstrap_count, bootstrap_next, bootstrap_valid = _bootstrap_proof(bootstrap, orders or [])
    total = bootstrap_count
    previous_next = ""
    previous_offset = ""
    previous_source = "missing"
    previous_page = None
    seen_offsets = set()
    proof = bootstrap_valid
    first_endpoint = pages[0].get("endpoint") if isinstance(pages[0], dict) else None
    for index, page in enumerate(pages):
        if not isinstance(page, dict) or page.get("success") is not True:
            _fail()
        if page.get("endpoint") not in ("order_list_v3", "order_list_v4"):
            _fail()
        if "source" in page and page["source"] != "xhr" or "type" in page and page["type"] != "all":
            proof = False
        count = page.get("count")
        if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 10000:
            _fail()
        request_page = page.get("request_page")
        if type(request_page) is not int or request_page < 1:
            proof = False
        # page is the actual official request page, not an observer's counter.
        if type(page.get("page")) is not int or page.get("page") != request_page:
            proof = False
        if not isinstance(page.get("terminal"), bool) or "offset" not in page or "next_offset" not in page:
            _fail()
        more = [page[key] for key in ("has_more", "hasMore") if key in page]
        if any(type(value) is not bool for value in more) or len(more) == 2 and more[0] != more[1] or count == 0 and any(more):
            _fail()
        if any(value is not None and (isinstance(value, bool) or not isinstance(value, (str, int))) for value in (page["offset"], page["next_offset"])):
            _fail()
        offset, next_offset = _text(page["offset"]), _text(page["next_offset"])
        if not index:
            # The current official service initializes offset=0. An empty
            # cursor is also explicit; null or a later cursor proves no start.
            if bootstrap is not None:
                if page.get("endpoint") != "order_list_v4" or request_page != 1 or offset != bootstrap_next:
                    proof = False
            elif request_page != 1 or page["offset"] not in (0, "", "0"):
                proof = False
        else:
            page_step = type(request_page) is int and type(previous_page) is int and request_page == previous_page + 1
            allowed_sources = {"orders[-1].offset"} if first_endpoint == "order_list_v4" else {"response.offset", "orders[-1].order_sn"}
            cursor_step = bool(previous_next) and offset == previous_next and offset not in seen_offsets and previous_source in allowed_sources
            if not page_step and not cursor_step:
                proof = False
            if previous_next and offset != previous_next:
                proof = False
            if offset and offset == previous_offset:
                proof = False
            if offset not in ("", "0") and offset in seen_offsets:
                proof = False
        if page.get("endpoint") != first_endpoint:
            proof = False
        if page["terminal"] and (index != len(pages) - 1 or count != 0):
            proof = False
        if offset not in ("", "0"):
            seen_offsets.add(offset)
        previous_next = next_offset
        previous_offset = offset
        previous_source = page.get("next_offset_source", "missing")
        previous_page = request_page
        total += count
    if total < order_count or order_count == 0 and total != 0:
        _fail()
    return proof and pages[-1]["terminal"] is True and pages[-1]["count"] == 0


def parse_capture_bundle(bundle: Any, credentials: dict[str, Any]) -> SyncResult:
    account_id, generation = _binding(credentials)
    if not isinstance(bundle, dict):
        _fail()
    _failure_payload(bundle)
    if type(bundle.get("schema_version")) is not int or bundle.get("schema_version") != 1 or bundle.get("provider") != "pdd":
        _fail()
    _binding({"account_id": bundle.get("account_id"), "generation": bundle.get("generation")})
    if bundle.get("account_id") != account_id or bundle.get("generation") != generation:
        _fail("auth_expired")
    if bundle.get("authenticated") is not True:
        _fail("auth_expired")
    if bundle.get("status") not in ("ready", "partial") or not isinstance(bundle.get("complete"), bool):
        _fail()
    if not _text(bundle.get("captured_at")) or _stamp(_text(bundle.get("captured_at"))) is None:
        _fail()
    orders = bundle.get("orders")
    if not isinstance(orders, list) or not all(isinstance(o, dict) for o in orders):
        _fail()
    if len(orders) > 10000:
        _fail()
    terminal = _validate_pages(bundle.get("pages"), len(orders), bootstrap=bundle.get("bootstrap"), orders=orders)
    complete = bundle["complete"] and terminal and bundle["status"] == "ready"
    warnings: list[str] = []
    no_waybill_detail_count = 0
    order_map: dict[str, dict] = {}
    for order in orders:
        _failure_payload(order)
        oid = _order_id(order)
        if not oid or len(oid) > 128:
            _fail()
        if oid in order_map:
            # Overlapping official pages can repeat the same exact record only.
            if order_map[oid] != order:
                _fail()
        order_map[oid] = order
    captures: dict[str, list[tuple[str, dict]]] = {oid: [] for oid in order_map}
    for collection in ("details", "shipments"):
        rows = bundle.get(collection)
        if not isinstance(rows, list):
            _fail()
        for item in rows:
            if not isinstance(item, dict) or not isinstance(item.get("raw"), dict):
                _fail()
            oid = _text(item.get("order_sn"))
            if oid not in captures:
                _fail()
            kind = "detail" if collection == "details" else item.get("kind")
            if kind not in ("detail", "shipping", "split"):
                _fail()
            _failure_payload(item["raw"])
            _order_binding(item, oid)
            _order_binding(item["raw"], oid)
            if item.get("source") == "document":
                if item.get("document_path") != ("/order.html" if kind == "detail" else "/goods_express.html"):
                    _fail()
            captures[oid].append((kind, item["raw"]))
    parcels: list[Parcel] = []
    detail_count = 0
    saved_credentials = {"account_id": account_id, "generation": generation}
    for key, limit in (("owner", 100), ("phone", 40)):
        value = credentials.get(key)
        if isinstance(value, str) and value.strip() and len(value.strip()) <= limit and not any(ord(c) < 32 or ord(c) == 127 for c in value):
            saved_credentials[key] = value.strip()
    owner = saved_credentials.get("owner", "")
    for oid, order in order_map.items():
        title_rows = _field(order, "order_goods", "orderGoods")
        if title_rows is not None and (not isinstance(title_rows, list) or not all(isinstance(g, dict) for g in title_rows)):
            _fail()
        title = " / ".join(filter(None, (_first(g, "goods_name", "goodsName", "goods_title") for g in (title_rows or []))))[:500]
        status_raw = _first(order, "order_status_prompt", "orderStatusPrompt", "status_prompt", "statusPrompt", "order_prompt")
        workflow: list[dict] = []
        order_rows = _field(order, "order_events", "orderEvents", "order_logs", "orderLogs")
        if order_rows is not None:
            _, workflow = _events(order_rows, order_only=True, expected_order=oid)
        candidates: dict[str, dict] = {}
        unidentified: list[tuple[dict, bool]] = []
        has_detail = False

        def add_package(raw: dict, *, transport_source: bool = False) -> None:
            nonlocal workflow
            _order_binding(raw, oid)
            number = _tracking(raw, oid)
            if not number:
                if _field(raw, "traces", "trace_list", "traceList") is not None:
                    unidentified.append((raw, transport_source))
                return
            candidate = candidates.setdefault(number, {"tracking": number, "carrier": "", "pickup": "", "location": "", "events": [], "status_raw": "", "code": "", "traces_seen": False})
            shipping = raw.get("shipping") if isinstance(raw.get("shipping"), dict) else {}
            _order_binding(shipping, oid)
            candidate["carrier"] = _first(raw, "shipping_name", "shippingName", "carrier") or _first(shipping, "shipping_name", "shippingName") or candidate["carrier"]
            candidate["pickup"] = _first(raw, "pick_code", "pickCode", "pickup_code", "pickupCode") or candidate["pickup"]
            candidate["location"] = _first(raw, "station_name", "stationName", "pickup_address", "pickupAddress") or candidate["location"]
            # List/detail business status is not a carrier delivery status.
            # Only explicit shipping/express records may contribute this hint.
            if transport_source:
                description = _first(raw, "pdd_status_desc", "pddStatusDesc", "status_desc", "statusDesc")
                if _order_workflow_text(description):
                    workflow.append({"time": "", "text": description})
                else:
                    candidate["status_raw"] = description or candidate["status_raw"]
                candidate["code"] = _first(raw, "pdd_status", "pddStatus", "status").upper() or candidate["code"]
            rows = _field(raw, "traces", "trace_list", "traceList")
            if rows is not None:
                physical, prep = _events(rows, expected_order=oid)
                candidate["events"].extend(physical)
                workflow.extend(prep)
                candidate["traces_seen"] = True

        add_package(order)
        for kind, raw in captures[oid]:
            if kind == "split":
                split = _body(raw, ("list",))
                _order_binding(split, oid)
                rows = split.get("list")
                if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
                    _fail()
                for item in rows:
                    if not _tracking(item, oid):
                        complete = False
                        warnings.append("拼多多拆包结果缺少明确运单，旧记录已保留。")
                    add_package(item, transport_source=True)
                continue
            if kind == "detail":
                detail = _body(raw, ("order_sn", "orderSn", "express_info", "expressInfo", "multi_express_infos", "multiExpressInfos"))
                _order_binding(detail, oid)
                if not any(key in detail for key in (
                    "order_goods", "orderGoods", "shipping_status", "shippingStatus", "combined_order_status", "combinedOrderStatus",
                    "order_status_prompt", "orderStatusPrompt", "status_prompt", "statusPrompt", "order_prompt",
                    "express_info", "expressInfo", "multi_express_infos", "multiExpressInfos", "tracking_number", "trackingNumber",
                )):
                    _fail()
                has_detail = True
                add_package(detail)
                rows = _field(detail, "order_events", "orderEvents", "order_logs", "orderLogs")
                if rows is not None:
                    _, extra = _events(rows, order_only=True, expected_order=oid)
                    workflow.extend(extra)
                nested = _field(detail, "express_info", "expressInfo")
                if nested is not None:
                    if not isinstance(nested, dict):
                        _fail()
                    add_package(nested, transport_source=True)
                multiple = _field(detail, "multi_express_infos", "multiExpressInfos")
                if multiple is not None:
                    if not isinstance(multiple, list) or not all(isinstance(item, dict) for item in multiple):
                        _fail()
                    for item in multiple:
                        add_package(item, transport_source=True)
            else:
                cabinet = None
                if "store" in raw:
                    # Official goods_express document bootstrap. Only this
                    # known path binds its sibling cabinetData to a waybill.
                    store = raw["store"]
                    if not isinstance(store, dict) or not isinstance(store.get("traceData"), dict):
                        _fail()
                    _failure_payload(store)
                    _order_binding(store, oid)
                    data = store["traceData"]
                    _failure_payload(data)
                    if not isinstance(data.get("shipping"), dict):
                        _fail()
                    explicit = data["shipping"]
                    _order_binding(explicit, oid)
                    if _order_id(explicit) != oid or not _tracking(explicit, oid):
                        _fail()
                    cabinet = store.get("cabinetData")
                    if cabinet is not None:
                        if not isinstance(cabinet, dict):
                            _fail()
                        # cabinetData.code is a pickup code, not an API result
                        # code. Explicit failure fields remain authoritative.
                        _failure_payload({key: value for key, value in cabinet.items() if key != "code"})
                        _order_binding(cabinet, oid)
                        for key in ("code", "address", "companyName"):
                            if key in cabinet and cabinet[key] is not None and not isinstance(cabinet[key], str):
                                _fail()
                        cabinet_number = _tracking(cabinet, oid)
                        if cabinet_number and cabinet_number != _tracking(explicit, oid):
                            _fail()
                else:
                    data = _body(raw, ("shipping", "traces", "trace_list", "traceList"))
                shipping = data.get("shipping", data)
                if not isinstance(shipping, dict):
                    _fail()
                if not any(key in shipping for key in ("traces", "trace_list", "traceList", "tracking_number", "trackingNumber", "pdd_status", "pddStatus")):
                    _fail()
                _order_binding(data, oid)
                add_package(shipping, transport_source=True)
                if cabinet is not None:
                    number = _tracking(shipping, oid)
                    candidate = candidates[number]
                    candidate["pickup"] = _first(cabinet, "code") or candidate["pickup"]
                    candidate["location"] = _first(cabinet, "address") or candidate["location"]
        if unidentified and len(candidates) == 1:
            number = next(iter(candidates))
            for raw, transport_source in unidentified:
                if not _tracking(raw, oid):
                    add_package({**raw, "tracking_number": number}, transport_source=transport_source)
        elif unidentified:
            complete = False
            warnings.append("拼多多物流轨迹缺少可核对的运单归属，旧记录已保留。")
        if candidates and status_raw:
            # Preserve the order summary with no invented event time. In
            # particular, order.updated_at cannot date a physical delivery.
            workflow.append({"time": "", "text": status_raw})
        workflow = _dedupe_events(workflow)
        if has_detail:
            detail_count += 1
        else:
            complete = False
            warnings.append("部分拼多多订单尚未取得详情，旧记录已保留。")
        if not candidates:
            if has_detail:
                no_waybill_detail_count += 1
            parcels.append(Parcel(source_id=f"order:{oid}", record_kind="order", order_id=oid, owner=owner, title=title,
                                  status="unknown", status_raw=status_raw, order_events=workflow))
            continue
        for number, candidate in candidates.items():
            events = _dedupe_events(candidate["events"])
            latest = _latest(events)
            summary = latest["text"] or candidate["status_raw"]
            pickup = candidate["pickup"]
            if not pickup:
                match = re.search(r"(?:取件码|提货码)[:：\s]*([A-Za-z0-9-]{3,20})", summary)
                pickup = match.group(1) if match else ""
            status = _status(summary, candidate["code"], pickup)
            uncertain_movement = transport_movement_conflict(events)
            movement = transport_state_event(events)
            lifecycle = transport_lifecycle_conflict(events)
            location = candidate["location"]
            if lifecycle:
                status, summary = "collected", lifecycle["completion"]["text"]
                latest = lifecycle["completion"]
                location = ""
                warnings.append("部分拼多多运单在明确取走后，较长间隔又出现新的活动轨迹；已保留原取走状态，后续轨迹需核对。")
            elif movement and movement["status"] == "collected":
                status, summary = "collected", movement["text"]
                latest = movement
            elif uncertain_movement:
                status, pickup, location = "unknown", "", ""
                complete = False
                warnings.append("部分拼多多物流节点的先后无法确认，未将其当作当前待取。")
            elif movement and movement["status"] == "pending":
                status = "pending"
            elif status == "in_transit" and movement and movement["status"] == "in_transit" and _stamp(movement["time"]) is not None:
                # Historical cabinet instructions do not survive a proven
                # later movement stage of this same shipment.
                pickup, location = "", ""
            # Explicit carrier completion invalidates the cabinet's historical
            # pickup code. Proxy receipt and temporary storage remain pending.
            if status == "collected":
                pickup = ""
            if status == "pending" and not location:
                location = pickup_location(summary)
            when = "" if uncertain_movement else latest["time"]
            parcels.append(Parcel(source_id=f"parcel:{oid}:{number}", tracking_number=number, carrier=candidate["carrier"],
                                  record_kind="parcel", order_id=oid, owner=owner, title=title, status=status,
                                  pickup_code=pickup, location=location, updated_at=when,
                                  collected_at=when if status == "collected" else "", status_raw=summary,
                                  events=events, order_events=workflow))
            if not candidate["traces_seen"] or not events:
                complete = False
                warnings.append("部分拼多多运单尚未取得物流详情，旧记录已保留。")
    if not complete:
        transport_count = sum(bool(item.events) for item in parcels if item.record_kind == "parcel")
        coverage = bundle.get("coverage") if isinstance(bundle.get("coverage"), dict) else {}
        unconfirmed = coverage.get("shipping_unconfirmed_orders")
        notes = ([f"{no_waybill_detail_count} 条已取得详情的订单未返回运单"] if no_waybill_detail_count else [])
        if type(unconfirmed) is int and 0 < unconfirmed <= len(order_map):
            notes.append(f"{unconfirmed} 条运输详情待确认")
        # Keep the authenticated capture prefix stable for shared query health.
        # Supplemental coverage counts follow it instead of breaking its grammar.
        scope = "、".join(notes) + "。" if notes else ""
        summary = f"本轮观察 {len(order_map)} 单，取得详情 {detail_count} 单、运输轨迹 {transport_count} 件；旧记录和已有详情已保留。{scope}"
        explained = type(unconfirmed) is int and 0 < unconfirmed <= len(order_map)
        warnings = [summary, *_coverage_warnings(bundle, terminal, scope_explained=explained), *warnings]
    identity = _account_identity(bundle["account_identity"]) if "account_identity" in bundle else None
    return SyncResult(parcels, saved_credentials, complete, list(dict.fromkeys(warnings)), account_identity=identity)


def _binding(credentials: Any) -> tuple[str, int]:
    if not isinstance(credentials, dict):
        _fail("auth_expired")
    account_id, generation = credentials.get("account_id"), credentials.get("generation")
    if not isinstance(account_id, str) or not _ID.fullmatch(account_id) or type(generation) is not int or not 1 <= generation <= 9007199254740991:
        _fail("auth_expired")
    return account_id, generation


def _browser_url(value: str) -> str:
    try:
        if not isinstance(value, str) or any(c.isspace() for c in value) or "\\" in value:
            raise ValueError
        parsed = urlparse(value)
        host = parsed.hostname or ""
        local = False
        try:
            ip = ipaddress.ip_address(host)
            local = ip.is_private or ip.is_loopback
        except ValueError:
            local = bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", host)) and ("." not in host or host.endswith((".local", ".lan", ".internal", ".localhost")))
        if parsed.scheme not in ("http", "https") or not local or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment or not 1 <= (parsed.port or (443 if parsed.scheme == "https" else 80)) <= 65535:
            raise ValueError
        return value.rstrip("/")
    except (ValueError, TypeError):
        raise ValueError("拼多多浏览器 RPC 必须指向显式配置的私网 HTTP(S) 服务。") from None


class PinduoduoProvider:
    def __init__(self, client: httpx.Client | None = None, *, browser_url: str = "", key_file: str | Path = ""):
        self.browser_url = _browser_url(browser_url) if browser_url else ""
        self.key_file = Path(key_file) if key_file else None
        self._client = client or httpx.Client(timeout=_TIMEOUT, verify=True, follow_redirects=False, trust_env=False)
        self._owns_client = client is None
        self._challenges: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _rpc(self, method: str, path: str, body: dict | None = None, *, png: bool = False) -> Any:
        if not self.browser_url or self.key_file is None:
            raise ProviderError("upstream_error", "尚未配置拼多多私网浏览器服务，请先完成部署。")
        try:
            key_bytes = self.key_file.read_bytes()
            if len(key_bytes) != 32:
                raise ValueError
            key = key_bytes.hex()
        except (OSError, UnicodeError, ValueError):
            raise ProviderError("upstream_error", "拼多多浏览器控制密钥不可用，请检查服务配置。") from None
        try:
            request = self._client.build_request(method, self.browser_url + path, json=body,
                                                 headers={"X-Parcel-Browser-Key": key, "Accept": "image/png" if png else "application/json"}, timeout=_TIMEOUT)
            for name in ("cookie", "authorization", "proxy-authorization"):
                request.headers.pop(name, None)
            response = self._client.send(request, stream=True, follow_redirects=False)
            try:
                if response.status_code == 429:
                    _fail("rate_limited")
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > _MAX_RESPONSE:
                        _fail()
                    chunks.append(chunk)
                content = b"".join(chunks)
                if png and response.status_code == 200:
                    if not response.headers.get("content-type", "").lower().startswith("image/png") or not content.startswith(b"\x89PNG\r\n\x1a\n"):
                        _fail()
                    return content
                try:
                    payload = json.loads(content)
                except (ValueError, UnicodeError):
                    _fail("upstream_error")
                if not isinstance(payload, dict):
                    _fail()
                if response.status_code != 200:
                    kind = payload.get("kind")
                    if path.endswith("/qr") and response.status_code == 409 and kind in ("incomplete", "verification_required", "qr_not_ready"):
                        _fail("qr_not_ready")
                    if kind == "expired" or response.status_code == 410:
                        _fail("expired" if path.startswith("/v1/auth/") else "auth_expired")
                    if kind == "unauthorized":
                        raise ProviderError("upstream_error", "拼多多浏览器控制授权失败，请检查私网服务密钥配置；无需重复手机验证。")
                    if kind == "stale_generation":
                        kind = "auth_expired"
                    _fail(kind if isinstance(kind, str) and kind in _KINDS else "upstream_error")
                return payload
            finally:
                response.close()
        except httpx.HTTPError:
            _fail("upstream_error")

    def sync(self, credentials: dict[str, Any]) -> SyncResult:
        account_id, generation = _binding(credentials)
        bundle = self._rpc("POST", f"/v1/accounts/{quote(account_id, safe='')}/sync", {"generation": generation})
        return parse_capture_bundle(bundle, credentials)

    def start_browser(self, account_id: str) -> dict:
        if not isinstance(account_id, str) or not _ID.fullmatch(account_id):
            _fail()
        result = self._rpc("POST", f"/v1/accounts/{quote(account_id, safe='')}/login", {})
        challenge = result.get("challenge_id")
        if not isinstance(challenge, str) or not re.fullmatch(r"[0-9a-f]{48}", challenge) or result.get("status") != "pending":
            _fail()
        with self._lock:
            self._challenges = {key: value for key, value in self._challenges.items() if value[1] > time.monotonic()}
            self._challenges[challenge] = (account_id, time.monotonic() + 900)
        mode = result.get("mode") if result.get("mode") in ("qr", "web") else "web"
        qr_status = result.get("qr_status") if result.get("qr_status") in ("ready", "loading", "failed", "unavailable") else "unavailable"
        # A QR image is only an offered login method, never authentication proof.
        if mode == "qr" and qr_status != "ready":
            mode = "web"
        return {"challenge_id": challenge, "status": "pending", "mode": mode, "qr_status": qr_status,
                "viewport": {"width": 390, "height": 844}, "expires_in": 900,
                "message": "请用原设备上已登录的拼多多 App 扫码；如需额外验证，可打开官方网页操作。" if mode == "qr" else "请在官方拼多多登录画面完成登录和必要验证。"}

    def _challenge(self, challenge: str) -> str:
        if not isinstance(challenge, str) or not re.fullmatch(r"[0-9a-f]{48}", challenge):
            _fail("expired")
        with self._lock:
            binding = self._challenges.get(challenge)
        if not binding or binding[1] <= time.monotonic():
            _fail("expired")
        return binding[0]

    def browser_frame(self, challenge_id: str) -> bytes:
        self._challenge(challenge_id)
        return self._rpc("GET", f"/v1/auth/{challenge_id}/frame", png=True)

    def browser_qr(self, challenge_id: str) -> bytes:
        self._challenge(challenge_id)
        return self._rpc("GET", f"/v1/auth/{challenge_id}/qr", png=True)

    def browser_input(self, challenge_id: str, body: dict) -> dict:
        self._challenge(challenge_id)
        if not isinstance(body, dict):
            _fail()
        kind = body.get("kind")
        def point(value):
            return isinstance(value, dict) and set(value) == {"x", "y"} and all(isinstance(value[n], (int, float)) and not isinstance(value[n], bool) and math.isfinite(value[n]) and 0 <= value[n] < limit for n, limit in (("x", 390), ("y", 844)))
        allowed = (
            kind == "click" and set(body) == {"kind", "x", "y"} and point({"x": body["x"], "y": body["y"]})
            or kind == "drag" and set(body) == {"kind", "from", "to"} and point(body["from"]) and point(body["to"])
            or kind == "type" and set(body) == {"kind", "text"} and isinstance(body["text"], str) and 1 <= len(body["text"]) <= 256
            or kind == "key" and set(body) == {"kind", "key"} and isinstance(body["key"], str) and body["key"] in {"Backspace", "Delete", "Tab", "Enter", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "Control+A", "Meta+A"}
        )
        if not allowed:
            _fail()
        result = self._rpc("POST", f"/v1/auth/{challenge_id}/input", body)
        if result.get("ok") is not True or result.get("status") != "pending":
            _fail()
        return {"ok": True, "status": "pending"}

    def poll_browser(self, challenge_id: str) -> dict:
        account_id = self._challenge(challenge_id)
        result = self._rpc("POST", f"/v1/auth/{challenge_id}/check", {"prepare": True})
        if result.get("authenticated") is True and result.get("status") == "identity_required":
            base = result.get("base_generation")
            if result.get("account_id") != account_id or type(base) is not int or not 0 <= base <= 9007199254740991:
                _fail()
            return {"status": "identity_required", "account_id": account_id, "base_generation": base,
                    "account_identity": _account_identity(result.get("account_identity"))}
        if result.get("authenticated") is False and result.get("status") in ("pending", "verification_required"):
            pending = {"status": result["status"], "message": "请在官方拼多多画面完成登录或安全验证。"}
            if result.get("qr_status") in ("ready", "loading", "failed", "unavailable"):
                pending["qr_status"] = result["qr_status"]
            return pending
        _fail()

    def confirm_browser(self, challenge_id: str, destination_account_id: str) -> dict:
        self._challenge(challenge_id)
        if not isinstance(destination_account_id, str) or not _ID.fullmatch(destination_account_id):
            _fail()
        result = self._rpc("POST", f"/v1/auth/{challenge_id}/commit", {"destination_account_id": destination_account_id})
        if (result.get("authenticated") is not True or result.get("status") != "confirmed"
                or result.get("account_id") != destination_account_id):
            _fail()
        _, version = _binding({"account_id": destination_account_id, "generation": result.get("generation")})
        return {"status": "confirmed", "account_id": destination_account_id,
                "credentials": {"account_id": destination_account_id, "generation": version},
                "account_identity": _account_identity(result.get("account_identity"))}

    def finish_browser(self, challenge_id: str) -> None:
        self._challenge(challenge_id)
        result = self._rpc("POST", f"/v1/auth/{challenge_id}/finish", {})
        if result.get("ok") is not True:
            _fail("upstream_error")
        with self._lock:
            self._challenges.pop(challenge_id, None)
