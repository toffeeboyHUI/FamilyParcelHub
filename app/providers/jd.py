"""Read-only JD *buyer order* adapter, independent of consignee phone lookup.

Reads the current PC buyer-list and detail JSON APIs with the account's own
official web session; legacy WQ/HTML routes remain explicit options. HTTP
challenges are errors, never empty successes. No h5st generation, order
mutation, or cabinet operations.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx

from .base import Parcel, ProviderError, SyncResult, keep_web_cookie_scope, load_web_cookies, snapshot_web_cookies
from .pinduoduo import transport_event_status, transport_stage

ORDER_URL = "https://wq.jd.com/bases/orderlist/list"
TRACE_URL = "https://wq.jd.com/bases/wuliudetail/dealloglist"
LOGIN_URL = (
    "https://plogin.m.jd.com/login/login?appid=300&returnurl="
    "https%3A%2F%2Ftrade.m.jd.com%2Forder%2Forderlist_jdm.shtml"
)
ORDER_CENTER = "https://wqs.jd.com/order/orderlist_merge.shtml?sceneval=2&orderType=all"
QR_LOGIN_URL = "https://passport.jd.com/new/login.aspx"
QR_SHOW_URL = "https://qr.m.jd.com/show"
QR_CHECK_URL = "https://qr.m.jd.com/check"
QR_TICKET_URL = "https://passport.jd.com/uc/qrCodeTicketValidation"
PC_ORDER_URL = "https://order.jd.com/center/list.action"
SESSION_URL = "https://passport.jd.com/loginservice.aspx"
PC_API_URL = "https://api.m.jd.com/api"
PC_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)
_CODE_KEYS = ("errcode", "retcode", "errorCode", "code", "ret", "errno")
_QUERY_DIAGNOSTIC: ContextVar[dict[str, Any] | None] = ContextVar("jd_query_diagnostic", default=None)
_QUERY_RENEWAL: ContextVar[dict[str, Any] | None] = ContextVar("jd_query_renewal", default=None)
_QUERY_EXISTING_RECORDS: ContextVar[bool] = ContextVar("jd_query_existing_records", default=True)
_QUERY_STAGES = frozenset(("session_fields", "pc_order_list", "pc_order_trace", "pc_detail_trace",
                           "pc_order_html", "pc_detail_html", "wq_order_list", "wq_trace", "official_session", "read_request"))
_ORDER_SHAPE_CONTEXTS = ("root", "body", "data", "result")
_ORDER_SHAPE_TYPES = frozenset(("missing", "null", "object", "array", "string", "number", "boolean", "other"))
_ORDER_LIST_TYPES = frozenset(("missing", "null", "empty_array", "array", "invalid_rows", "invalid"))
_TOTAL_KINDS = frozenset(("missing", "zero", "positive", "invalid"))
_SUCCESS_KINDS = frozenset(("missing", "true", "false", "other"))


def _order_list_shape(raw: Any) -> dict[str, dict[str, str]]:
    """Fixed schema paths/types only; never enumerate arbitrary response keys."""
    shape = {}
    for name in _ORDER_SHAPE_CONTEXTS:
        present = name == "root" or isinstance(raw, dict) and name in raw
        value = raw if name == "root" else raw.get(name) if isinstance(raw, dict) else None
        kind = ("missing" if not present else "null" if value is None else "boolean" if type(value) is bool
                else "object" if isinstance(value, dict) else "array" if isinstance(value, list)
                else "string" if isinstance(value, str) else "number" if type(value) in (int, float) else "other")
        info = {"container": kind}
        if isinstance(value, dict):
            orders = value.get("orderList")
            info["order_list"] = ("missing" if "orderList" not in value else "null" if orders is None
                                  else "invalid" if not isinstance(orders, list)
                                  else "empty_array" if not orders else "array" if all(isinstance(row, dict) for row in orders) else "invalid_rows")
            info["total"] = "missing"
            for key in ("totalNum", "totalCount", "total"):
                if key in value:
                    total = value[key]
                    try:
                        number = int(total)
                        valid = type(total) is not bool and number >= 0 and str(number) == str(total).strip()
                        info["total"] = "zero" if valid and number == 0 else "positive" if valid else "invalid"
                    except (ValueError, TypeError, OverflowError):
                        info["total"] = "invalid"
                    break
            flag = value.get("success")
            info["success"] = "missing" if "success" not in value else "true" if flag is True else "false" if flag is False else "other"
        shape[name] = info
    return shape


def _invalid_order_list(raw: Any) -> ProviderError:
    error = ProviderError("schema", "京东订单响应缺少有效 orderList，不能确认本次同步完整。")
    error.jd_order_shape = _order_list_shape(raw)
    return error
_LINK_SHAPES = {
    "link_scheme": frozenset(("https", "http", "other", "invalid")),
    "link_host": frozenset(("known_detail", "known_medical_detail", "order_center", "known_virtual", "other_jd", "other_medical", "foreign", "invalid")),
    "link_path": frozenset(("normal_item", "normal_action_other", "center_list", "login_or_auth", "mutation_path", "other", "invalid")),
    "link_port": frozenset(("default", "other", "invalid")),
}
_STATIC_DETAIL_SEGMENTS = frozenset(("normal", "item.action", "order", "orders", "user", "center", "list.action",
    "detail", "details", "orderdetail", "order_detail", "order-detail", "detail.action", "item", "view", "service",
    "orderdetail.action", "orderdetail.html", "detail.html", "orderinfo", "orderinfo.action", "orderinfo.html",
    "index.html", "index.action", "order.html", "show", "show.action", "show.html"))


def _canonical_jd_business_link(url: str) -> bool:
    """Eligibility for *skipping* an unsupported URL, never permission to GET."""
    if not isinstance(url, str) or "\\" in url or any(ord(char) < 32 or ord(char) == 127 for char in url):
        return False
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        return (parsed.scheme == "https" and not parsed.username and not parsed.password and parsed.port in (None, 443)
                and len(host) <= 253 and bool(re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+jd\.com", host)))
    except (ValueError, TypeError):
        return False


def _detail_path_template(path: str) -> str:
    # Only fixed static spellings survive. Unknown names, encoded segments,
    # order IDs and opaque strings have the same literal placeholder.
    parts = []
    for segment in path.split("/")[:12]:
        if not segment:
            continue
        safe = segment.lower() if segment.lower() in _STATIC_DETAIL_SEGMENTS else ":segment"
        if safe != ":segment" or not parts or parts[-1] != safe:
            parts.append(safe)
    return "/" + "/".join(parts)


def _read_link_shape(url: str) -> dict[str, Any]:
    """Fixed structural buckets only. Never retain a URL, hostname or path."""
    result: dict[str, Any] = {"link_scheme": "invalid", "link_host": "invalid", "link_path": "invalid", "link_port": "invalid", "link_userinfo": False}
    try:
        parsed = urlparse(url)
        result["link_scheme"] = parsed.scheme if parsed.scheme in ("http", "https") else "other"
        host = (parsed.hostname or "").lower()
        result["link_host"] = {
            "details.jd.com": "known_detail", "details.yiyaojd.com": "known_medical_detail",
            "order.jd.com": "order_center", "m-xnzy.jd.com": "known_virtual",
        }.get(host, "other_jd" if host.endswith(".jd.com") else "other_medical" if host.endswith(".yiyaojd.com") else "foreign")
        result["link_userinfo"] = bool(parsed.username or parsed.password)
        try:
            result["link_port"] = "default" if parsed.port in (None, 443) else "other"
        except ValueError:
            result["link_port"] = "invalid"
        path = parsed.path
        if path == "/normal/item.action":
            result["link_path"] = "normal_item"
        elif re.search(r"(?:^|/)(?:pay|payment|confirm|cancel|logout|signout|settle|buy|receive|receipt)(?:[/.]|$)", path, re.I):
            result["link_path"] = "mutation_path"
        elif re.search(r"(?:^|/)(?:login|passport|auth|certified)(?:[/.]|$)", path, re.I):
            result["link_path"] = "login_or_auth"
        elif path.startswith("/normal/") and path.endswith(".action"):
            result["link_path"] = "normal_action_other"
        elif path == "/center/list.action":
            result["link_path"] = "center_list"
        else:
            result["link_path"] = "other"
        if _canonical_jd_business_link(url):
            result["official_host"] = host
            result["official_path_template"] = _detail_path_template(parsed.path)
    except (ValueError, TypeError, AttributeError):
        pass
    return result


def _rejected_read_link(url: str) -> ProviderError:
    error = ProviderError("schema", "京东订单详情链接不在只读允许范围，已停止查询。")
    error.jd_rejected_read_link = True
    error.jd_link_shape = _read_link_shape(url)
    return error


def _skippable_business_detail(url: str) -> bool:
    # Skip eligibility is not permission to GET. _html still rejects HTTP
    # and every unsupported host/path before any network request occurs.
    if not isinstance(url, str) or "\\" in url or any(ord(char) < 32 or ord(char) == 127 for char in url):
        return False
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if not _canonical_jd_business_link(url):
            if not (parsed.scheme == "http" and not parsed.username and not parsed.password
                    and parsed.port in (None, 80) and len(host) <= 253
                    and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+jd\.com", host)):
                return False
        # Encoded authentication/mutation paths and encoded control characters
        # cannot become soft failures either. Decode only for classification;
        # the decoded link is never requested, stored, or returned.
        path = parsed.path
        for _ in range(3):
            decoded = unquote(path)
            if decoded == path:
                break
            path = decoded
        if "%" in path or "\\" in path or any(ord(char) < 32 or ord(char) == 127 for char in path):
            return False
        if (host.split(".")[0] in {"passport", "plogin", "login", "auth", "sso", "oauth"}
                or re.search(r"(?:^|/)(?:login|passport|auth|certified|sso|oauth|pay|payment|confirm|cancel|logout|signout|settle|buy|receive|receipt|delete|update|submit|refund)(?:[/.]|$)", path, re.I)):
            return False
        shape = _read_link_shape(parsed._replace(path=path).geturl())
        return shape["link_path"] not in ("login_or_auth", "mutation_path", "invalid")
    except (ValueError, TypeError):
        return False


def _skippable_external_detail(url: str) -> bool:
    """Retain an unsupported external order without requesting that URL."""
    if not isinstance(url, str) or "\\" in url or any(ord(c) < 33 or ord(c) > 126 for c in url):
        return False
    try:
        p = urlparse(url)
        host = p.hostname or ""
        if (p.scheme != "https" or p.username or p.password or p.port not in (None, 443)
                or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
                or host.endswith((".jd.com", ".yiyaojd.com")) or ".jd.com." in host or ".yiyaojd.com." in host):
            return False
        path = p.path
        for _ in range(3):
            path = unquote(path)
        if "%" in path or "\\" in path or any(ord(c)<32 for c in path):
            return False
        return not re.search(r"(?:^|/)(?:login|passport|auth|sso|oauth|pay|payment|confirm|cancel|logout|signout|settle|buy|receive|receipt|delete|update|submit|refund)(?:[/.]|$)", path, re.I)
    except (ValueError, TypeError):
        return False


def _business_error(kind: str, message: str, code: Any) -> ProviderError:
    error = ProviderError(kind, message)
    # Never echo arbitrary messages, identifiers or malformed/long return values.
    if type(code) in (str, int) and re.fullmatch(r"-?[0-9]{1,8}", str(code)):
        error.jd_business_code = str(code)
    return error


def _query_stage(url: str, params: dict[str, Any] | None, http_status: int | None = None) -> None:
    context = _QUERY_DIAGNOSTIC.get()
    if context is None:
        return
    if url == PC_API_URL:
        stage = {"pcorder_center_list": "pc_order_list", "pcorder_center_traceMultiPackage": "pc_order_trace",
                 "pcdetail_traceMultiPackage": "pc_detail_trace"}.get((params or {}).get("functionId"), "read_request")
    elif url == ORDER_URL:
        stage = "wq_order_list"
    elif url == TRACE_URL:
        stage = "wq_trace"
    elif url == SESSION_URL:
        stage = "official_session"
    elif url == PC_ORDER_URL:
        stage = "pc_order_html"
    else:
        try:
            host = urlparse(url).hostname
        except (ValueError, TypeError):
            host = None
        stage = "pc_detail_html" if host in ("details.jd.com", "details.yiyaojd.com") else "read_request"
    context.clear()
    context["stage"] = stage
    if type(http_status) is int and 100 <= http_status <= 599:
        context["http_status"] = http_status


def _diagnosed_error(error: ProviderError, context: dict[str, Any]) -> ProviderError:
    stage = context.get("stage")
    safe = {"stage": stage} if stage in _QUERY_STAGES else {}
    status = context.get("http_status")
    if type(status) is int and 100 <= status <= 599:
        safe["http_status"] = status
    code = getattr(error, "jd_business_code", "")
    if isinstance(code, str) and re.fullmatch(r"-?[0-9]{1,8}", code):
        safe["business_code"] = code
    raw_order_shape = getattr(error, "jd_order_shape", None)
    if isinstance(raw_order_shape, dict):
        order_shape = {}
        fields = {"container": _ORDER_SHAPE_TYPES, "order_list": _ORDER_LIST_TYPES, "total": _TOTAL_KINDS, "success": _SUCCESS_KINDS}
        for name in _ORDER_SHAPE_CONTEXTS:
            row = raw_order_shape.get(name)
            if isinstance(row, dict):
                order_shape[name] = {key: row[key] for key, allowed in fields.items()
                                     if isinstance(row.get(key), str) and row[key] in allowed}
        if order_shape:
            safe["order_shape"] = order_shape
    shape = getattr(error, "jd_link_shape", None)
    if isinstance(shape, dict):
        for key, values in _LINK_SHAPES.items():
            if isinstance(shape.get(key), str) and shape[key] in values:
                safe[key] = shape[key]
        if type(shape.get("link_userinfo")) is bool:
            safe["link_userinfo"] = shape["link_userinfo"]
        host, template = shape.get("official_host"), shape.get("official_path_template")
        if (isinstance(host, str) and _canonical_jd_business_link("https://" + host + "/")
                and isinstance(template, str) and len(template) <= 200 and template.startswith("/")
                and all(part in _STATIC_DETAIL_SEGMENTS or part == ":segment" for part in template.split("/") if part)):
            safe["official_host"], safe["official_path_template"] = host, template
    labels = (["阶段 " + safe["stage"]] if "stage" in safe else [])
    if "http_status" in safe:
        labels.append("HTTP " + str(safe["http_status"]))
    if "business_code" in safe:
        labels.append("业务码 " + safe["business_code"])
    if "order_shape" in safe:
        labels.append("列表结构 " + ",".join(name + "=" + "/".join(row.get(key, "-") for key in ("container", "order_list", "total", "success"))
                                               for name, row in safe["order_shape"].items()))
    if all(key in safe for key in ("link_scheme", "link_host", "link_path")):
        labels.append("链接类型 " + "/".join(safe[key] for key in ("link_scheme", "link_host", "link_path")))
    if "link_port" in safe:
        labels.append("端口 " + safe["link_port"])
    if safe.get("link_userinfo"):
        labels.append("链接含用户信息")
    if "official_host" in safe:
        labels.append("官方业务入口 " + safe["official_host"] + safe["official_path_template"])
    error.jd_diagnostic = safe
    if labels:
        error.message += "（" + "；".join(labels) + "）"
        error.args = (error.message,)
    return error


class _HtmlNode:
    def __init__(self, tag: str = "", attrs: dict[str, str] | None = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_HtmlNode | str] = []

    def nodes(self) -> list[_HtmlNode]:
        out = []
        for child in self.children:
            if isinstance(child, _HtmlNode):
                out.append(child)
                out.extend(child.nodes())
        return out

    def has_class(self, name: str) -> bool:
        return name in self.attrs.get("class", "").split()

    def text(self) -> str:
        if self.tag in ("script", "style", "noscript"):
            return ""
        return " ".join(" ".join(c.text() if isinstance(c, _HtmlNode) else c for c in self.children).split())

    def first_class_text(self, name: str) -> str:
        return next((n.text() for n in self.nodes() if n.has_class(name)), "")


class _HtmlTree(HTMLParser):
    """Small non-executing HTML tree; no browser or external parser needed."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.root = _HtmlNode()
        self.stack = [self.root]
        try:
            self.feed(text)
            self.close()
        except (RecursionError, ValueError):
            raise ProviderError("schema", "京东网页结构无法解析，本次保留旧数据。") from None

    def handle_starttag(self, tag, attrs):
        if len(self.stack) > 100:
            raise ValueError("HTML nesting limit")
        node = _HtmlNode(tag, {k: v or "" for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _pc_page(text: str) -> tuple[list[dict[str, Any]], bool]:
    root = _HtmlTree(text).root
    nodes = root.nodes()
    rows = [n for n in nodes if n.tag == "tbody" and n.attrs.get("id", "").startswith("tb-")]
    empty = any(n.has_class("empty-box") for n in nodes)
    if not rows:
        if empty:
            return [], True
        raise ProviderError("schema", "京东电脑订单页没有可识别订单或明确空状态，不能据此清空包裹。")
    orders = []
    for row in rows:
        links = [n for n in row.nodes() if n.tag == "a" and n.attrs.get("name") == "orderIdLinks"]
        if not links or not links[0].text():
            raise ProviderError("schema", "京东电脑订单页缺少订单链接，无法校验完整性。")
        order_id = links[0].text().strip()
        row_id = row.attrs["id"][3:]
        if order_id != row_id:
            raise ProviderError("schema", "京东订单编号与网页行标识不一致。")
        state = row.first_class_text("order-status")
        if not state:
            status = next((n for n in row.nodes() if n.has_class("status")), None)
            state = next((n.text() for n in status.nodes() if n.tag == "span"), "") if status else ""
        titles = [n.text() for n in row.nodes() if n.has_class("p-name") and n.text()]
        orders.append({
            "orderId": order_id, "stateInfo": {"stateName": state},
            "productList": [{"title": title} for title in titles],
            "progressInfo": {"content": state, "tip": ""},
            "_pc_detail_url": urljoin(PC_ORDER_URL, links[0].attrs.get("href", "")),
        })
    # Absence of a next link alone does not prove completeness on a changed
    # page. Continue to an explicit empty page when no end marker is present.
    last = any(n.has_class("next-disabled") for n in nodes)
    if empty:
        raise ProviderError("schema", "京东网页同时包含订单和空列表标记，无法确认完整性。")
    return orders, last


def _pc_detail(text: str) -> tuple[dict[str, Any], list[str]]:
    root = _HtmlTree(text).root
    nodes = root.nodes()
    plain = root.text()
    tracking = list(dict.fromkeys(re.findall(r"(?:货运单号|快递单号|运单号)\s*[：:]?\s*(?:为\s*)?([A-Za-z0-9][A-Za-z0-9_-]{3,})(?!\w)", plain)))
    if len(tracking) > 1:
        raise ProviderError("incomplete", "京东详情出现多个运单，当前网页拆包结构尚未验收，本次保留旧数据。")
    carrier_match = re.search(r"(?:国内物流承运方|承运人|物流公司|快递公司)\s*[：:]\s*([^\s：:]{2,40})", plain)
    state = next((n.text() for n in nodes if n.has_class("order-state")), "")
    if not tracking and not state and not any(n.has_class("track-list") or n.attrs.get("id") == "track-table" for n in nodes):
        raise ProviderError("schema", "京东电脑详情页缺少可识别物流结构，本次保留旧数据。")
    events = []
    for block in nodes:
        if not (block.has_class("track-list") or block.attrs.get("id") == "track-table"):
            continue
        candidates = [n for n in block.nodes() if n.tag in ("li", "tr")]
        if not candidates:
            candidates = [n for n in block.nodes() if n.has_class("track-item")]
        for node in candidates:
            content = node.text()
            when = re.search(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?", content)
            if not when:
                continue
            description = (content[:when.start()] + " " + content[when.end():]).strip()
            if description:
                events.append({"wlStateDesc": description, "createTime": when.group(0)})
    unique = {(e["createTime"], e["wlStateDesc"]): e for e in events}
    notes = []
    if not events:
        notes.append("部分京东电脑详情页未返回可解析的物流时间轴，仅保留官方订单状态与实际运单信息，待进一步核对。")
    return {
        "carriageId": tracking[0] if tracking else "",
        "carrier": carrier_match.group(1) if carrier_match else "",
        "dealLogList": list(unique.values()), "_pc_state": state,
    }, notes


def _modern_order(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize the official pc_orderList 0.0.40 response, without guessing IDs."""
    state = raw.get("statusInfo")
    wares = raw.get("wareList")
    if not isinstance(state, dict) or not isinstance(wares, list):
        raise ProviderError("schema", "京东新订单列表字段改变，无法确认商品与状态。")
    label = _first(state, "orderStateName")
    missing_label = "orderStateName" not in state
    if not label:
        # A verified pc_orderList row has a native numeric state and valid
        # goods but omits its human-readable label. Keep the code opaque:
        # only the subsequent real carrier timeline can establish delivery.
        # Null/blank labels and other malformed shapes remain failures.
        valid_missing_label = (
            missing_label
            and isinstance(raw.get("orderId"), str) and bool(raw["orderId"].strip())
            and type(state.get("orderState")) is int
            and bool(wares)
            and all(isinstance(ware, dict) and isinstance(ware.get("name"), str)
                    and bool(ware["name"].strip()) for ware in wares)
        )
        if not valid_missing_label:
            raise ProviderError("schema", "京东新订单列表字段改变，无法确认商品与状态。")
    normalized = {
        **raw,
        "stateInfo": {"stateName": label, "stateCode": state.get("orderState", "")},
        "productList": [{"title": _first(w, "name")} for w in wares if isinstance(w, dict)],
        "progressInfo": {"content": label, "tip": ""},
    }
    if missing_label:
        normalized["_state_label_missing"] = True
    return normalized


def _active_orders_first(orders: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Stable read priority, not a filter or evidence of physical collection."""
    active = {"待收货", "等待收货", "已发货", "配送中", "正在配送", "派送中", "待配送", "等待配送",
              "待取件", "等待取件", "待自提", "等待自提", "待提货", "待领取", "出库中", "等待出库"}
    def priority(order):
        text = _first(_obj(order.get("progressInfo")), "content") or _first(_obj(order.get("stateInfo")), "stateName")
        return 0 if order.get("_state_label_missing") is True or text.strip() in active else 1
    return sorted(orders.values(), key=priority)


def _modern_transport_event(event: dict[str, Any], content: str, *, physical_track: bool = False) -> bool:
    """Split JD's mixed order/transport timeline using verified node states.

    The official detail endpoint includes both streams. The authorized
    physical-order response confirms 0001=placed, 0002=warehouse processing,
    and 0004/0005/0006=collected by carrier/in transit/out for delivery.
    Unknown states need a physical transport description rather than a guess.
    """
    code = _first(event, "Status", "status")
    if code in ("0001", "0002"):
        return False
    if code in ("0004", "0005", "0006"):
        return True
    label = _first(event, "StatusName", "statusName")
    if re.search(
        r"提交.{0,8}订单|订单.{0,8}提交|订单.{0,6}完成|交易完成|"
        r"支付成功|付款成功|已支付|已付款|优惠券|等待系统确认|"
        r"等待.{0,6}发货|等待.{0,6}出库|备货|配货|仓库处理|订单打印",
        content + " " + label,
    ):
        return False
    # Literal delivery labels belong to a bound carrier track, never an
    # order's business summary. Numeric status meanings remain unguessed.
    if physical_track and (code == "DELIVERED" or label == "DELIVERED"):
        return True
    return bool(re.search(
        r"揽收|揽件|运输|转运|派送|配送|发出|发货|到达|出库|分拣|"
        r"签收|送达|投递|妥投|待取|取件码|取货码|提货码|快递柜|驿站|"
        r"代收点|自提点|已取走|已领取|收件人.{0,6}取件",
        content + " " + label,
    ))


def _modern_detail(order: dict[str, Any], raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    _check_errors(raw)
    items = raw.get("multiPackageTrackInfoList")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ProviderError("schema", "京东新物流详情缺少有效包裹数组，已保留旧数据。")
    phone = _first(_obj(order.get("consigneeInfo")), "mobile")
    warnings = []
    packages = []
    for item in items:
        group = _obj(item.get("trackGroupInfo"))
        carriage = _obj(item.get("carriageInfo"))
        if not group and not carriage:
            raise ProviderError("schema", "京东物流包裹缺少轨迹与承运信息，无法确认完整性。")
        traces = group.get("orderTrackShowList", [])
        if not isinstance(traces, list) or not all(isinstance(event, dict) for event in traces):
            raise ProviderError("schema", "京东新物流轨迹数组格式改变。")
        events = []
        order_events = []
        tracking = _first(carriage, "carriageId") or _first(group, "shipId")
        physical_track = bool(tracking != _text(order.get("orderId"))
                              and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{4,79}", tracking))
        for event in traces:
            content = _first(event, "Content", "content")
            if not content:
                raise ProviderError("schema", "京东新物流轨迹缺少事件文案。")
            source_label = _first(event, "StatusName", "statusName")
            if not source_label and physical_track and _first(event, "Status", "status") == "DELIVERED":
                source_label = "DELIVERED"
            normalized = {"wlStateDesc": content, "createTime": _first(event, "CreationTime", "creationTime"),
                          **transport_stage({"text": content, "status_name": source_label})}
            (events if _modern_transport_event(event, content, physical_track=physical_track) else order_events).append(normalized)
        packages.append({
            "carriageId": _first(carriage, "carriageId") or _first(group, "shipId"),
            "carrier": _first(carriage, "carrier") or _first(group, "thirdName"),
            "recvMobile": phone,
            # JD combines order actions and real transport nodes in this list.
            # A later order completion must not replace the last carrier event.
            "orderLogList": order_events,
            "dealLogList": events,
            "_order_only": True,
        })
    if not packages:
        packages = [{"recvMobile": phone, "dealLogList": [], "_order_only": True}]
        warnings.append("部分京东订单当前未返回物流包裹，已保留订单状态，未推测真实运单。")
    return {"packageList": packages}, warnings


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _first(data: dict[str, Any], *names: str) -> str:
    return next((_text(data[k]) for k in names if _text(data.get(k))), "")


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _flag(value: Any) -> bool | None:
    if value in (True, 1, "1", "true", "True"):
        return True
    if value in (False, 0, "0", "false", "False"):
        return False
    return None


def _jd_cookie_host(host: str) -> bool:
    return host == "jd.com" or host.endswith(".jd.com")


def _restore_web_session(client, credentials, legacy):
    raw_jar = credentials.get("cookie_jar")
    if isinstance(raw_jar, list):
        client.cookies.update(load_web_cookies(raw_jar, _jd_cookie_host))
    else:
        for name, value in legacy.items():
            client.cookies.set(name, value, domain=".jd.com", path="/")
    keep_web_cookie_scope(client)


def _renewed_credentials(credentials: dict[str, Any], cookies: httpx.Cookies) -> dict[str, Any]:
    """Persist the final live jar, never reintroducing server-deleted cookies."""
    jar = snapshot_web_cookies(cookies, _jd_cookie_host)
    renewed = {item["name"]: item["value"] for item in jar
               if item["domain"].lstrip(".") == "jd.com" and item["domain_specified"] and item["path"] == "/"}
    updated = dict(credentials)
    updated.pop("cookies", None)
    updated["cookie_jar"] = jar
    updated["cookie"] = "; ".join(f"{name}={value}" for name, value in renewed.items())
    return updated


def _pc_empty_candidate(raw: Any) -> bool:
    """Narrow observed envelope, not by itself evidence of an empty list."""
    return (isinstance(raw, dict)
            and set(raw) == {"revision", "success", "traceId", "requestId", "recycleType"}
            and type(raw["revision"]) is int and raw["revision"] == 2
            and raw["success"] is True
            and type(raw["recycleType"]) is int and raw["recycleType"] == 0
            and all(isinstance(raw[key], str) and 1 <= len(raw[key]) <= 128
                    and not re.search(r"[\x00-\x20\x7f]", raw[key]) for key in ("traceId", "requestId")))


def _remember_trusted_renewal(client: httpx.Client) -> None:
    """Snapshot only after an accepted first-party HTTP 200, never on failure.

    The later error path uses this snapshot, not the possibly altered jar from
    a failed response. A deleted/empty desktop ticket cannot replace a session.
    """
    state = _QUERY_RENEWAL.get()
    if state is None or not state.get("enabled"):
        return
    values = {item.name: item.value for item in client.cookies.jar
              if item.domain.lstrip(".") == "jd.com" and item.domain_specified and item.path == "/" and not item.is_expired()
              and isinstance(item.value, str) and item.value
              and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", item.name)
              and len(item.value) <= 16384 and not re.search(r"[\x00-\x20\x7f;]", item.value)}
    if not values.get("thor"):
        return
    saved = state["credentials"]
    updated = _renewed_credentials(saved, client.cookies)
    if values != state["initial"] or (isinstance(saved.get("cookie_jar"), list) and
                                     updated["cookie_jar"] != saved["cookie_jar"]):
        state["candidate"] = updated



def _authenticated_cookie_identity(cookies: dict[str, str]) -> dict[str, str]:
    """Call only after official authentication; a pin is never a phone claim."""
    def decoded(value, limit):
        if not isinstance(value, str) or len(value) > 16384 or re.search(r"%(?![0-9a-fA-F]{2})", value):
            return ""
        try:
            value = unquote(value, errors="strict").strip()
        except (UnicodeError, ValueError):
            return ""
        return value if len(value) <= limit and not any(ord(c) < 32 or ord(c) == 127 for c in value) else ""
    principal = decoded(cookies.get("pin"), 160) or decoded(cookies.get("pt_pin"), 160)
    return {"provider_account_id": principal, "alias": decoded(cookies.get("unick"), 100),
            "phone_verified_full": "", "phone_masked": "",
            "evidence": "account_cookie" if principal else "authenticated_session"}


def _authenticated_jar_identity(jar: httpx.Cookies) -> dict[str, str]:
    cookies = {item.name: item.value for item in jar.jar
               if item.domain.lstrip(".") == "jd.com" and item.path == "/" and not item.is_expired()}
    return _authenticated_cookie_identity(cookies)


def _qr_redirect(url: str, base: str = QR_TICKET_URL) -> str:
    """Validate the JD destination first; never make a plaintext SSO request.

    JD's successful legacy ticket exchange can return http://www.jd.com/.
    Treat that as an HTTPS destination, not as an auth failure. Other hosts,
    userinfo, unusual ports and non-web schemes remain rejected.
    """
    absolute = urljoin(base, url)
    try:
        parsed = urlparse(absolute)
        host, port = parsed.hostname or "", parsed.port
    except ValueError:
        raise ProviderError("verification", "京东登录跳转地址未通过校验，未保存登录态。") from None
    if parsed.username or parsed.password or not (host == "jd.com" or host.endswith(".jd.com")):
        raise ProviderError("verification", "京东登录跳转地址未通过校验，未保存登录态。")
    if parsed.scheme == "http" and port in (None, 80):
        return parsed._replace(scheme="https", netloc=host, fragment="").geturl()
    if parsed.scheme != "https" or port not in (None, 443):
        raise ProviderError("verification", "京东登录跳转地址未通过校验，未保存登录态。")
    return parsed._replace(fragment="").geturl()


def _cookies(credentials: dict[str, Any]) -> dict[str, str]:
    value = credentials.get("cookie") or credentials.get("cookies")
    raw_jar = credentials.get("cookie_jar")
    if isinstance(raw_jar, list):
        parsed = {cookie.name: cookie.value for cookie in load_web_cookies(raw_jar, _jd_cookie_host).jar}
    elif isinstance(value, str):
        if "\r" in value or "\n" in value:
            raise ProviderError("auth", "京东 Cookie 格式无效，请重新导入官方网页登录态。")
        parsed = {}
        for part in value.split(";"):
            key, sep, content = part.strip().partition("=")
            if sep and key:
                parsed[key] = content
    elif isinstance(value, dict):
        parsed = {str(k): str(v) for k, v in value.items() if v is not None}
    else:
        parsed = {}
    mobile = parsed.get("pt_key") and parsed.get("pt_pin")
    # thor is the PC session ticket. pin/pinId are account identifiers, not
    # required proof of login; a fresh QR exchange is checked with passport's
    # IsAuthenticated response before it is accepted.
    desktop = parsed.get("thor")
    if not mobile and not desktop:
        raise ProviderError("auth", "请先完成京东官方登录，或导入有效网页 Cookie（移动 pt_key/pt_pin 或电脑 thor）。")
    if any("\r" in k + v or "\n" in k + v for k, v in parsed.items()):
        raise ProviderError("auth", "京东 Cookie 格式无效，请重新导入。")
    return parsed


def _check_errors(data: dict[str, Any]) -> bool:
    """Return whether the response contains an explicit success indicator."""
    message = " ".join(_text(data.get(k)) for k in ("errMsg", "errmsg", "message", "msg", "errorMessage"))
    if re.search(r"未登[录入]|登录失效|登录过期|请.*登录|not.?login|login.?required", message, re.I):
        raise ProviderError("auth", "京东登录态已失效，请在官方网页重新登录并更新 Cookie。")
    if re.search(r"h5st|签名|安全验证|验证码|验证身份|风控|captcha|verify|risk", message, re.I):
        raise ProviderError("verification", "京东要求安全验证或页面签名，请在官方订单页完成验证；本次保留旧数据。")
    success = False
    for key in _CODE_KEYS:
        if key not in data or isinstance(data[key], (dict, list)):
            continue
        code = _text(data[key]).lower()
        if code in ("0", "200", "ok", "success"):
            success = True
            continue
        if code in ("13", "1001", "10001", "302", "401", "-100", "-1001"):
            raise _business_error("auth", "京东未接受当前登录态，请重新登录并更新 Cookie。", code)
        if code in ("403", "601", "-300", "-301", "-302"):
            raise _business_error("verification", "京东接口要求安全验证或已限制访问；本次保留旧数据。", code)
        if code in ("429", "-429"):
            raise _business_error("rate_limit", "京东请求过于频繁，请稍后重试。", code)
        raise _business_error("upstream", "京东返回业务错误，本次保留上次成功数据。", code)
    if data.get("success") is False:
        raise ProviderError("upstream", "京东未确认请求成功，本次保留旧数据。")
    return success or data.get("success") is True


@dataclass
class _Page:
    orders: list[dict[str, Any]]
    total: int | None
    more: bool | None
    success: bool


def _parse_page(raw: dict[str, Any]) -> _Page:
    success = _check_errors(raw)
    data = raw
    for key in ("body", "data"):
        if isinstance(raw.get(key), dict) and "orderList" in raw[key]:
            data = raw[key]
            success = _check_errors(data) or success
            break
    orders = data.get("orderList")
    if not isinstance(orders, list) or not all(isinstance(o, dict) for o in orders):
        raise _invalid_order_list(raw)
    if any(not _text(o.get("orderId")) for o in orders):
        raise ProviderError("schema", "京东订单响应缺少订单编号，本次保留旧数据。")
    total = None
    for key in ("totalNum", "totalCount", "total"):
        if key in data:
            try:
                total = int(data[key])
                if isinstance(data[key], bool) or total < 0 or str(total) != str(data[key]).strip():
                    raise ValueError
            except (ValueError, TypeError):
                raise ProviderError("schema", "京东订单总数格式改变，无法校验分页完整性。") from None
            break
    more = None
    for key in ("hasNext", "hasMore", "hasNextPage"):
        if key in data:
            more = _flag(data[key])
            if more is None:
                raise ProviderError("schema", "京东分页标记无法识别，本次保留旧数据。")
            break
    if "isLastPage" in data and more is None:
        last = _flag(data["isLastPage"])
        if last is None:
            raise ProviderError("schema", "京东末页标记无法识别。")
        more = not last
    # A bare [] often accompanies a login/challenge response; it is not proof
    # of an empty account. Even the final empty page needs an explicit success.
    if not orders and not success:
        raise ProviderError("schema", "京东返回空订单但未确认成功，不能据此清空已有包裹。")
    return _Page(orders, total, more, success)


def _status(text: str) -> str:
    return transport_event_status({"text": text})


def _event_timestamp(text: str) -> float | None:
    """Compare actual JD dates; never invent a date for 'today' or a blank."""
    try:
        if re.fullmatch(r"\d{10}|\d{13}", text):
            stamp = int(text) / (1000 if len(text) == 13 else 1)
            date = datetime.fromtimestamp(stamp, timezone.utc)
        elif re.match(r"^\d{4}[-/]\d\d[-/]\d\d[ T]\d\d:", text):
            date = datetime.fromisoformat(text.replace("/", "-").replace("Z", "+00:00"))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone(timedelta(hours=8)))
        else:
            return None
        return date.timestamp() if 2000 <= date.year <= 2100 else None
    except (ValueError, OverflowError, OSError):
        return None


def _ordered_events(events: list[dict[str, str]]) -> list[dict[str, str]]:
    stamped = [(_event_timestamp(event["time"]), index, event) for index, event in enumerate(events)]
    if not any(stamp is not None for stamp, _, _ in stamped):
        # Legacy WQ is chronological. With no comparable time, preserve the
        # platform's order rather than manufacturing dates from relative labels.
        return events
    # Keep undated notes, but they cannot overrule the latest dated transport
    # confirmation. This also handles newest-first modern lists with blank rows.
    stamped.sort(key=lambda item: (item[0] is not None, item[0] if item[0] is not None else 0, item[1]))
    return [event for _, _, event in stamped]


def _title(order: dict[str, Any], detail: dict[str, Any]) -> str:
    for items, names in (
        (detail.get("orderWareList"), ("itemName",)),
        (order.get("productList"), ("title", "wareName")),
        (order.get("wareInfoList"), ("wareName", "title")),
    ):
        if isinstance(items, list):
            titles = [_first(item, *names) for item in items if isinstance(item, dict)]
            titles = [name for name in titles if name]
            if titles:
                return " / ".join(titles[:3])
    return "京东订单"


def _unread_detail_order(order: dict[str, Any], owner: str) -> Parcel:
    """Independent real-order ledger; never a physical pickup instruction."""
    order_id = _text(order["orderId"])
    return Parcel(
        source_id=f"order:unread-detail:{order_id}", record_kind="order",
        order_id=order_id, status="unknown", owner=owner,
        phone=_first(_obj(order.get("consigneeInfo")), "mobile"),
        title=_title(order, {}),
        status_raw="京东订单已返回；此详情入口未请求，尚未取得可核对的真实物流。",
    )


def _skip_order(order: dict[str, Any]) -> bool:
    state = _obj(order.get("stateInfo")) or _obj(order.get("orderStatusInfo"))
    name = _first(state, "stateName", "orderStatusName")
    return any(s in name for s in ("已取消", "已关闭", "退款成功", "待付款", "未支付"))


def _needs_trace(order: dict[str, Any]) -> bool:
    state = _obj(order.get("stateInfo")) or _obj(order.get("orderStatusInfo"))
    name = _first(state, "stateName", "orderStatusName")
    return not any(s in name for s in ("待发货", "等待发货", "正在出库", "等待出库"))


def _parcels(order: dict[str, Any], raw: dict[str, Any], owner: str) -> tuple[list[Parcel], list[str]]:
    detail = raw
    _check_errors(raw)
    for key in ("body", "data"):
        if isinstance(raw.get(key), dict):
            detail = raw[key]
            _check_errors(detail)
            break
    packages = detail.get("packageList")
    if packages is not None:
        if not isinstance(packages, list) or not packages or not all(isinstance(p, dict) for p in packages):
            raise ProviderError("schema", "京东拆包列表无法识别，不能确认包裹完整性。")
    else:
        packages = [detail]
    order_id = _text(order["orderId"])
    progress = _obj(order.get("progressInfo"))
    state = _obj(order.get("stateInfo")) or _obj(order.get("orderStatusInfo"))
    summary = _first(progress, "content") or _first(state, "stateTip", "stateName", "orderStatusName")
    warnings: list[str] = []
    parcels: list[Parcel] = []
    for index, package in enumerate(packages):
        events_raw = package.get("dealLogList", [])
        if not isinstance(events_raw, list) or not all(isinstance(e, dict) for e in events_raw):
            raise ProviderError("schema", "京东物流轨迹结构改变，本次保留旧数据。")
        events = []
        for event in events_raw:
            text = _first(event, "wlStateDesc", "content", "description")
            when = _first(event, "createTime", "time")
            if not text:
                raise ProviderError("schema", "京东轨迹缺少状态文案，不能确认当前物流状态。")
            events.append({"time": when, "text": text, **transport_stage({**event, "text": text})})
        events = _ordered_events(events)
        order_events_raw = package.get("orderLogList", [])
        if not isinstance(order_events_raw, list) or not all(isinstance(e, dict) for e in order_events_raw):
            raise ProviderError("schema", "京东订单流程结构改变，本次保留旧数据。")
        order_events = []
        for event in order_events_raw:
            text = _first(event, "wlStateDesc", "content", "description")
            if not text:
                raise ProviderError("schema", "京东订单流程缺少事件文案。")
            order_events.append({"time": _first(event, "createTime", "time"), "text": text})
        order_events = _ordered_events(order_events)
        # An order progress tip may be an ETA or UI hint. Without an actual
        # transport node, it is not evidence of a logistics occurrence time.
        latest = events[-1] if events else {"text": summary, "time": ""}
        status = transport_event_status(latest) if events else "unknown"
        if package.get("_order_only") and not events:
            latest = {"text": f"京东订单状态：{summary}；尚未取得实际运输轨迹。", "time": ""}
            status = "unknown"
            warnings.append("部分京东包裹目前只有订单流程，尚未取得承运商运输轨迹；订单流程已单独保留。")
        tracking = _first(package, "carriageId", "trackingNumber", "waybillCode")
        carrier = _first(package, "carrier", "carrierName")
        if not tracking:
            warnings.append("部分京东订单尚未返回真实运单号，已保留订单记录；订单号不会冒充运单号。")
            if len(packages) > 1:
                warnings.append("部分京东拆包尚无稳定运单标识，当前来源区分依赖平台返回顺序，需要复核。")
        if status == "unknown" and events and re.search(r"签收|完成", latest["text"]):
            warnings.append("部分京东运输记录尚未提供明确状态，原有轨迹已保留。")
        code = re.search(r"(?:取件码|提货码|取货码)\s*[：:]?\s*([A-Za-z0-9]+(?:[-－][A-Za-z0-9]+){0,3})", latest["text"])
        parcels.append(Parcel(
            source_id=order_id if len(packages) == 1 else f"{order_id}:package:{tracking or index + 1}",
            record_kind="parcel" if tracking else "order",
            order_id=order_id,
            tracking_number=tracking,
            carrier=carrier,  # Never substitute JD Express for a third party.
            status=status,
            owner=owner,
            phone=_first(package, "recvMobile"),  # Preserve masked/virtual values.
            title=_title(order, package),
            pickup_code=code.group(1) if code and status != "collected" else "",
            updated_at=latest["time"],
            collected_at=latest["time"] if status == "collected" else "",
            status_raw=latest["text"],
            events=events,
            order_events=order_events,
        ))
    if len({parcel.source_id for parcel in parcels}) != len(parcels):
        raise ProviderError("incomplete", "京东拆包来源标识重复，可能覆盖包裹，本次保留旧数据。")
    return parcels, warnings


class JdProvider:
    login_url = LOGIN_URL

    def __init__(
        self, *, transport: httpx.BaseTransport | None = None,
        page_size: int = 10, max_pages: int = 100, request_interval: float = 1.1,
        enable_legacy_qr: bool = False,
        browser_url: str = "", browser_key_file: str = "",
    ) -> None:
        if not 1 <= page_size <= 50 or not 1 <= max_pages <= 1000:
            raise ValueError("Invalid pagination bounds")
        self.transport = transport
        self.page_size = page_size
        self.max_pages = max_pages
        self.request_interval = max(0.0, request_interval)
        self.enable_legacy_qr = enable_legacy_qr
        self._qr_sessions: dict[str, dict[str, Any]] = {}
        self._qr_lock = threading.RLock()
        self._browser_auth = None
        self._browser_config = (browser_url, browser_key_file)

    def _isolated_browser(self):
        with self._qr_lock:
            if self._browser_auth is None:
                if not self._browser_config[0]:
                    raise ProviderError("upstream_error", "京东独立登录服务尚未配置，请先完成后台部署；已有授权继续保留。")
                from .jd_browser import JdBrowserAuth
                self._browser_auth = JdBrowserAuth(browser_url=self._browser_config[0], key_file=self._browser_config[1], check_session=self._check_browser_session)
            return self._browser_auth

    def start_browser(self, account_id):
        return self._isolated_browser().start_browser(account_id)

    def browser_frame(self, challenge_id):
        return self._isolated_browser().browser_frame(challenge_id)

    def browser_qr(self, challenge_id):
        return self._isolated_browser().browser_qr(challenge_id)

    def browser_input(self, challenge_id, body):
        return self._isolated_browser().browser_input(challenge_id, body)

    def poll_browser(self, challenge_id):
        return self._isolated_browser().poll_browser(challenge_id)

    def finish_browser(self, challenge_id):
        return self._isolated_browser().finish_browser(challenge_id)

    def start_qr(self) -> dict[str, Any]:
        """Create an official JD QR, retaining its isolated session in memory."""
        if not self.enable_legacy_qr:
            raise ProviderError("unsupported", "京东当前需在官方登录页扫码并完成全部验证，再导入该会话；本站京东扫码已停用，避免授权收尾不完整。")
        with self._qr_lock:
            now = time.monotonic()
            for key, session in list(self._qr_sessions.items()):
                if now >= session["expires"]:
                    session["client"].close()
                    del self._qr_sessions[key]
            if len(self._qr_sessions) >= 32:
                raise ProviderError("rate_limit", "京东待扫码会话过多，请完成或等待已有二维码过期。")
            client = httpx.Client(
                transport=self.transport, timeout=httpx.Timeout(20.0, connect=10.0),
                verify=True, follow_redirects=False,
                headers={"User-Agent": PC_USER_AGENT, "Referer": QR_LOGIN_URL},
            )
            try:
                self._qr_request(client, QR_LOGIN_URL)
                response = self._qr_request(client, QR_SHOW_URL, {"appid": "133", "size": "200", "t": int(time.time() * 1000)})
                token = next((c.value for c in client.cookies.jar if c.name == "wlfstk_smdl"), "")
                if not token or not response.content.startswith(b"\x89PNG\r\n\x1a\n") or len(response.content) > 256_000:
                    raise ProviderError("schema", "京东没有返回有效登录二维码，请使用官方网页登录。")
                challenge_id = secrets.token_urlsafe(32)
                self._qr_sessions[challenge_id] = {
                    "client": client, "token": token, "expires": now + 180,
                    "last_poll": 0.0, "last_status": "pending",
                }
                return {
                    "challenge_id": challenge_id,
                    "qr_content": "data:image/png;base64," + base64.b64encode(response.content).decode("ascii"),
                    "status": "pending", "expires_in": 180,
                    "message": "请用京东 App 扫码，并在手机上确认登录。",
                }
            except Exception:
                client.close()
                raise

    def poll_qr(self, challenge_id: str) -> dict[str, Any]:
        with self._qr_lock:
            session = self._qr_sessions.get(challenge_id)
            if not session:
                return {"status": "expired", "message": "京东二维码已过期，请重新生成。"}
            now = time.monotonic()
            if now >= session["expires"]:
                self._drop_qr(challenge_id)
                return {"status": "expired", "message": "京东二维码已过期，请重新生成。"}
            if now - session["last_poll"] < 2:
                return {"status": session["last_status"], "message": "等待手机扫码确认。"}
            session["last_poll"] = now
            client = session["client"]
            if session.get("ticket_validated"):
                return self._finish_qr(challenge_id)
            response = self._qr_request(client, QR_CHECK_URL, {
                "appid": "133", "callback": "familyParcelQr", "token": session["token"],
                "isNewVersion": "1", "_format_": "json", "_": int(time.time() * 1000),
            })
            data = self._qr_json(response)
            code = _text(data.get("code"))
            if code in ("201", "202"):
                session["last_status"] = "pending" if code == "201" else "scanned"
                return {"status": session["last_status"], "message": "请用京东 App 扫码。" if code == "201" else "扫码成功，请在手机上确认登录。"}
            if code == "203":
                self._drop_qr(challenge_id)
                return {"status": "expired", "message": "京东二维码已失效，请重新生成。"}
            if code != "200" or not _text(data.get("ticket")):
                raise ProviderError("verification", "京东扫码需要进一步验证，请在官方登录页完成；未保存登录态。")
            validated = self._qr_json(self._qr_request(client, QR_TICKET_URL, {"t": _text(data["ticket"])}))
            if "returnCode" not in validated or _text(validated["returnCode"]) != "0":
                self._drop_qr(challenge_id)
                raise ProviderError("auth", "京东没有确认扫码登录成功，请重新扫码或完成官方安全验证。")
            session["ticket_validated"] = True
            session["finish_url"] = _text(validated.get("url"))
            session["ticket_return_code"] = "0"
            return self._finish_qr(challenge_id)

    def _finish_qr(self, challenge_id: str) -> dict[str, Any]:
        session = self._qr_sessions[challenge_id]
        client = session["client"]
        # Validate even an optional finish URL; legacy JD responses may
        # name an HTTP homepage, which is upgraded without a plaintext
        # request. Ticket success + first-party login cookies are enough;
        # visiting the homepage is unnecessary once those are issued.
        next_url = session.get("finish_url", "") if not session.get("finish_attempted") else ""
        if next_url:
            try:
                next_url = _qr_redirect(next_url)
            except ProviderError:
                self._drop_qr(challenge_id)
                raise
        for _ in range(4):
            if not next_url:
                break
            issued = {c.name: c.value for c in client.cookies.jar if c.domain == "jd.com" or c.domain.endswith(".jd.com")}
            if issued.get("thor") or (issued.get("pt_key") and issued.get("pt_pin")):
                next_url = ""
                break
            redirected = self._qr_request(client, next_url, allow_redirect=True)
            if 300 <= redirected.status_code < 400:
                location = redirected.headers.get("location", "")
                if not location:
                    self._drop_qr(challenge_id)
                    raise ProviderError("verification", "京东登录跳转未返回有效目标，未保存登录态。")
                try:
                    next_url = _qr_redirect(location, next_url)
                except ProviderError:
                    self._drop_qr(challenge_id)
                    raise
            else:
                next_url = ""
        if next_url:
            self._drop_qr(challenge_id)
            raise ProviderError("verification", "京东登录跳转未完成，请在官方页面完成验证。")
        session["finish_attempted"] = True
        cookies = {c.name: c.value for c in client.cookies.jar if c.domain == "jd.com" or c.domain.endswith(".jd.com")}
        known_names = sorted(set(cookies) & {"thor", "pin", "pinId", "pt_key", "pt_pin", "flash", "logining", "unick", "_pst", "_tp", "wlfstk_smdl", "QRCodeKey", "guid"})
        session["cookie_names"] = known_names
        try:
            authenticated = self._session_authenticated(client)
        except ProviderError:
            session["authenticated"] = None
            session["last_status"] = "verification_required"
            raise ProviderError("verification", "京东票据已响应，但官方登录有效性尚未确认（Cookie 字段：" + ", ".join(known_names) + "）；已暂存会话供诊断，未保存账号凭证。") from None
        session["authenticated"] = authenticated
        if not authenticated:
            session["last_status"] = "verification_required"
            raise ProviderError("auth", "京东票据已响应，但官方 session 确认为未登录（Cookie 字段：" + ", ".join(known_names) + "）；需在官网完成登录收尾，未保存账号凭证。")
        credentials = _renewed_credentials({}, client.cookies)
        try:
            _cookies(credentials)
        except ProviderError:
            session["last_status"] = "verification_required"
            raise ProviderError("auth", "京东 session 已确认登录，但凭证字段尚不兼容（Cookie 字段：" + ", ".join(known_names) + "）；已暂存会话供诊断。") from None
        self._drop_qr(challenge_id)
        return {"status": "confirmed", "credentials": credentials, "message": "京东扫码授权完成，仍需同步验证订单接口。"}

    def qr_diagnostics(self, challenge_id: str) -> dict[str, Any]:
        """Safe local diagnostics; no token, cookie values or redirect URLs."""
        with self._qr_lock:
            state = self._qr_sessions.get(challenge_id)
            if not state:
                return {"status": "expired"}
            return {
                "status": state.get("last_status", "pending"),
                "ticket_validated": bool(state.get("ticket_validated")),
                "cookie_names": list(state.get("cookie_names", [])),
                "authenticated": state.get("authenticated"),
            }

    def _drop_qr(self, challenge_id: str) -> None:
        session = self._qr_sessions.pop(challenge_id, None)
        if session:
            session["client"].close()

    @staticmethod
    def _qr_json(response: httpx.Response) -> dict[str, Any]:
        text = response.text.strip()
        callback = re.fullmatch(r"[A-Za-z_$][\w.$]*\s*\(\s*(.*)\s*\)\s*;?", text, re.S)
        if callback:
            text = callback.group(1)
        try:
            data = json.loads(text)
        except ValueError:
            raise ProviderError("schema", "京东扫码接口格式改变，请使用官方登录页。") from None
        if not isinstance(data, dict):
            raise ProviderError("schema", "京东扫码接口没有返回有效状态。")
        return data

    @staticmethod
    def _qr_request(client: httpx.Client, url: str, params: dict[str, Any] | None = None, *, allow_redirect: bool = False) -> httpx.Response:
        try:
            response = client.get(url, params=params)
        except httpx.RequestError:
            raise ProviderError("network", "连接京东扫码服务失败，请稍后重试。") from None
        if response.status_code == 429:
            raise ProviderError("rate_limit", "京东扫码服务限制访问频率，请稍后重试。")
        if response.status_code != 200 and not (allow_redirect and 300 <= response.status_code < 400):
            raise ProviderError("verification", "京东扫码服务拒绝当前访问，请使用官方登录页完成验证。")
        return response

    def _get(self, client: httpx.Client, url: str, params: dict[str, Any], *, headers: dict[str, str] | None = None, method: str = "GET", data: dict[str, Any] | None = None) -> dict[str, Any]:
        _query_stage(url, params)
        if self.request_interval:
            time.sleep(self.request_interval)
        try:
            response = client.request(method, url, params=params, headers=headers, data=data)
        except httpx.TimeoutException:
            raise ProviderError("network", "京东查询超时，本次保留旧数据。") from None
        except httpx.RequestError:
            raise ProviderError("network", "无法连接京东，请检查 NAS 网络；本次保留旧数据。") from None
        _query_stage(url, params, response.status_code)
        if response.status_code == 401:
            raise ProviderError("auth", "京东登录态失效，请重新登录。")
        if response.status_code == 403:
            raise ProviderError("verification", "京东拒绝当前访问，可能需要官方网页安全验证；本次保留旧数据。")
        if response.status_code == 429:
            raise ProviderError("rate_limit", "京东接口限制查询频率，请稍后重试。")
        if 300 <= response.status_code < 400:
            raise ProviderError("auth", "京东要求重新登录或验证，请打开官方订单页。")
        if response.status_code != 200:
            raise ProviderError("network", "京东服务暂未正常响应，本次保留旧数据。")
        text = response.text.strip()
        if re.match(r"(?is)<!doctype|<html", text):
            raise ProviderError("verification", "京东返回登录或验证页面，未取得订单数据。")
        # JSONP is decoded as data, never executed.
        callback = re.fullmatch(r"[A-Za-z_$][\w.$]*\s*\(\s*(.*)\s*\)\s*;?", text, re.S)
        if callback:
            text = callback.group(1)
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            raise ProviderError("schema", "京东返回非预期数据，不能确认同步成功。") from None
        if not isinstance(data, dict):
            raise ProviderError("schema", "京东响应格式改变，本次保留旧数据。")
        _check_errors(data)
        _remember_trusted_renewal(client)
        return data

    def check_session(self, credentials: dict[str, Any]) -> dict[str, Any]:
        """Unsigned official session probe; returns no nickname or cookies."""
        checked = self._check_browser_session(credentials)
        alive = checked["authenticated"]
        return {
            "authenticated": alive, "status": "authenticated" if alive else "expired",
            "message": "京东官方确认网页登录有效，订单查询覆盖仍需单独验证。" if alive else "京东官方确认登录态失效，请重新扫码。",
        }

    def _check_browser_session(self, credentials: dict[str, Any]) -> dict[str, Any]:
        """Private probe preserves parent-domain Cookie updates for the import."""
        cookies = _cookies(credentials)
        with httpx.Client(
            transport=self.transport, timeout=httpx.Timeout(15.0, connect=10.0),
            verify=True, follow_redirects=False,
            headers={"User-Agent": PC_USER_AGENT, "Referer": "https://www.jd.com/"},
        ) as client:
            _restore_web_session(client, credentials, cookies)
            alive = self._session_authenticated(client)
            result = {"authenticated": alive}
            if alive:
                result["credentials"] = _renewed_credentials({"query_mode": "pc"}, client.cookies)
            return result

    def _session_authenticated(self, client: httpx.Client) -> bool:
        data = self._get(client, SESSION_URL, {"method": "Login", "callback": "familyParcelSession"}, headers={"Referer": "https://www.jd.com/"})
        identity = data.get("Identity")
        if not isinstance(identity, dict) or not isinstance(identity.get("IsAuthenticated"), bool):
            raise ProviderError("schema", "京东登录有效性接口结构改变，未能确认登录态。")
        return identity["IsAuthenticated"]

    def _html(self, client: httpx.Client, url: str, params: dict[str, Any] | None = None) -> str:
        _query_stage(url, params)
        try:
            parsed = urlparse(url)
            port = parsed.port
        except (ValueError, TypeError):
            raise _rejected_read_link(url) from None
        allowed_list = parsed.hostname == "order.jd.com" and parsed.path == "/center/list.action"
        allowed_detail = parsed.hostname in ("details.jd.com", "details.yiyaojd.com") and parsed.path.startswith("/normal/") and parsed.path.endswith(".action")
        if parsed.scheme != "https" or parsed.username or parsed.password or port not in (None, 443) or not (allowed_list or allowed_detail):
            raise _rejected_read_link(url)
        if self.request_interval:
            time.sleep(self.request_interval)
        headers = {
            "User-Agent": PC_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        if allowed_detail:
            headers["Referer"] = PC_ORDER_URL
        try:
            response = client.get(url, params=params, headers=headers)
        except httpx.RequestError:
            raise ProviderError("network", "连接京东电脑订单页失败，本次保留旧数据。") from None
        _query_stage(url, params, response.status_code)
        if response.status_code == 429:
            raise ProviderError("rate_limit", "京东电脑订单页限制访问频率，请稍后重试。")
        if response.status_code == 401 or 300 <= response.status_code < 400:
            raise ProviderError("auth", "京东电脑订单页要求重新登录，请重新扫码授权。")
        if response.status_code == 403:
            raise ProviderError("verification", "京东电脑订单页拒绝访问，请在官方网页完成安全验证；未取得新数据。")
        if response.status_code != 200:
            raise ProviderError("network", "京东电脑订单页暂不可用，本次保留旧数据。")
        if len(response.content) > 4_000_000:
            raise ProviderError("schema", "京东网页响应超出预期大小，已停止解析。")
        text = response.text
        if re.search(r"<title[^>]*>[^<]*欢迎登录|id=[\"'](?:loginname|nloginpwd|loginsubmit)[\"']|(?:location|href)\s*=\s*[\"'][^\"']*passport\.jd\.com/(?:new/login|uc/login)", text, re.I):
            raise ProviderError("auth", "京东电脑订单页返回登录页面，请重新扫码。")
        if re.search(r"<title[^>]*>[^<]*(?:京东验证|安全验证)", text, re.I):
            raise ProviderError("verification", "京东要求人工安全验证，本次保留旧数据。")
        _remember_trusted_renewal(client)
        return text

    def _sync_pc_html(self, credentials: dict[str, Any], cookies: dict[str, str]) -> SyncResult:
        # Default matches the official 'last three months' dropdown. This is a
        # declared scope, not a claim that every historical order is returned.
        date_range = _text(credentials.get("date_range")) or "1"
        if not re.fullmatch(r"[12]|20\d{2}", date_range):
            raise ProviderError("config", "京东订单日期范围无效，请使用近三个月、今年或指定年份。")
        warnings = ["京东电脑订单查询范围为近三个月。" if date_range == "1" else "京东电脑订单按指定日期范围查询，范围以外的历史订单未包含。"]
        orders: dict[str, dict[str, Any]] = {}
        with httpx.Client(
            transport=self.transport, timeout=httpx.Timeout(20.0, connect=10.0),
            verify=True, follow_redirects=False,
        ) as client:
            _restore_web_session(client, credentials, cookies)
            for page in range(1, self.max_pages + 1):
                raw = self._html(client, PC_ORDER_URL, {"search": "0", "d": date_range, "s": "4096", "page": page})
                batch, last = _pc_page(raw)
                ids = [o["orderId"] for o in batch]
                if len(set(ids)) != len(ids) or (batch and not (set(ids) - orders.keys())):
                    raise ProviderError("incomplete", "京东电脑订单分页重复，无法确认订单完整性。")
                orders.update({o["orderId"]: o for o in batch})
                if last:
                    break
            else:
                raise ProviderError("incomplete", "京东电脑订单超过安全分页上限，本次保留旧数据。")
            parcels = []
            for order in _active_orders_first(orders):
                if _skip_order(order):
                    continue
                detail: dict[str, Any] = {}
                if _needs_trace(order):
                    html = self._html(client, order["_pc_detail_url"])
                    detail, notes = _pc_detail(html)
                    warnings.extend(notes)
                    if detail.get("_pc_state"):
                        order["progressInfo"]["content"] = detail["_pc_state"]
                batch, notes = _parcels(order, detail, _text(credentials.get("owner")))
                parcels.extend(batch)
                warnings.extend(notes)
            updated = _renewed_credentials(credentials, client.cookies)
            identity = _authenticated_jar_identity(client.cookies)
        return SyncResult(parcels=parcels, credentials=updated, complete=True, warnings=list(dict.fromkeys(warnings)), account_identity=identity)

    def _pc_api(self, client: httpx.Client, function_id: str, body: dict[str, Any], cookies: dict[str, str], *, detail_url: str = "") -> dict[str, Any]:
        # These functions only read the user's orders/trace. Do not route
        # arbitrary functionIds or any confirm/cancel/buy operation through it.
        if function_id not in ("pcorder_center_list", "pcorder_center_traceMultiPackage", "pcdetail_traceMultiPackage"):
            raise ProviderError("config", "京东查询操作不在只读允许范围。")
        params: dict[str, Any] = {
            "appid": "details-jd-com" if function_id == "pcdetail_traceMultiPackage" else "order-jd-com",
            "client": "pc", "clientVersion": "1.0.0", "uuid": next((item.value for item in client.cookies.jar
                if item.name == "__jda" and item.domain.lstrip(".") == "jd.com"
                and item.path == "/" and not item.is_expired()), ""),
            "loginType": "3", "t": str(int(time.time() * 1000)), "functionId": function_id,
        }
        payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        method = "POST"
        if function_id == "pcorder_center_traceMultiPackage":
            method = "GET"
            params["body"] = payload
            data = None
        elif detail_url:
            params["body"] = payload
            data = None
        else:
            params["source"] = "pc_order_center"
            data = {"body": payload}
        # The official page catches signing errors and still makes this read
        # request. Current authorized-account tests accept it without h5st.
        # If that changes, errors stay errors; no replayed/forged signatures.
        return self._get(client, PC_API_URL, params, method=method, data=data, headers={
            "User-Agent": PC_USER_AGENT, "Referer": detail_url or PC_ORDER_URL,
            "Origin": "https://details.jd.com" if function_id == "pcdetail_traceMultiPackage" else "https://order.jd.com",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        })

    def _pc_order_list(self, client: httpx.Client, body: dict[str, Any], cookies: dict[str, str]) -> dict[str, Any]:
        try:
            return self._pc_api(client, "pcorder_center_list", body, cookies)
        except ProviderError as error:
            if error.kind != "upstream" or getattr(error, "jd_business_code", None) != "3":
                raise
            # Code 3 alone is not authentication evidence. Ask the official
            # session endpoint once, using this same authorized client. Keep
            # the original list request's stage/HTTP/code as the failed query
            # evidence; the optional probe must not replace it or start retries.
            token = _QUERY_DIAGNOSTIC.set(None)
            try:
                authenticated = self._session_authenticated(client)
            except Exception:
                authenticated = None
            finally:
                _QUERY_DIAGNOSTIC.reset(token)
            if authenticated is False:
                raise _business_error("auth", "京东官方确认当前网页登录未认证，请重新扫码授权；原有包裹数据已保留。", "3") from None
            if authenticated is True:
                error.message += "京东官方确认网页登录仍有效，订单业务查询未成功。"
                error.args = (error.message,)
            raise error from None

    def _sync_pc(self, credentials: dict[str, Any], cookies: dict[str, str]) -> SyncResult:
        date_range = _text(credentials.get("date_range")) or "1"
        if not re.fullmatch(r"[12]|20\d{2}", date_range):
            raise ProviderError("config", "京东订单日期范围无效。")
        warnings = ["京东电脑订单查询范围为近三个月。" if date_range == "1" else "京东电脑订单按指定日期范围查询，范围外历史订单未包含。"]
        orders: dict[str, dict[str, Any]] = {}
        expected: int | None = None
        parcels: list[Parcel] = []
        unsupported_details = 0
        unresolved_missing_labels = 0
        unread_logistics = 0
        reading_entitlements = 0
        with httpx.Client(transport=self.transport, timeout=httpx.Timeout(25.0, connect=10.0), verify=True, follow_redirects=False) as client:
            _restore_web_session(client, credentials, cookies)
            for page_number in range(1, self.max_pages + 1):
                raw = self._pc_order_list(client, {"page": page_number, "s": 4096, "d": int(date_range)}, cookies)
                if (page_number == 1 and not orders and date_range == "1"
                        and self._browser_config[0] and _pc_empty_candidate(raw)):
                    # Same-version caller supplies whether ANY previous source
                    # exists. Preserve even old/absent records outside this
                    # recent scope; an isolated page proof never erases them.
                    # The browser seed supports only flat parent-domain
                    # cookies. Never broaden a host-only response cookie.
                    root_cookies = {item.name: item.value for item in client.cookies.jar
                                    if item.domain.lstrip(".") == "jd.com" and item.domain_specified and item.path == "/" and not item.is_expired()}
                    seed = {**credentials, "cookie": "; ".join(f"{name}={value}" for name, value in root_cookies.items())}
                    seed.pop("cookies", None)
                    seed.pop("cookie_jar", None)
                    checked = self._isolated_browser().verify_empty(seed)
                    if checked.get("scope") != "pc_recent_3_months":
                        raise ProviderError("schema", "京东官网无单范围尚无法核对，旧记录已保留。")
                    # The old browser reply exports only parent-domain values.
                    # Preserve scoped HTTP session cookies and the lifetime of
                    # any unchanged root cookie. Never copy scoped state into
                    # the browser or widen the server-issued scope.
                    verified_root = _cookies(checked["credentials"])
                    for item in list(client.cookies.jar):
                        if item.domain.lstrip(".") == "jd.com" and item.domain_specified and item.path == "/":
                            if item.name not in verified_root or verified_root[item.name] != item.value:
                                client.cookies.jar.clear(item.domain, item.path, item.name)
                    for name, value in verified_root.items():
                        if root_cookies.get(name) != value:
                            client.cookies.set(name, value, domain=".jd.com", path="/")
                    updated = _renewed_credentials({**credentials, "query_mode": "pc"}, client.cookies)
                    updated["cookie"] = checked["credentials"]["cookie"]
                    updated["query_scope"] = "pc_recent_3_months"
                    preserve = _QUERY_EXISTING_RECORDS.get()
                    notes = ["京东官方确认本轮登录有效，近三个月没有相关订单；未查询范围外历史订单。"]
                    if preserve:
                        notes.append("已有历史记录继续保留，未以近三个月无单将旧包裹标为缺席。")
                    return SyncResult(parcels=[], credentials=updated, complete=not preserve, warnings=notes,
                                      account_identity=_authenticated_cookie_identity(_cookies(updated)))
                page = _parse_page(raw)
                if page.total is not None:
                    if expected is not None and page.total != expected:
                        raise ProviderError("incomplete", "京东新订单分页期间总数变化，请稍后完整重试。")
                    expected = page.total
                ids = [_text(order["orderId"]) for order in page.orders]
                if len(set(ids)) != len(ids) or (page.orders and not (set(ids) - orders.keys())):
                    raise ProviderError("incomplete", "京东新订单分页重复，无法确认完整性。")
                orders.update({_text(order["orderId"]): _modern_order(order) for order in page.orders})
                if expected is not None and len(orders) > expected:
                    raise ProviderError("incomplete", "京东订单数量超过声明总数，已保留旧数据。")
                if page.more is True and (not page.orders or len(orders) == expected):
                    raise ProviderError("incomplete", "京东新订单仍有下一页但数据不完整。")
                if page.more is False or not page.orders or (expected is not None and len(orders) == expected):
                    if expected is not None and len(orders) != expected:
                        raise ProviderError("incomplete", "京东新订单分页未达到声明总数，已保留旧数据。")
                    break
            else:
                raise ProviderError("incomplete", "京东新订单超过安全分页上限，已保留旧数据。")
            if any(order.get("_state_label_missing") is True for order in orders.values()):
                warnings.append("部分京东订单未返回状态名称，未按数字猜测；实际包裹状态以承运轨迹为准。")
            for order in _active_orders_first(orders):
                if _skip_order(order):
                    continue
                detail: dict[str, Any] = {"recvMobile": _first(_obj(order.get("consigneeInfo")), "mobile")}
                raw_url = _first(_obj(order.get("itemDetail")), "itemUrl")
                if "\\" in raw_url or any(ord(char) < 32 or ord(char) == 127 for char in raw_url):
                    _query_stage(raw_url, None)
                    raise _rejected_read_link(raw_url)
                try:
                    detail_url = urljoin(PC_ORDER_URL, raw_url) if raw_url else ""
                except (TypeError, ValueError):
                    _query_stage(raw_url, None)
                    raise _rejected_read_link(raw_url) from None
                if detail_url and urlparse(detail_url).scheme == "http":
                    # The list may provide official legacy HTTP detail links.
                    # Skip before the virtual/warehouse shortcuts as well:
                    # neither HTTP nor an invented HTTPS upgrade is requested.
                    _query_stage(detail_url, None)
                    if not _skippable_business_detail(detail_url):
                        raise _rejected_read_link(detail_url)
                    unsupported_details += 1
                    parcels.append(_unread_detail_order(order, _text(credentials.get("owner"))))
                    continue
                # The current list hides its trace button on completed orders,
                # including physical third-party shipments. That UI flag does
                # not imply the read-only detail has no tracking information.
                if detail_url and urlparse(detail_url).hostname == "m-xnzy.jd.com":
                    if not _skippable_business_detail(detail_url):
                        _query_stage(detail_url, None)
                        raise _rejected_read_link(detail_url)
                    warnings.append("部分京东订单属于独立虚拟业务详情，目前保留订单记录，未将其推测为实物快递。")
                elif _needs_trace(order) and detail_url:
                    try:
                        html = self._html(client, detail_url)
                    except ProviderError as error:
                        if not (getattr(error, "jd_rejected_read_link", False)
                                and error.kind == "schema" and (_skippable_business_detail(detail_url) or _skippable_external_detail(detail_url))):
                            raise
                        # This rejected link is never requested or upgraded.
                        # Keep the real order in an independent ledger source
                        # while a partial save preserves old physical codes,
                        # payloads and dates under their original source IDs.
                        unsupported_details += 1
                        parcels.append(_unread_detail_order(order, _text(credentials.get("owner"))))
                        continue
                    nodes = _HtmlTree(html).root.nodes()
                    hidden = {node.attrs.get("id") or node.attrs.get("name"): node.attrs.get("value", "") for node in nodes if node.tag == "input" and node.attrs.get("type", "").lower() == "hidden"}
                    required = ("orderStatus", "orderType", "orderStoreId", "pickDate")
                    if not all(key in hidden for key in required):
                        # Some official detail layouts expose the trace directly
                        # rather than the modern API's hidden query parameters.
                        # Reuse the validated legacy parser, never invent fields.
                        wares = order.get("wareList")
                        if (isinstance(wares, list) and wares
                                and all(isinstance(w, dict) and isinstance(w.get("name"), str)
                                    and re.fullmatch(r"(?:【赠品】)?京东读书VIP[（(][0-9]{1,4}天[，,]登录京东读书APP查看[）)]",
                                        re.sub(r"\s+", "", w["name"]), re.I) for w in wares)):
                            reading_entitlements += 1
                            ledger = _unread_detail_order(order, _text(credentials.get("owner")))
                            ledger.status_raw = "京东读书数字权益：登录京东读书App查看，不对应实物快递。"
                            parcels.append(ledger)
                            continue
                        try:
                            legacy, notes = _pc_detail(html)
                        except ProviderError as error:
                            if error.kind not in {"schema", "incomplete"}:
                                raise
                            legacy = {}
                        # Only a real waybill AND dated trace can update a
                        # physical source. A summary alone cannot replace codes.
                        if (legacy.get("carriageId") and legacy.get("dealLogList")
                                and parse_qs(urlparse(detail_url).query).get("orderid") == [_text(order["orderId"])]):
                            detail.update(legacy)
                            warnings.extend(notes)
                        else:
                            unread_logistics += 1
                            ledger = _unread_detail_order(order, _text(credentials.get("owner")))
                            ledger.status_raw = "京东订单已返回；详情页缺少物流查询字段，原有包裹与取件码继续保留。"
                            parcels.append(ledger)
                            continue
                    else:
                        body = {"orderId": order["orderId"], **{key: hidden[key] for key in required}}
                        raw_detail = self._pc_api(client, "pcdetail_traceMultiPackage", body, cookies, detail_url=detail_url)
                        detail, notes = _modern_detail(order, raw_detail)
                        warnings.extend(notes)
                else:
                    warnings.append("部分京东订单暂未提供物流入口，已保留订单记录，不将订单号当作运单号。")
                batch, notes = _parcels(order, detail, _text(credentials.get("owner")))
                if (order.get("_state_label_missing") is True
                        and not any(parcel.record_kind == "parcel" and parcel.tracking_number
                                    and parcel.tracking_number != _text(order.get("orderId"))
                                    and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{4,79}", parcel.tracking_number)
                                    for parcel in batch)):
                    # Without either a state label or a real waybill, this
                    # response cannot replace an old physical shipment or
                    # prove its absence. Keep the real order visible in an
                    # independent ledger namespace: even a partial upsert
                    # under its old source ID would erase the pickup details.
                    unresolved_missing_labels += 1
                    order_id = _text(order["orderId"])
                    order_events = {(event["time"], event["text"]): event
                                    for parcel in batch for event in parcel.order_events}
                    parcels.append(Parcel(
                        source_id=f"order:missing-state:{order_id}", record_kind="order",
                        order_id=order_id, status="unknown",
                        owner=_text(credentials.get("owner")),
                        phone=_first(_obj(order.get("consigneeInfo")), "mobile"),
                        title=_title(order, {}),
                        status_raw="京东订单已返回，尚未取得可核对的物流状态与真实运单。",
                        order_events=_ordered_events(list(order_events.values())),
                    ))
                    continue
                parcels.extend(batch)
                warnings.extend(notes)
            updated = _renewed_credentials(credentials, client.cookies)
            identity = _authenticated_jar_identity(client.cookies)
        if unsupported_details:
            warnings = [f"京东已返回订单列表，其中 {unsupported_details} 个独立业务详情暂不支持；其他可读订单已更新，旧记录已保留，无需因此重新登录。",
                        *warnings]
        if unresolved_missing_labels:
            warnings = ["京东订单列表已返回；部分订单缺少状态名称且尚未取得真实运单，旧包裹与取件码已保留，无需因此重新登录。", *warnings]
        if reading_entitlements:
            warnings.append("京东读书数字权益已保留在订单记录中，不作为实物快递；既有历史包裹继续保留。")
        if unread_logistics:
            warnings = [f"京东订单列表已更新；{unread_logistics}单物流详情解析失败，其他可读物流已更新，原有包裹与取件码保留，无需因此重新登录。", *warnings]
        return SyncResult(parcels=parcels, credentials=updated, complete=not (unsupported_details or unresolved_missing_labels or unread_logistics or reading_entitlements), warnings=list(dict.fromkeys(warnings)), account_identity=identity)

    def sync_with_context(self, credentials: dict[str, Any], *, has_existing_records: bool) -> SyncResult:
        if type(has_existing_records) is not bool:
            raise ProviderError("config", "京东历史记录范围上下文无效。")
        token = _QUERY_EXISTING_RECORDS.set(has_existing_records)
        try:
            return self.sync(credentials)
        finally:
            _QUERY_EXISTING_RECORDS.reset(token)

    def sync(self, credentials: dict[str, Any]) -> SyncResult:
        # Context-local evidence cannot bleed between accounts/threads, and is
        # removed on every outcome. It never includes URLs, bodies or cookies.
        context = {"stage": "session_fields"}
        token = _QUERY_DIAGNOSTIC.set(context)
        renewal = {"enabled": False, "credentials": credentials, "initial": {}, "candidate": None}
        renewal_token = _QUERY_RENEWAL.set(renewal)
        try:
            return self._sync(credentials)
        except ProviderError as error:
            if (error.kind in {"network", "network_error", "schema", "protocol", "incomplete", "upstream", "upstream_error", "rate_limit", "rate_limited"}
                    and isinstance(renewal.get("candidate"), dict)):
                error.credentials_update = renewal["candidate"]
            raise _diagnosed_error(error, context) from None
        finally:
            _QUERY_RENEWAL.reset(renewal_token)
            _QUERY_DIAGNOSTIC.reset(token)

    def _sync(self, credentials: dict[str, Any]) -> SyncResult:
        cookies = _cookies(credentials)
        mode = _text(credentials.get("query_mode")) or ("pc" if cookies.get("thor") else "wq")
        renewal = _QUERY_RENEWAL.get()
        if renewal is not None and mode in {"pc", "pc_html"}:
            renewal.update(enabled=True, initial=cookies)
        if mode == "pc":
            return self._sync_pc(credentials, cookies)
        if mode == "pc_html":
            return self._sync_pc_html(credentials, cookies)
        if mode != "wq":
            raise ProviderError("config", "京东查询模式无效。")
        owner = _text(credentials.get("owner"))
        warnings: list[str] = []
        orders: dict[str, dict[str, Any]] = {}
        total_expected: int | None = None
        with httpx.Client(
            transport=self.transport, timeout=httpx.Timeout(20.0, connect=10.0),
            verify=True, follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/javascript, */*", "Referer": ORDER_CENTER},
        ) as client:
            _restore_web_session(client, credentials, cookies)
            for page_number in range(1, self.max_pages + 1):
                raw = self._get(client, ORDER_URL, {
                    "order_type": "0", "start_page": page_number,
                    "last_page": page_number - 1, "page_size": self.page_size,
                    "callersource": "mainorder", "sceneval": "2", "g_ty": "ls",
                    "t": str(int(time.time() * 1000)),
                })
                page = _parse_page(raw)
                if page.total is not None:
                    if total_expected is not None and page.total != total_expected:
                        raise ProviderError("incomplete", "京东分页期间订单总数发生变化，请稍后重试完整同步。")
                    total_expected = page.total
                ids = [_text(o["orderId"]) for o in page.orders]
                if len(set(ids)) != len(ids):
                    raise ProviderError("incomplete", "京东单页出现重复订单，无法确认分页完整性。")
                new_ids = set(ids) - orders.keys()
                if page.orders and not new_ids:
                    raise ProviderError("incomplete", "京东分页重复返回旧页，已停止并保留旧数据。")
                orders.update({str(o["orderId"]): o for o in page.orders})
                if total_expected is not None and len(orders) > total_expected:
                    raise ProviderError("incomplete", "京东订单数量与分页总数不一致，本次保留旧数据。")
                if page.more is True and (not page.orders or total_expected == len(orders)):
                    raise ProviderError("incomplete", "京东仍标记有后续订单，但分页结果不完整。")
                if page.more is False or not page.orders or (total_expected is not None and len(orders) == total_expected):
                    if total_expected is not None and len(orders) != total_expected:
                        raise ProviderError("incomplete", "京东订单分页未达到声明总数，本次保留旧数据。")
                    break
            else:
                raise ProviderError("incomplete", "京东订单超过本次安全分页上限，不能确认同步完整。")

            parcels: list[Parcel] = []
            for order in _active_orders_first(orders):
                if _skip_order(order):
                    continue
                if _needs_trace(order):
                    state = _obj(order.get("stateInfo")) or _obj(order.get("orderStatusInfo"))
                    raw_detail = self._get(client, TRACE_URL, {
                        "deal_id": str(order["orderId"]),
                        "orderstate": _first(state, "stateCode", "originOrderStatus") or "15",
                        "ordertype": _text(order.get("orderType")),
                        "sceneval": "2", "t": str(int(time.time() * 1000)),
                    })
                    detail = _obj(raw_detail.get("body")) or _obj(raw_detail.get("data")) or raw_detail
                    if not any(key in detail for key in ("dealLogList", "carriageId", "carrier", "orderWareList", "packageList")):
                        raise ProviderError("schema", "京东未返回可识别的物流详情，不能确认当前包裹状态。")
                else:
                    raw_detail = {}
                batch, notes = _parcels(order, raw_detail, owner)
                parcels.extend(batch)
                warnings.extend(notes)
            new_credentials = _renewed_credentials(credentials, client.cookies)
            identity = _authenticated_jar_identity(client.cookies)
        return SyncResult(parcels=parcels, credentials=new_credentials, complete=True, warnings=list(dict.fromkeys(warnings)), account_identity=identity)
