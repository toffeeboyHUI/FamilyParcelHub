"""Private Cainiao MTOP adapter, based on pickup-assistant's public protocol.

Package-list and PID-trace shapes have been checked with owner-authorized
sessions. Strict shape and pagination checks fail closed instead of erasing parcels.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import unquote, urljoin, urlparse

import httpx

from .base import Parcel, ProviderError, SyncResult, keep_web_cookie_scope, load_web_cookies, snapshot_web_cookies
from .pinduoduo import transport_event_status, transport_stage

APP_KEY = "12574478"
HOST = "https://h5api.m.taobao.com"
LOGIN_REFERER = "https://login.taobao.com/member/login.jhtml"
QR_GENERATE = "https://login.taobao.com/havanaone/loginLegacy/qrCode/generate.do"
QR_QUERY = "https://login.taobao.com/havanaone/loginLegacy/qrCode/query.do"
COUNT = "mtop.cainiao.lpc.packageservice.user.package.count.query"
PDS_LIST = "mtop.cainiao.lpc.packageservice.queryPdsPackageDataList"
RELATIONS = "mtop.cainiao.guoguouser.br.relation.list"
DYNLIST = "mtop.cainiao.lpc.packageservice.querypackagedynlist"
PID_TRACE = "mtop.cainiao.logisticsdetail.packages.pid.orderCode.mailNo.get"
ALL_TRACE = "mtop.taobao.logisticstracedetailservice.queryalltrace"
UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36")
_TOKEN_ERRORS = ("TOKEN_EMPTY", "TOKEN_EXPIRED", "TOKEN_EXOIRED")
_CODE_PLACEHOLDERS = {"", "needsms", "need_sms", "-1", "0", "null", "none", "true", "false",
                      "unknown", "undefined", "--", "暂无", "无", "待获取"}
_FIRST_PARTY = ("taobao.com", "tmall.com", "alipay.com", "cainiao.com")


def _text(obj: dict[str, Any] | None, *keys: str) -> str:
    if not isinstance(obj, dict):
        return ""
    normalized = {str(k).replace("_", "").lower(): v for k, v in obj.items()}
    for key in keys:
        value = normalized.get(key.replace("_", "").lower())
        # Booleans in timestamp/code fields are placeholders, never real data.
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (str, int, float)):
            value = str(value).strip()
            if value and value.lower() not in {"null", "none"}:
                return value
    return ""


def _object(obj: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        value = obj.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                decoded = json.loads(value)
            except ValueError:
                continue
            if isinstance(decoded, dict):
                return decoded
    return {}


def _true(value: Any) -> bool:
    return value is True or value == 1 or (isinstance(value, str) and value.lower() == "true")


def _date(value: str) -> str:
    return value if re.search(r"20\d{2}[-/.年]\d{1,2}", value) else ""


def carrier_event_status(event: Any, status_code: str = "", has_station: bool = False) -> str:
    """Retain CN's carrier-pickup meaning for an unqualified TRANSPORT node."""
    if (isinstance(event, dict) and event.get("state_scope") != "unmatched_lifecycle"
            and isinstance(status_code, str) and status_code.strip().upper() == "TRANSPORT" and not has_station):
        return transport_event_status({**event, "state_scope": "courier_collection"})
    return transport_event_status(event)


def _carrier_event(event: dict[str, Any], status_code: str, has_station: bool) -> dict[str, Any]:
    if (carrier_event_status(event, status_code, has_station) == "in_transit"
            and transport_event_status(event) == "collected"):
        return {**event, "state_scope": "courier_collection"}
    return event


def _pickup_code(value: str) -> str:
    if (value.lower() in _CODE_PLACEHOLDERS or len(value) > 128
            or re.search(r"[\x00-\x1f\x7f]|https?://", value, re.I)):
        return ""
    return value


def _station_code(station: dict, features: tuple[dict, ...]) -> str:
    primary = _pickup_code(_text(station, "authCode"))
    if primary:
        return primary
    candidates = {_pickup_code(_text(station, key)) for key in ("showPickupCode", "pickUpCode")}
    candidates.update(_pickup_code(_text(feature, "stationOrderPickUpCode")) for feature in features)
    candidates.discard("")
    # Keep a unique explicit code from the same package. Two alternate codes
    # do not establish which to use, even when the main field is unavailable.
    return next(iter(candidates)) if len(candidates) == 1 else ""


