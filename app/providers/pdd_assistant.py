"""Scoped, read-only PDD logistics-assistant RPC and conservative projection.

The private worker supplies sanitized official page observations. This adapter
does not log in, infer recipients, update credentials, or submit pickup actions.
Global capture completeness and identity remain unverified; each scope has its
own contract, and only an independently validated pickup snapshot grants native
current-inventory evidence to storage.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import re
from typing import Any
from urllib.parse import quote

import httpx

from .base import Parcel, ProviderError, SyncResult
from .pinduoduo import PinduoduoProvider, _binding, _MAX_RESPONSE, _TIMEOUT, transport_status
from ..product_media import product_thumbnail
from ..source_scopes import normalize_assistant_pickup_code, pickup_text_terminal


RECEIVE = "assistant_receive"
PICKUP = "assistant_pickup"
SCOPES = frozenset({RECEIVE, PICKUP})
PICKUP_TERMINAL_WARNING = "平台待取清单与明确签收或取走记录矛盾，已保留取件码，请核对。"
_ENTRY_KINDS = frozenset({"phones", "tabs", "list", "pickup"})
_MAX_ROWS = 300
_MAX_ENTRIES = 24
_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f]|https?://|(?:access[_-]?token|cookie|authorization|localstorage|sessionstorage)\s*[:=]", re.I)
_TRACK = re.compile(r"[A-Z0-9][A-Z0-9_-]{4,79}\Z")
_NOT_TRACK = frozenset({"UNKNOWN", "NONE", "NULL", "UNDEFINED", "NO_WAYBILL", "NO-WAYBILL", "NEEDSMS"})
_EXPLICIT_PERSON = re.compile(r"已取走|已领取|已取出|(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]|本人签收|本人.{0,3}已签收|客户已签收")
_DELIVERED = re.compile(r"已送达|已经送达|派送成功|配送(?:已)?完成|已完成配送|已投递|已派送至(?:本人|收件人|客户|您|你)")
_PROXY_PLACE = re.compile(r"驿站|代收点|自提|快递柜|柜机|丰巢|门卫|保安|前台|转运|分拨|配送站|配送中心|网点|营业部")
_LABEL_STATES = frozenset({"待取件", "待领取", "待自提", "已入柜", "运输中", "派送中", "派件中", "配送中",
    "已取走", "已领取", "已取出", "本人签收", "配送异常", "运输异常", "派送失败", "投递失败"})
_CARRIER_ALIASES = {"zto": "中通", "zhongtong": "中通", "中通快递": "中通", "中通速递": "中通",
    "sto": "申通", "shentong": "申通", "申通快递": "申通", "sf": "顺丰", "shunfeng": "顺丰",
    "顺丰快递": "顺丰", "顺丰速运": "顺丰", "jd": "京东", "jdl": "京东", "jingdong": "京东",
    "京东快递": "京东", "京东物流": "京东", "yt": "圆通", "yuantong": "圆通", "圆通快递": "圆通",
    "圆通速递": "圆通", "yunda": "韵达", "韵达快递": "韵达", "jt": "极兔", "j&t": "极兔",
    "jtexpress": "极兔", "极兔快递": "极兔", "极兔速递": "极兔"}
_UNKNOWN_CARRIERS = frozenset({"", "未知", "未知快递", "其他", "其它", "其他快递", "其它快递",
    "承运商待确认", "待确认", "暂无", "unknown", "other", "none", "null"})


@dataclass
class AssistantSync:
    results: dict[str, SyncResult] = field(default_factory=dict)
    errors: dict[str, ProviderError] = field(default_factory=dict)


def _error(scope: str | None = None) -> ProviderError:
    subject = "亲友收件" if scope == RECEIVE else "亲友待取" if scope == PICKUP else "物流助手"
    return ProviderError("schema", f"拼多多{subject}返回结构或查询范围无法确认，已保留上次记录。")


def _require(condition: bool, scope: str | None = None) -> None:
    if not condition:
        raise _error(scope)


def _integer(value: Any, *, limit: int = _MAX_ROWS * _MAX_ENTRIES) -> bool:
    return type(value) is int and 0 <= value <= limit


def _text(value: dict, key: str, limit: int = 160, *, numeric: bool = False) -> str:
    if key not in value:
        return ""
    item = value[key]
    if numeric and type(item) is int and 0 <= item <= 9007199254740991:
        item = str(item)
    if not isinstance(item, str) or len(item) > limit or _UNSAFE_TEXT.search(item):
        raise _error()
    return item.strip()


def _rows(value: Any) -> list[dict]:
    if not isinstance(value, list) or len(value) > _MAX_ROWS or any(not isinstance(v, dict) for v in value):
        raise _error()
    return value


def _carrier(value: str) -> str:
    normalized = value.strip().lower()
    return "" if normalized in _UNKNOWN_CARRIERS else _CARRIER_ALIASES.get(normalized, value.strip())


def _order(row: dict) -> str:
    primary = _text(row, "order_sn")
    linked = {_text(value, "order_sn") for value in _rows(row["order_list"])} if "order_list" in row else set()
    linked.discard("")
    _require(not primary or not linked or primary in linked)
    # Several linked orders in one physical parcel do not prove a single
    # parent. Preserve a primary only when the source explicitly supplied one.
    return primary or (next(iter(linked)) if len(linked) == 1 else "")


def _identity(row: dict) -> tuple[str, str, str]:
    order = _order(row)
    raw_track = _text(row, "tracking_number")
    track = "".join(raw_track.upper().split())
    track = track if _TRACK.fullmatch(track) and track not in _NOT_TRACK else ""
    if track and track == "".join(order.upper().split()):
        track = ""
    return _carrier(_text(row, "shipping_name")), track, order


def _source_id(scope: str, carrier: str, track: str, order: str) -> str:
    physical = ["parcel", carrier, track, order] if track else ["order", order]
    digest = hashlib.sha256(json.dumps(physical, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    return scope + ":" + digest


def _proxy_delivery_context(text: str) -> bool:
    """Identify the parcel's destination/recipient, not a service contact.

    Keep later collection clauses: a delivered first sentence followed by
    "凭码到驿站领取" still describes proxy storage. Merely offering a 网点 or
    营业部 phone contact cannot undo a direct delivery statement.
    """
    clauses = []
    for clause in re.split(r"[，,。；;！!\n]+", text):
        service = re.match(r"\s*(?:如有(?:疑问|问题)|若有(?:疑问|问题)|有(?:疑问|问题)|(?:请|可|可以)联系|(?:网点|营业部|客服|投诉|联系)电话)", clause)
        pickup = re.search(r"凭.{0,12}(?:取件码|提货码|码)|取件地址|领取|取件(?!码)|自提|自取|代收|代签|暂存|存放|入柜", clause)
        if service and not pickup:
            continue
        clauses.append(clause)
    context = "，".join(clauses)
    site = "(?:" + _PROXY_PLACE.pattern + ")"
    destination = r"(?:送达|投递|投放|派送至|配送至|送至|到达|派送成功|投递成功|放入|放在|存放|暂存|入库|已由|签收人[:：]?)"
    return bool(re.search(destination + r"[^，。；;]{0,60}" + site, context)
        or re.search(site + r"[^，。；;]{0,30}(?:代收|代签|签收|暂存|待取|领取|取件(?!码)|自提|自取)", context)
        or re.search(r"取件地址[^，。；;]{0,40}" + site, context))


def _state(row: dict, *, station_present: bool = False) -> str:
    text = _text(row, "track_desc", 300)
    if not text:
        label = _text(row, "status_type_desc")
        text = label if label in _LABEL_STATES else ""
    result = transport_status(text)
    if result == "collected" and not (_EXPLICIT_PERSON.search(text)
            or _DELIVERED.search(text) and not station_present and not _proxy_delivery_context(text)):
        # "近1周已签收"/"已签收" and carrier receipt alone do not prove that
        # the recipient withdrew a depot/cabinet parcel. Validated station
        # fields remain pickup-site context even when their local alias lacks
        # a word such as 驿站/丰巢. They are not appended to physical events.
        # Native numbers never participate in this classification.
        return "unknown"
    return result


def _parcel(row: dict, scope: str) -> Parcel:
    if "combine_list" in row:
        _require(not _rows(row["combine_list"]), scope)  # No unproven nested-package semantics.
    carrier, track, order = _identity(row)
    _require(bool(track or scope == RECEIVE and order), scope)
    kind = "parcel" if track else "order"
    code = normalize_assistant_pickup_code(_text(row, "pick_code", 128, numeric=True)) if kind == "parcel" else ""
    if code.lower() in {"needsms", "null", "none", "unknown", "undefined", "--", "暂无", "无", "待获取"}:
        code = ""
    text = list(dict.fromkeys(value for value in (_text(row, "track_desc", 300),
        _text(row, "status_type_desc"), _text(row, "source_type_desc")) if value))
    site = row.get("station", {})
    _require(isinstance(site, dict), scope)
    address, company = _text(site, "address", 300), _text(site, "company_name", 300)
    location = address or company
    if address and company and company not in address:
        location = company + " · " + address
        if len(location) > 512:
            # The source address is already bounded to 300 characters; keep
            # it intact instead of exceeding the inventory marker's limit or
            # truncating a pickup instruction in the middle of an address.
            location = address
    state = ("unknown" if kind == "order" else "pending" if scope == PICKUP
             else _state(row, station_present=bool(address or company)))
    if state in {"collected", "in_transit", "exception"}:
        code = ""
    return Parcel(source_id=_source_id(scope, carrier, track, order), tracking_number=track, carrier=carrier,
        order_id=order, record_kind=kind, status=state, pickup_code=code, location=location,
        thumbnail_url=product_thumbnail(row.get("thumbnail_url")), title=_text(row, "package_desc", 300), status_raw="；".join(text))


def _validate_bundle(bundle: Any, credentials: dict) -> tuple[list[dict], dict]:
    account_id, generation = _binding(credentials)
    _require(isinstance(bundle, dict))
    _require(type(bundle.get("schema_version")) is int and bundle["schema_version"] == 1
        and bundle.get("capture_kind") == "pdd_assistant" and bundle.get("preview") is False
        and bundle.get("complete") is False and bundle.get("producer_complete") is False
        and bundle.get("coverage") == "unverified" and bundle.get("identity") == "unverified")
    _require(bundle.get("account_id") == account_id and type(bundle.get("generation")) is int
        and bundle["generation"] == generation)
    entries = bundle.get("entries")
    _require(isinstance(entries, list) and 0 < len(entries) <= _MAX_ENTRIES)
    for entry in entries:
        _require(isinstance(entry, dict) and entry.get("kind") in _ENTRY_KINDS
            and entry.get("source") in {"ssr", "network"} and isinstance(entry.get("data"), dict))
        if entry["source"] == "ssr":
            _require(entry.get("page") in {"search", "pickup"})
        elif "page" in entry:
            _require(entry["page"] in {"search", "pickup"})
        for field in ("offset", "count", "query_type", "status_type"):
            if field in entry:
                _require(_integer(entry[field]))
        if entry["kind"] == "phones":
            _rows(entry["data"].get("new_binding_list"))
    _require(any(entry["kind"] == "phones" for entry in entries))
    coverage = bundle.get("scoped_coverage")
    _require(isinstance(coverage, dict))
    return entries, coverage


def _receive_pagination(observations: list[dict], value: Any) -> dict:
    """Recheck native offset observations; terminal is not inventory authority."""
    fields = {"pages_observed", "rows_unique", "terminal", "stop_reason"}
    stops = {"terminal", "page_limit", "row_limit", "no_progress", "budget", "unavailable",
        "not_observed", "sequence_unconfirmed", "query_failed"}
    _require(isinstance(value, dict) and set(value) == fields
        and _integer(value.get("pages_observed"), limit=_MAX_ENTRIES)
        and _integer(value.get("rows_unique"), limit=_MAX_ROWS)
        and type(value.get("terminal")) is bool and value.get("stop_reason") in stops, RECEIVE)
    def row_key(row):
        for field in ("tracking_number", "order_sn"):
            raw = row.get(field) if isinstance(row, dict) else None
            if isinstance(raw, str) and raw.strip():
                return field + ":" + raw.strip()
        return None
    def rows(entry):
        return entry["data"]["track_info_list"]
    unique = {row_key(row) for entry in observations for row in rows(entry)} - {None}
    pages = [entry for entry in observations if _integer(entry.get("offset"), limit=3000)
        and _integer(entry.get("count"), limit=100) and entry["count"] > 0
        and _integer(entry.get("status_type"), limit=1000) and len(rows(entry)) <= entry["count"]]
    _require(value["rows_unique"] == len(unique)
        and value["pages_observed"] == len({(entry["status_type"], entry["count"], entry["offset"]) for entry in pages}), RECEIVE)
    seed = next((entry for entry in pages if entry["offset"] == 0), None)
    valid = bool(seed) and len(pages) == len(observations)
    offsets = {}
    if valid:
        for entry in pages:
            if entry["status_type"] != seed["status_type"] or entry["count"] != seed["count"]:
                valid = False
                break
            previous = offsets.get(entry["offset"])
            if previous is not None and rows(previous) != rows(entry):
                valid = False
                break
            offsets[entry["offset"]] = entry
    expected, terminal, seen = 0, False, set()
    if valid:
        for offset, entry in sorted(offsets.items()):
            if offset != expected or terminal:
                valid = False
                break
            for row in rows(entry):
                key = row_key(row)
                if key is None or key in seen:
                    valid = False
                    break
                seen.add(key)
            if not valid:
                break
            terminal = len(rows(entry)) < entry["count"]
            expected += entry["count"]
    terminal = bool(valid and terminal)
    if value["stop_reason"] == "query_failed":
        _require(value["terminal"] is False, RECEIVE)
    else:
        _require(value["terminal"] is terminal
            and (value["stop_reason"] == "terminal") is terminal
            and (valid or value["stop_reason"] == "sequence_unconfirmed"), RECEIVE)
    return value


def _receive(entries: list[dict], coverage: Any) -> SyncResult:
    _require(isinstance(coverage, dict) and coverage.get("complete") is False
        and coverage.get("status") in {"partial", "unobserved"}
        and coverage.get("reason") in {"first_screen_only", "bounded_pagination"}
        and _integer(coverage.get("rows_observed")), RECEIVE)
    observations = [entry for entry in entries if entry["kind"] == "list"
                    and "track_info_list" in entry["data"]]
    if (not observations and not any(entry["kind"] == "list" for entry in entries)
            and coverage["status"] == "unobserved" and coverage["rows_observed"] == 0):
        # Missing capture evidence is not an invalid parcel, expired login,
        # or a successful empty receive list. Keep the prior scope snapshot.
        raise ProviderError("upstream_error", "拼多多收件页面本轮未返回记录，已保留旧数据。")
    _require(bool(observations) and coverage["status"] == "partial", RECEIVE)
    parcels: dict[str, Parcel] = {}
    seen = 0
    for entry in observations:
        _require(entry.get("query_type") == 0 and type(entry.get("query_type")) is int
            and (entry["source"] != "ssr" or entry.get("page") == "search"), RECEIVE)
        rows = _rows(entry["data"]["track_info_list"])
        seen += len(rows)
        for row in rows:
            item = _parcel(row, RECEIVE)
            previous = parcels.get(item.source_id)
            if previous and previous != item:
                # Different snapshots have no proven physical time ordering.
                # Preserve old storage instead of allowing capture order to
                # choose contradictory codes or final physical states.
                raise _error(RECEIVE)
            parcels[item.source_id] = item
    _require(seen == coverage["rows_observed"], RECEIVE)
    _require(len(parcels) <= _MAX_ROWS, RECEIVE)
    warnings = [f"收件清单本轮{len(parcels)}条（首屏，非全量）。"]
    if coverage["reason"] == "bounded_pagination":
        pagination = _receive_pagination(observations, coverage.get("pagination"))
        warnings = [f"收件清单本轮{len(parcels)}条（分页观察，非全量）。"]
        stops = {"terminal": "官网当前分类已到末页", "page_limit": "达到本轮分页上限",
            "row_limit": "达到本轮条数上限", "no_progress": "官网未继续返回后页", "budget": "本轮时间预算已用完",
            "unavailable": "本轮未取得分页入口", "not_observed": "本轮未返回收件页", 
            "sequence_unconfirmed": "分页连续性尚未确认", "query_failed": "后页请求未完成，已保留先前有效记录"}
        warnings.append(f"本轮观察{pagination['pages_observed']}页；{stops[pagination['stop_reason']]}；不据此判定包裹已取走。")
    else:
        _require("pagination" not in coverage, RECEIVE)
    # Receive pagination never grants pickup inventory or negative evidence.
    return SyncResult(list(parcels.values()), complete=False, source_scope=RECEIVE, warnings=warnings)


def _pickup(entries: list[dict], coverage: Any, ssr: Any) -> SyncResult:
    _require(isinstance(coverage, dict) and type(coverage.get("complete")) is bool
        and coverage.get("status") in {"complete", "partial", "unobserved"}
        and coverage.get("reason") in {"explicit_count_match", "count_or_schema_unconfirmed", "not_observed"}
        and _integer(coverage.get("rows_observed"))
        and (coverage.get("server_count") is None or _integer(coverage.get("server_count"), limit=_MAX_ROWS)), PICKUP)
    observations = [entry for entry in entries if entry["kind"] == "pickup"]
    _require(bool(observations) and coverage["status"] != "unobserved", PICKUP)
    snapshots: list[tuple[dict, list[Parcel]]] = []
    for entry in observations:
        _require(entry["source"] != "ssr" or entry.get("page") == "pickup", PICKUP)
        count = entry["data"].get("count")
        rows = _rows(entry["data"].get("combine_list"))
        _require(_integer(count, limit=_MAX_ROWS), PICKUP)
        items = [_parcel(row, PICKUP) for row in rows]
        # Physical waybills, not shipping_id/order-only rows, establish
        # inventory members. Repeated waybills remain ambiguous even when the
        # source supplied distinct order numbers or carrier aliases.
        _require(all(item.tracking_number for item in items)
            and len({item.tracking_number for item in items}) == len(items), PICKUP)
        snapshots.append((entry, items))
    latest, parcels = snapshots[-1]
    _require(coverage["rows_observed"] == len(parcels)
        and coverage["server_count"] == latest["data"]["count"], PICKUP)
    explicit_ssr = [(entry, items) for entry, items in snapshots if entry["source"] == "ssr" and entry.get("page") == "pickup"]
    pickup_meta = [meta for meta in ssr if isinstance(meta, dict) and meta.get("page") == "pickup"] if isinstance(ssr, list) else []
    coherent = all(entry["data"]["count"] == len(items) == len(parcels)
        and {item.source_id for item in items} == {item.source_id for item in parcels} for entry, items in snapshots)
    # A complete flag from the producer is only an upper bound. Main repeats
    # identity/count checks and requires the current official SSR shape.
    complete = (coverage["complete"] is True and coverage["status"] == "complete"
        and coverage["reason"] == "explicit_count_match" and coherent and bool(explicit_ssr)
        and len(pickup_meta) == 1 and pickup_meta[0].get("status") == "available"
        and pickup_meta[0].get("pickup_count_matches") is True
        and type(pickup_meta[0].get("pickup_server_count")) is int
        and pickup_meta[0]["pickup_server_count"] == len(parcels)
        and type(pickup_meta[0].get("parcel_rows")) is int and pickup_meta[0]["parcel_rows"] == len(parcels))
    if coverage["complete"] is True:
        _require(complete, PICKUP)
    codes: dict[str, set[str]] = {}
    terminals: dict[str, set[bool]] = {}
    for _, observed in snapshots:
        for item in observed:
            terminals.setdefault(item.source_id, set()).add(pickup_text_terminal(item.status_raw))
            if item.pickup_code:
                codes.setdefault(item.source_id, set()).add(item.pickup_code)
    _require(all(len(values) == 1 for values in codes.values()), PICKUP)
    # A terminal physical summary in one observation cannot disappear merely
    # because another response supplied the chosen SSR row. Without actual
    # event dates there is no safe ordering or cross-response text merge.
    _require(all(len(values) == 1 for values in terminals.values()), PICKUP)
    if complete:
        # The explicit available SSR snapshot is the completeness witness.
        # A matching natural response may fill only a missing instruction;
        # every identity/count has already matched and conflicting codes were
        # rejected. No nonempty code, station, status or time is overwritten.
        parcels = [replace(item, pickup_code=next(iter(codes[item.source_id])))
                   if not item.pickup_code and item.source_id in codes else item
                   for item in explicit_ssr[-1][1]]
    text_conflict = any(pickup_text_terminal(item.status_raw) for item in parcels)
    if text_conflict:
        # Preserve the native pending instruction, not an unqualified stock
        # assertion or a fabricated collection. Storage projects the explicit
        # contradiction into its existing code-panel verification warning.
        complete = False
    _require(bool(parcels) or complete, PICKUP)  # Partial/unknown is never a successful empty inventory.
    return SyncResult(parcels, complete=complete, source_scope=PICKUP,
        warnings=[PICKUP_TERMINAL_WARNING] if text_conflict else [] if complete
                 else ["本轮待取清单范围尚未确认，保留上次记录。"],
        current_inventory_source_ids=tuple(item.source_id for item in parcels) if complete else ())


def parse_assistant_bundle(bundle: Any, credentials: dict, *, scopes: Any) -> AssistantSync:
    if not isinstance(scopes, (tuple, list, set, frozenset)) or not scopes or len(scopes) > 2:
        raise ValueError("Explicit assistant scopes are required")
    requested = frozenset(scopes)
    if not requested <= SCOPES or len(requested) != len(scopes):
        raise ValueError("Invalid assistant scopes")
    entries, coverage = _validate_bundle(bundle, credentials)
    result = AssistantSync()
    for scope in sorted(requested):
        try:
            result.results[scope] = (_receive(entries, coverage.get("receive")) if scope == RECEIVE
                else _pickup(entries, coverage.get("pickup"), bundle.get("ssr")))
        except ProviderError as error:
            # Preserve exactly one internally controlled not-observed outcome;
            # unknown/error text and all other schema failures stay sanitized.
            if (scope == RECEIVE and error.kind == "upstream_error"
                    and error.message == "拼多多收件页面本轮未返回记录，已保留旧数据。"):
                result.errors[scope] = error
            else:
                result.errors[scope] = _error(scope)
    refresh = bundle.get("session_refresh")
    if isinstance(refresh, dict) and PICKUP in result.results:
        if refresh.get("status") == "saved":
            result.results[PICKUP].warnings.append("本轮官方会话已自动加密续存。")
        elif refresh.get("status") == "failed":
            result.results[PICKUP].warnings.append("本轮清单已取得，但会话续存失败，原有授权仍保留。")
    return result


class PinduoduoAssistantProvider(PinduoduoProvider):
    def query_assistant_waybill(self, credentials, tracking_number, carrier_ref=""):
        account_id, generation = _binding(credentials)
        _require(bool(re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{5,63}", tracking_number))
                 and (not carrier_ref or bool(re.fullmatch(r"[0-9]{1,16}", carrier_ref))))
        data = self._rpc("POST", f"/v1/accounts/{quote(account_id, safe='')}/assistant-waybill",
                         {"generation": generation, "tracking_number": tracking_number, "carrier_ref": carrier_ref})
        returned_ref = _text(data, "carrier_ref", 16)
        _require(data.get("tracking_number") == tracking_number and bool(re.fullmatch(r"[0-9]{1,16}", returned_ref))
                 and (not carrier_ref or returned_ref == carrier_ref))
        events = [{"time": _text(event, "time", 32), "text": _text(event, "text", 1800)}
                  for event in _rows(data.get("events"))]
        alias = _text(data, "alias", 25)
        _require(bool(alias or events) and not re.search(r"[0-9]{7}", alias))
        return {"events": events, "alias": alias, "carrier_ref": returned_ref}

    def _assistant_rpc(self, account_id: str, generation: int) -> dict:
        """Fixed assistant route; legacy sync/auth RPC behavior is unchanged."""
        _binding({"account_id": account_id, "generation": generation})
        if not self.browser_url or self.key_file is None:
            raise ProviderError("unavailable", "尚未配置拼多多私网浏览器服务；已保留上次记录。")
        try:
            key = self.key_file.read_bytes()
            if len(key) != 32:
                raise ValueError
        except (OSError, ValueError):
            raise ProviderError("unavailable", "拼多多浏览器控制密钥不可用；无需重新手机登录。") from None
        try:
            request = self._client.build_request("POST", self.browser_url +
                f"/v1/accounts/{quote(account_id, safe='')}/assistant-sync", json={"generation": generation},
                headers={"X-Parcel-Browser-Key": key.hex(), "Accept": "application/json"}, timeout=_TIMEOUT)
            for name in ("origin", "cookie", "authorization", "proxy-authorization"):
                request.headers.pop(name, None)
            response = self._client.send(request, stream=True, follow_redirects=False, auth=None)
            try:
                if response.status_code == 429:
                    raise ProviderError("rate_limited", "拼多多查询过于频繁，已暂停重试并保留上次记录。")
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > _MAX_RESPONSE:
                        raise _error()
                    chunks.append(chunk)
                if not response.headers.get("content-type", "").lower().startswith("application/json"):
                    raise _error()
                try:
                    payload = json.loads(b"".join(chunks))
                except (ValueError, UnicodeError):
                    raise _error() from None
                if not isinstance(payload, dict):
                    raise _error()
                if response.status_code != 200:
                    kind = payload.get("kind")
                    kind = kind if isinstance(kind, str) else ""
                    if kind == "terms_required":
                        raise ProviderError("verification_required", "拼多多官方要求本人确认服务条款，请在官方入口处理；已有记录保留。")
                    if kind == "auth_expired":
                        raise ProviderError("auth_expired", "拼多多查询需要重新登录，已有记录保留。")
                    if kind in {"expired", "stale_generation", "state_error"} or response.status_code == 410:
                        raise ProviderError("unavailable", "拼多多查询服务无法读取当前授权版本，已有记录保留。")
                    if kind == "verification_required":
                        raise ProviderError("verification_required", "拼多多要求本人完成安全验证，请在官方入口处理；已有记录保留。")
                    if kind == "rate_limited":
                        raise ProviderError("rate_limited", "拼多多查询过于频繁，已暂停重试并保留上次记录。")
                    if kind == "schema":
                        raise _error()
                    if kind == "unauthorized":
                        raise ProviderError("unavailable", "拼多多浏览器控制授权失败，请检查私网服务密钥；无需重新手机登录。")
                    if kind in {"busy", "unavailable"}:
                        raise ProviderError("unavailable", "拼多多查询服务正在使用或暂不可用，稍后重试；已有记录保留。")
                    if kind == "incomplete":
                        raise ProviderError("upstream_error", "拼多多本轮查询尚未完成，已保留上次记录，稍后重试。")
                    raise ProviderError("upstream_error", "拼多多私网查询暂未成功，已保留上次记录。")
                return payload
            finally:
                response.close()
        except httpx.HTTPError:
            raise ProviderError("network_error", "拼多多私网查询连接失败，已保留上次记录，稍后重试。") from None

    def sync_assistant(self, credentials: dict[str, Any], *, scopes: Any) -> AssistantSync:
        account_id, generation = _binding(credentials)
        # Validate local scope selection before making any private RPC call.
        if not isinstance(scopes, (tuple, list, set, frozenset)) or not scopes or len(scopes) > 2:
            raise ValueError("Explicit assistant scopes are required")
        if not frozenset(scopes) <= SCOPES or len(frozenset(scopes)) != len(scopes):
            raise ValueError("Invalid assistant scopes")
        bundle = self._assistant_rpc(account_id, generation)
        return parse_assistant_bundle(bundle, credentials, scopes=scopes)