def parse_parcel(raw: dict[str, Any], relations: dict[str, str] | None = None) -> tuple[Parcel, list[str]]:
    """Parse only supported evidence; a station signature is not a pickup."""
    station = _object(raw, "packageStation", "package_station", "station", "pkgStation")
    # Real PDS responses expose feature as serialized JSON and additional
    # relationship information in featureObj.  Keep both representations.
    feature_object = _object(raw, "featureObj", "feature_obj")
    feature_text = _object(raw, "feature")
    feature = {**feature_object, **feature_text}
    source_id = _text(raw, "packageId", "id")
    number = _text(raw, "mailNo")
    if not source_id and not number:
        raise ProviderError("upstream_error", "菜鸟包裹缺少包裹 ID 和运单号，已停止此次同步。")
    source_id = source_id or number
    code = _station_code(station, (feature_object, feature_text) if station else ())

    status_code = _text(raw, "logisticsStatus", "packageStatus").upper()
    description = _text(raw, "logisticsStatusDesc", "packageStatusDesc")
    detail = _text(raw, "lastLogisticDetail")
    station_id = _text(station, "stationId", "id")
    station_name = _text(station, "stationName", "name")
    has_station = bool(station_id or station_name)
    signed_date = _date(_text(raw, "signedDate", "signTime"))
    combined = description + " " + detail
    text_state = carrier_event_status({"text": combined}, status_code, has_station)
    station_pickup_text = (has_station and "已取件" in combined
                           and text_state == "collected")
    native_pickup = (
        _true(raw.get("isCollected")) or _true(raw.get("isPickedUp"))
        or _true(station.get("isPickedUp"))
    )
    explicit_collected = native_pickup or station_pickup_text or text_state == "collected"
    proxy = (status_code == "AGENT_SIGN" or _true(raw.get("isAgentSign"))
             or text_state == "pending")
    warnings: list[str] = []
    if status_code in {"CANCEL", "CANCELED", "REJECT", "RETURN", "LOST", "EXCEPTION", "FAILED"} or text_state == "exception":
        status = "exception"
    elif explicit_collected:
        status = "collected"
    elif proxy:
        status = "pending"
    elif text_state == "in_transit":
        status = "in_transit"
    elif combined.strip() and transport_event_status({"text": combined, "status": "SIGNED"}) == "unknown":
        # Negation and business completion cannot be promoted by an aggregate
        # SIGN flag. An actual pickup instruction was already handled above.
        status = "unknown"
    elif code or (has_station and status_code not in {"SIGN", "SIGNED", "DELIVERED"}):
        status = "pending"
    elif has_station and (status_code in {"SIGN", "SIGNED", "DELIVERED"} or _true(raw.get("isSigned"))):
        # The transport carrier may mark SIGN when handing a parcel to a station.
        status = "unknown"
        warnings.append("存在驿站签收包裹，平台未给出明确取走证据；请在菜鸟核对。")
    elif status_code in {"SIGN", "SIGNED", "DELIVERED"} or signed_date or _true(raw.get("isSigned")):
        status = "collected"
    elif status_code or description:
        status = "in_transit"
    else:
        status = "unknown"
    sentinel = _text(station, "authCode").lower() in {"needsms", "need_sms"}
    if sentinel and not code:
        warnings.append("部分取件码需要在菜鸟完成验证；系统未将 NEEDSMS 当作取件码。")
        # NEEDSMS is a visibility restriction, not proof that the parcel is
        # currently waiting. A historical locker SIGN must stay unknown unless
        # another field supplies actual pending/collection evidence.

    phone = _text(raw, "receiverTel", "receiverPhone")
    encrypted_phone = _text(raw, "encryReceiverTel")
    owner = ((relations or {}).get(phone) or (relations or {}).get(encrypted_phone)
             or _text(raw, "userRemark") or _text(feature, "bindingRemark") or _text(raw, "receiverName"))
    items = raw.get("packageItem", raw.get("package_item", []))
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else {}
    title = (_text(feature, "recommendPackageTitle") or _text(item, "itemTitle", "composeImageTitle")
             or _text(feature, "waybillItemName") or _text(raw, "pkgSourceDesc"))
    events: list[dict[str, Any]] = []
    for key in ("detailList", "traceList", "transitList"):
        if isinstance(raw.get(key), list):
            for entry in raw[key]:
                if isinstance(entry, dict):
                    message = _text(entry, "desc", "context", "status", "content", "description")
                    timestamp = _text(entry, "time", "timeStr", "occurTimeStr", "ocurrTimeStr")
                    if message:
                        events.append(_carrier_event({"time": timestamp, "description": message}, status_code, has_station))
            break
    if detail:
        # gmtModified is the package record's edit time, not necessarily when
        # this logistics event happened. A summary without its own logistics
        # timestamp must stay undated instead of borrowing a metadata date.
        events.append(_carrier_event({"time": _text(raw, "lastLogisticTime", "logisticsGmtModified"), "description": detail}, status_code, has_station))
    return Parcel(
        source_id=source_id, tracking_number=number, carrier=_text(raw, "partnerName"), status=status,
        owner=owner, phone=phone, title=title, pickup_code=code if status != "collected" else "",
        location=station_name or _text(station, "guiAddrR", "stationDeliveryAddress", "boxTypeName"),
        updated_at=_text(raw, "lastLogisticTime", "logisticsGmtModified", "arrivalTime"),
        # signedDate is a carrier signature date, not an established personal
        # pickup clock. The native current pickup boolean has its own basis.
        collected_at=signed_date if status == "collected" and not native_pickup else "", status_raw=status_code or description,
        completion_basis="native_pickup" if status == "collected" and native_pickup else "",
        events=events,
    ), warnings


@dataclass
class _Challenge:
    client: httpx.Client
    t: str
    ck: str
    created: float
    status: str = "pending"
    credentials: dict[str, Any] | None = None
    account_identity: dict[str, str] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


class CainiaoProvider:
    def __init__(self, *, transport: httpx.BaseTransport | None = None,
                 now: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep):
        self._transport = transport
        self._now = now
        self._sleep = sleep
        self._challenges: dict[str, _Challenge] = {}
        self._lock = threading.Lock()

    def _client(self, credentials: dict[str, Any] | None = None) -> httpx.Client:
        client = httpx.Client(timeout=httpx.Timeout(25.0, connect=12.0), verify=True,
                              follow_redirects=False, transport=self._transport,
                              headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
        if credentials is not None:
            cookies = credentials.get("cookies")
            if not isinstance(cookies, dict) or not cookies:
                client.close()
                raise ProviderError("auth_expired", "请扫码登录菜鸟，或导入您自己的有效 Cookie。")
            raw_jar = credentials.get("cookie_jar")
            if isinstance(raw_jar, list):
                client.cookies.update(load_web_cookies(raw_jar, self._allowed_host))
            else:
                for name, value in cookies.items():
                    if isinstance(name, str) and isinstance(value, str) and name and value:
                        client.cookies.set(name, value, domain=".taobao.com", path="/")
        keep_web_cookie_scope(client)
        return client

    @staticmethod
    def _allowed_host(host: str) -> bool:
        host = host.lower().rstrip(".")
        return any(host == d or host.endswith("." + d) for d in _FIRST_PARTY)

    @classmethod
    def _safe_url(cls, url: str) -> bool:
        p = urlparse(url)
        try:
            return p.scheme == "https" and cls._allowed_host(p.hostname or "") and p.port in (None, 443) and not p.username and not p.password
        except ValueError:
            return False

    @classmethod
    def _export(cls, client: httpx.Client) -> dict[str, Any]:
        jar = snapshot_web_cookies(client.cookies, cls._allowed_host)
        cookies = {c["name"]: c["value"] for c in jar if "taobao.com" in c["domain"]}
        return {"cookies": cookies, "cookie_jar": jar}

    @staticmethod
    def _token(client: httpx.Client) -> str:
        # Ask the cookie jar which token actually applies to the MTOP host/path.
        # A host-only login.taobao.com token must not override h5api's token.
        request = httpx.Request("GET", HOST + "/h5/")
        client.cookies.set_cookie_header(request)
        for part in request.headers.get("cookie", "").split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name == "_m_h5_tk":
                return value.split("_", 1)[0]
        return ""

    def _request(self, client: httpx.Client, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise ProviderError("network_error", "连接菜鸟服务失败，已保留上次同步结果。") from exc
        if response.status_code == 429:
            raise ProviderError("rate_limited", "菜鸟请求过于频繁，请稍后同步。")
        if response.status_code in (401, 403):
            raise ProviderError("verification_required", "菜鸟登录需要重新验证，请重新扫码。")
        if response.status_code >= 400:
            raise ProviderError("upstream_error", "菜鸟服务返回错误，已保留上次同步结果。")
        return response

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except (ValueError, UnicodeError) as exc:
            raise ProviderError("verification_required", "菜鸟返回了验证页面或非 JSON 内容，请重新登录验证。") from exc
        if not isinstance(body, dict):
            raise ProviderError("upstream_error", "菜鸟返回的数据格式不符合预期。")
        return body

    def _mtop(self, client: httpx.Client, api: str, data: dict[str, Any]) -> dict[str, Any]:
        encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        for attempt in range(4):
            stamp = str(int(self._now() * 1000))
            signature = hashlib.md5(f"{self._token(client)}&{stamp}&{APP_KEY}&{encoded}".encode()).hexdigest()
            params = {"jsv": "2.7.4", "appKey": APP_KEY, "t": stamp, "sign": signature,
                      "api": api, "v": "1.0", "type": "originaljson", "dataType": "json", "data": encoded}
            response = self._request(client, "GET", f"{HOST}/h5/{api.lower()}/1.0/", params=params,
                                     headers={"Referer": "https://h5.m.taobao.com/", "Accept": "application/json"})
            body = self._json(response)
            ret = body.get("ret")
            if not isinstance(ret, list) or not ret or not all(isinstance(v, str) for v in ret):
                raise ProviderError("upstream_error", "菜鸟响应缺少有效状态码，已停止同步。")
            result = " ".join(ret).upper()
            if any(v.upper().startswith("SUCCESS") for v in ret):
                if not isinstance(body.get("data"), dict):
                    raise ProviderError("upstream_error", "菜鸟成功响应缺少数据，已停止同步。")
                # Remember only a successful official MTOP round. A later
                # failed response must not replace this trusted renewal.
                client._verified_cainiao_credentials = self._export(client)
                return body["data"]
            if any(marker in result for marker in _TOKEN_ERRORS):
                if attempt < 3:
                    self._sleep(0.5)
                    continue
                raise ProviderError("auth_expired", "菜鸟会话令牌无法刷新，请重新扫码登录。")
            if "SESSION" in result or "LOGIN" in result or "USER_VALIDATE" in result:
                raise ProviderError("auth_expired", "菜鸟登录已失效，请重新扫码登录。")
            if "TRAFFIC_LIMIT" in result or "RATE_LIMIT" in result:
                raise ProviderError("rate_limited", "菜鸟限制了查询频率，请稍后同步。")
            if any(v in result for v in ("ILLEGAL_ACCESS", "VALIDATE", "RGV587", "PUNISH", "CREEP")):
                raise ProviderError("verification_required", "菜鸟要求安全验证，请在官方应用验证后重新登录。")
            raise ProviderError("upstream_error", "菜鸟接口未成功返回，已保留上次同步结果。")
        raise ProviderError("upstream_error", "菜鸟同步未完成。")

    def _prune(self) -> None:
        with self._lock:
            stale = [key for key, value in self._challenges.items() if self._now() - value.created > 300]
            for key in stale:
                self._challenges.pop(key).client.close()

    def start_qr(self) -> dict[str, Any]:
        self._prune()
        with self._lock:
            if len(self._challenges) >= 32:
                raise ProviderError("rate_limited", "当前登录二维码较多，请稍后重试。")
        client = self._client()
        try:
            response = self._request(client, "GET", QR_GENERATE,
                                     params={"bizEntrance": "taobao_h5", "bizName": "taobao"},
                                     headers={"Referer": LOGIN_REFERER, "Accept": "application/json"})
            body = self._json(response)
            data = _object(_object(body, "content"), "data")
            ck, content, stamp = _text(data, "ck"), _text(data, "codeContent"), _text(data, "t")
            if not ck or not content or not stamp:
                raise ProviderError("verification_required", "淘宝未生成有效登录二维码，请稍后重试或使用 Cookie 导入。")
            challenge_id = secrets.token_urlsafe(24)
            with self._lock:
                self._challenges[challenge_id] = _Challenge(client, stamp, ck, self._now())
            return {"challenge_id": challenge_id, "qr_content": content, "status": "pending", "expires_in": 300}
        except Exception:
            client.close()
            raise

    def _complete_login(self, client: httpx.Client, data: dict[str, Any]) -> None:
        urls: list[str] = []
        for key in ("asyncUrls", "miniLogouts", "miniVsts", "redirectUrl", "replaceUrl", "parentRedirectUrl", "iframeRedirectUrl"):
            value = data.get(key)
            values = value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value]
            for url in values:
                if isinstance(url, str) and self._safe_url(url) and url not in urls:
                    urls.append(url)
        for url in urls or [LOGIN_REFERER]:
            for _ in range(6):
                response = self._request(client, "GET", url, headers={"Referer": LOGIN_REFERER})
                if 300 <= response.status_code < 400:
                    location = response.headers.get("location")
                    target = urljoin(url, location or "")
                    if not location or not self._safe_url(target):
                        break
                    url = target
                else:
                    break

    @staticmethod
    def _login_identity(client: httpx.Client, *, observed_cookies: httpx.Cookies | None = None) -> dict[str, str]:
        """Identity from fresh QR cookies or this round's reissued cookies.

        unb is an account identifier, even when its digits resemble a phone.
        tracknick is only an alias. Neither proves any bound mobile number.
        The caller must first authenticate; normal sync supplies only observed
        response cookies rather than trusting imported identity-looking values.
        """
        identities, aliases = set(), set()
        cookies = client.cookies if observed_cookies is None else observed_cookies
        for cookie in cookies.jar:
            if (cookie.domain not in {"taobao.com", ".taobao.com", "login.taobao.com", ".login.taobao.com"}
                    or cookie.path != "/" or cookie.is_expired()):
                continue
            value = cookie.value
            if not isinstance(value, str):
                continue
            if cookie.name == "unb" and re.fullmatch(r"[1-9][0-9]{0,31}", value):
                identities.add(value)
            elif cookie.name == "tracknick" and 0 < len(value) <= 768:
                try:
                    decoded = unquote(value, encoding="utf-8", errors="strict")
                except UnicodeDecodeError:
                    continue
                if not decoded.isprintable():
                    continue
                alias = decoded.strip()
                if 0 < len(alias) <= 120 and alias.isprintable() and not any(char in alias for char in "<>"):
                    aliases.add(alias)
        # Conflicting first-party account IDs cannot safely identify one user.
        conflict = len(identities) > 1
        return {"provider_account_id": next(iter(identities)) if len(identities) == 1 else "",
                "alias": next(iter(aliases)) if len(aliases) == 1 and not conflict else "",
                "phone_verified_full": "", "phone_masked": "", "evidence": "authenticated_session"}

    def poll_qr(self, challenge_id: str) -> dict[str, Any]:
        self._prune()
        with self._lock:
            challenge = self._challenges.get(challenge_id)
        if challenge is None:
            return {"status": "expired", "message": "二维码已过期，请重新生成。"}
        with challenge.lock:
            if challenge.status == "confirmed":
                return {"status": "confirmed", "credentials": challenge.credentials,
                        "account_identity": dict(challenge.account_identity), "message": "菜鸟登录成功。"}
            if challenge.status == "expired":
                return {"status": "expired", "message": "二维码已过期或登录已取消。"}
            response = self._request(challenge.client, "POST", QR_QUERY,
                                     params={"bizEntrance": "taobao_h5", "bizName": "taobao"},
                                     data={"t": challenge.t, "ck": challenge.ck, "ua": "", "navlanguage": "zh-CN",
                                           "navUserAgent": UA, "navPlatform": "Linux armv8l"},
                                     headers={"Referer": LOGIN_REFERER, "Accept": "application/json"})
            body = self._json(response)
            data = _object(_object(body, "content"), "data")
            raw_status = _text(data, "qrCodeStatus").upper()
            if raw_status == "CONFIRMED":
                try:
                    self._complete_login(challenge.client, data)
                    self._mtop(challenge.client, COUNT, {"appName": "GUOGUO"})
                except ProviderError as exc:
                    if exc.kind in {"auth_expired", "verification_required"}:
                        return {"status": "verification_required", "message": "扫码确认后会话仍需验证，请在淘宝完成验证或重新扫码。"}
                    raise
                challenge.credentials = self._export(challenge.client)
                challenge.account_identity = self._login_identity(challenge.client)
                challenge.status = "confirmed"
                return {"status": "confirmed", "credentials": challenge.credentials,
                        "account_identity": dict(challenge.account_identity), "message": "菜鸟登录成功。"}
            if raw_status in {"EXPIRED", "CANCELED", "CANCELLED"}:
                challenge.status = "expired"
                challenge.client.close()
                return {"status": "expired", "message": "二维码已过期或登录已取消。"}
            if raw_status in {"SCANED", "SCANNED"}:
                return {"status": "scanned", "message": "已扫码，请在淘宝确认登录。"}
            if raw_status == "NEW":
                return {"status": "pending", "message": "请使用手机淘宝扫码并确认。"}
            return {"status": "verification_required", "message": "登录状态不符合预期，请在淘宝验证后重新扫码。"}

    @staticmethod
    def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
        if isinstance(value, bool) or not re.fullmatch(r"\d+", str(value)) or int(value) < minimum:
            raise ProviderError("pagination", f"菜鸟分页字段 {label} 无效，已停止同步。")
        return int(value)

    def _packages(self, client: httpx.Client) -> list[dict[str, Any]]:
        packages: list[dict[str, Any]] = []
        identifiers: set[str] = set()
        expected_pages: int | None = None
        expected_count: int | None = None
        for page in range(1, 21):
            data = self._mtop(client, PDS_LIST, {"pageSize": 50, "currentPage": page, "needTemporality": False,
                                                "needDynInfo": "{'needFindTemporality':true,'needAppointment':true}"})
            inner = data.get("data", data)
            if not isinstance(inner, dict) or not isinstance(inner.get("packages"), list):
                raise ProviderError("upstream_error", "菜鸟响应缺少包裹列表，已停止同步，避免误清空记录。")
            current = self._integer(inner.get("currentPage"), "currentPage", minimum=1)
            pages = self._integer(inner.get("totalPage"), "totalPage")
            if current != page or pages > 20 or (pages == 0 and inner["packages"]):
                raise ProviderError("pagination", "菜鸟分页不完整或超出安全上限，请稍后重试。")
            if expected_pages is not None and pages != expected_pages:
                raise ProviderError("pagination", "菜鸟包裹分页在同步中发生变化，请重新同步。")
            expected_pages = pages
            if "totalCount" in inner:
                total_count = self._integer(inner["totalCount"], "totalCount")
                if expected_count is not None and total_count != expected_count:
                    raise ProviderError("pagination", "菜鸟包裹数量在同步中发生变化，请重新同步。")
                expected_count = total_count
            batch = inner["packages"]
            if not batch and (page < pages or (page > 1 and page <= pages)):
                raise ProviderError("pagination", "菜鸟分页返回了空缺页面，已保留上次同步结果。")
            for raw in batch:
                if not isinstance(raw, dict):
                    raise ProviderError("upstream_error", "菜鸟包裹记录格式无效，已停止同步。")
                identity = _text(raw, "packageId", "id") or _text(raw, "mailNo")
                if not identity:
                    raise ProviderError("upstream_error", "菜鸟返回无法识别的包裹记录，已停止同步。")
                if identity in identifiers:
                    raise ProviderError("pagination", "菜鸟分页返回了重复记录，请重新同步以免遗漏包裹。")
                identifiers.add(identity)
                packages.append(raw)
            if page >= pages:
                if expected_count is not None and len(packages) != expected_count:
                    raise ProviderError("pagination", "菜鸟包裹数量与分页总数不一致，已停止同步。")
                return packages
            self._sleep(0.3)
        raise ProviderError("pagination", "菜鸟包裹分页未完成，已停止同步。")

    @staticmethod
    def _array(data: dict[str, Any]) -> list[dict[str, Any]]:
        for key in ("result", "list", "data"):
            value = data.get(key)
            if isinstance(value, list) and all(isinstance(v, dict) for v in value):
                return value
            if isinstance(value, dict):
                for subkey in ("result", "list"):
                    nested = value.get(subkey)
                    if isinstance(nested, list) and all(isinstance(v, dict) for v in nested):
                        return nested
        raise ProviderError("upstream_error", "菜鸟补充数据结构不符合预期。")

    @staticmethod
    def _trace_events(data: dict[str, Any], tracking_number: str) -> list[dict[str, str]]:
        """Parse the documented PID envelope or the flat TRACE envelope.

        These physical events supplement one existing parcel. The shared state
        resolver retains station receipt versus recipient-pickup distinctions;
        a missing/malformed list must not erase older events.
        """
        def check_business_result(value: dict[str, Any]) -> None:
            if "success" in value and not _true(value["success"]):
                raise ProviderError("upstream_error", "菜鸟未成功返回轨迹，已保留原有轨迹。")

        check_business_result(data)
        package = data
        if "result" in data:
            result = data["result"]
            if not isinstance(result, list) or len(result) > 20 or any(not isinstance(v, dict) for v in result):
                raise ProviderError("schema", "菜鸟轨迹包裹结构不符合预期，已保留原有轨迹。")
            if not result:
                return []
            if len(result) > 1:
                # Related-account coverage can return the very same trace
                # twice. Accept only exact, nonempty normalized duplicates
                # for this explicit complete waybill. Never concatenate
                # differing histories or choose an arbitrary first package.
                if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{4,79}", tracking_number)
                        or any(_text(item, "mailNo").upper() != tracking_number.upper() for item in result)):
                    raise ProviderError("schema", "菜鸟返回多组未能唯一核对的轨迹，已保留原有轨迹。")
                batches = [CainiaoProvider._trace_events({"result": [item]}, tracking_number) for item in result]
                canonical = lambda batch: sorted(json.dumps(e, ensure_ascii=False, sort_keys=True) for e in batch)
                if not batches[0] or any(canonical(batch) != canonical(batches[0]) for batch in batches[1:]):
                    raise ProviderError("schema", "菜鸟返回多组不一致的轨迹，已保留原有轨迹。")
                return batches[0]
            package = result[0]
        check_business_result(package)
        raw_number = package.get("mailNo")
        if raw_number is not None and (isinstance(raw_number, bool) or not isinstance(raw_number, (str, int))):
            raise ProviderError("schema", "菜鸟轨迹运单字段结构无效，已保留原有轨迹。")
        actual = _text(package, "mailNo")
        if actual and actual.upper() != tracking_number.upper():
            raise ProviderError("schema", "菜鸟返回的轨迹与所选包裹不一致，已保留原有轨迹。")
        nodes = None
        for key in ("detailList", "traceList", "transitList"):
            if key in package:
                nodes = package[key]
                break
        if not isinstance(nodes, list) or len(nodes) > 2000:
            raise ProviderError("schema", "菜鸟响应缺少有效轨迹列表或超出安全上限，已保留原有轨迹。")
        events: list[dict[str, str]] = []
        seen: set[tuple] = set()
        for node in nodes:
            if not isinstance(node, dict):
                raise ProviderError("schema", "菜鸟轨迹节点结构无效，已保留原有轨迹。")
            node_number = node.get("mailNo")
            if node_number is not None and (
                    isinstance(node_number, bool) or not isinstance(node_number, (str, int))
                    or _text(node, "mailNo").upper() != tracking_number.upper()):
                raise ProviderError("schema", "菜鸟轨迹节点与所选运单不一致，已保留原有轨迹。")
            # standerdDesc and ocurrTimeStr are real upstream spellings.
            timestamp = _text(node, "time", "timeStr", "ocurrTimeStr", "occurTimeStr", "gmtCreate", "statusTime")
            text = ""
            for key in ("standerdDesc", "standardDesc", "desc", "content", "statusDesc", "action"):
                value = node.get(key)
                if isinstance(value, str) and value.strip() and value.strip().lower() not in {"null", "none"}:
                    text = value.strip()
                    break
            if not timestamp or not text or len(timestamp) > 120 or len(text) > 4000:
                raise ProviderError("schema", "菜鸟轨迹缺少有效时间或描述，已保留原有轨迹。")
            # The carrier's short source label is separate from its detailed
            # text. SIGN/已签收 can describe station delivery awaiting pickup.
            event = _carrier_event({"time": timestamp, "text": text, **transport_stage(node)},
                                   _text(node, "status", "logisticsStatus"), False)
            identity = (timestamp, text, event.get("stage"), event.get("stage_origin"), event.get("state_scope"))
            if identity not in seen:
                seen.add(identity)
                # Preserve conflicting labels at the same instant for the
                # shared merger; response ordering cannot choose a winner.
                events.append(event)
        return events

    def query_trace(self, credentials: dict[str, Any], tracking_number: str,
                    order_code: str = "") -> dict[str, Any]:
        """Read one known parcel on demand; never called by periodic sync.

        Returns events [{time, text}], refreshed credentials, complete and
        warnings. ``complete`` means the returned list passed validation; an
        explicit successful empty list is incomplete and cannot clear history.
        Authentication, verification, network and rate-limit failures do not
        trigger another endpoint. A generic unavailable PID endpoint may fall
        back once to the fixed, read-only TRACE endpoint.
        """
        if not isinstance(tracking_number, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{2,127}", tracking_number):
            raise ProviderError("invalid_input", "请选择已有包裹的有效运单号后查询轨迹。")
        if not isinstance(order_code, str) or len(order_code) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in order_code):
            raise ProviderError("invalid_input", "菜鸟轨迹查询参数无效。")
        with self._client(credentials) as client:
            request_data = {"mailNo": tracking_number}
            if order_code:
                request_data["orderCode"] = order_code
            warnings: list[str] = []
            try:
                data = self._mtop(client, PID_TRACE, request_data)
            except ProviderError as exc:
                if exc.kind != "upstream_error":
                    raise
                self._sleep(0.3)
                data = self._mtop(client, ALL_TRACE, {
                    "mailNo": tracking_number, "actor": "RECEIVER",
                    "isShowAllDetail": True, "isShowExceptionDetail": True,
                    "isShowExpressMan": True, "isShowConsignDetail": True,
                    "isShowDeliveryProgress": True, "isShowStationProxyOrder": True,
                    "isShowServiceProvider": True, "isStandard": True,
                    "isUnique": True, "ignoreInvalidNode": True,
                })
                warnings.append("菜鸟主轨迹通道暂不可用，本次通过备用只读通道查询。")
            events = self._trace_events(data, tracking_number)
            if not events:
                warnings.append("菜鸟明确返回空轨迹列表，暂未提供完整轨迹；不能据此清空已有轨迹或判断已取走。")
            return {"events": events, "credentials": {**credentials, **self._export(client)},
                    "complete": bool(events), "warnings": warnings}

    def check_session(self, credentials: dict[str, Any]) -> dict[str, bool]:
        """Read one core parcel counter to distinguish a failed side endpoint."""
        try:
            with self._client(credentials) as client:
                counts = self._mtop(client, COUNT, {"appName": "GUOGUO"})
        except ProviderError as error:
            if error.kind == "auth_expired":
                return {"authenticated": False}
            raise
        if not counts:
            raise ProviderError("schema", "菜鸟登录检查响应缺少有效计数。")
        return {"authenticated": True}

    def sync(self, credentials: dict[str, Any]) -> SyncResult:
        with self._client(credentials) as client:
            try:
                # Imported identity-looking cookies are user input. A successful
                # MTOP request proves the session, not that arbitrary supplied unb
                # or tracknick values belong to it. Observe only identity cookies
                # genuinely reissued by existing HTTPS responses in this round.
                observed_identity = httpx.Cookies()
                def observe_identity(response: httpx.Response) -> None:
                    if (response.status_code != 200 or response.request.url.scheme != "https"
                            or not self._allowed_host(response.request.url.host)):
                        return
                    incoming = httpx.Cookies()
                    incoming.extract_cookies(response)
                    for cookie in incoming.jar:
                        if cookie.name in {"unb", "tracknick"}:
                            observed_identity.jar.set_cookie(cookie)
                client.event_hooks["response"].append(observe_identity)
                # Verify a session even for a legitimately empty package list.
                counts = self._mtop(client, COUNT, {"appName": "GUOGUO"})
                raw_packages = self._packages(client)
                if not raw_packages:
                    result_count = counts.get("result")
                    if not isinstance(result_count, bool) and re.fullmatch(r"\d+", str(result_count)) and int(result_count) > 0:
                        raise ProviderError("pagination", "菜鸟计数显示有包裹，但列表为空；已保留上次同步结果。")
                    for container in (counts, _object(counts, "result"), _object(counts, "data")):
                        for key in ("totalCount", "packageCount", "waitPickupCount", "unsignedCount"):
                            value = container.get(key)
                            if not isinstance(value, bool) and re.fullmatch(r"\d+", str(value)) and int(value) > 0:
                                raise ProviderError("pagination", "菜鸟计数显示有包裹，但列表为空；已保留上次同步结果。")
                warnings: list[str] = []
                relations: dict[str, str] = {}
                if raw_packages:
                    try:
                        for relation in self._array(self._mtop(client, RELATIONS, {})):
                            phone = _text(relation, "mobile", "relateMobile", "phone")
                            remark = _text(relation, "remark", "relateRemark", "alias")
                            if phone and remark:
                                relations[phone] = remark
                    except ProviderError as exc:
                        if exc.kind == "rate_limited":
                            raise
                        # COUNT and all package pages already authenticated.
                        # The optional relationship endpoint can require its
                        # own authorization even while parcel access works.
                        if exc.kind in {"auth_expired", "verification_required"}:
                            warnings.append("菜鸟亲友备注接口需要独立授权，本轮已更新包裹列表。")
                        else:
                            warnings.append("亲友备注暂未同步。本轮包裹列表已读取，亲友覆盖仍待逐件核对。")
                parcels: list[Parcel] = []
                for raw in raw_packages:
                    parcel, notes = parse_parcel(raw, relations)
                    parcels.append(parcel)
                    warnings.extend(notes)
                identity = self._login_identity(client, observed_cookies=observed_identity)
                return SyncResult(parcels=parcels, credentials=client._verified_cainiao_credentials,
                                  complete=True, warnings=list(dict.fromkeys(warnings)),
                                  account_identity=identity if identity["provider_account_id"] or identity["alias"] else None)
            except ProviderError as error:
                verified = getattr(client, "_verified_cainiao_credentials", None)
                if (error.kind not in {"auth_expired", "verification_required", "auth", "verification", "rate_limit", "rate_limited"}
                        and isinstance(verified, dict)):
                    error.credentials_update = {**credentials, **verified}
                raise
