"""Read-only Fengchao consumer API adapter, with explicit user SMS login.

This queries upstream online state. It does not read a phone's SMS inbox, open
cabinets, or modify parcels. Public protocol reference is documented separately.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .base import Parcel, ProviderError, SyncResult


_ORIGIN = "https://consumer.fcbox.com"
# Public operation/application code used by the referenced consumer protocol.
# This is not an account token; author-specific FC_USER_AUTH/FLAG are not used.
_OP_CODE = "30b2718363204beeae98b7d03a75c3a4"
_TIMEOUT = httpx.Timeout(20.0, connect=10.0, pool=10.0)
_PHONE = re.compile(r"1[3-9]\d{9}\Z")
_LOGIN_SUCCESS_CODE = "150100000"
_AUTHORIZATION_VALUE = re.compile(r"(?:Bearer )?[A-Za-z0-9._~+/-]+=*\Z", re.IGNORECASE)
_STAGES = {
    "/v1/account/secureCheckMobile": "获取登录校验参数",
    "/v1/account/secureSendCode": "发送登录验证码",
    "/v1/account/secureLoginByPhone": "提交登录验证码",
    "/post/mobilePick/queryWaitPick": "查询待取快递",
    "/post/express/pageQuery4App": "查询已取快递",
}


@dataclass
class FengchaoParcel(Parcel):
    # Whether the native response actually supplied its status label. An empty
    # pickStatusDesc falls back to 待取件 for display, never reset evidence.
    _locker_status_reported: bool = False


@dataclass
class _Challenge:
    phone: str
    device_id: str
    rsa_public_key: str
    client_ip: str
    request_code: str
    timestamp: str
    expires_at: float


class FengchaoProvider:
    """Synchronous provider. Reuse the instance between both login steps.

    An injected client is primarily intended for httpx.MockTransport fixtures.
    Production clients created here always verify TLS and have bounded timeouts.
    """

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        page_size: int = 50,
        max_pages: int = 20,
        challenge_ttl: int = 600,
    ):
        if not 1 <= page_size <= 100 or not 1 <= max_pages <= 100:
            raise ValueError("Invalid Fengchao pagination limits")
        self._client = client or httpx.Client(
            timeout=_TIMEOUT, verify=True, follow_redirects=False
        )
        self._owns_client = client is None
        self.page_size = page_size
        self.max_pages = max_pages
        self.challenge_ttl = challenge_ttl
        self._challenges: dict[str, _Challenge] = {}
        self._challenge_lock = threading.Lock()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    @staticmethod
    def _headers(device_id: str, authorization: str = "") -> dict[str, str]:
        # Compatibility fields describe this adapter, never the upstream author.
        headers = {
            "Accept": "application/json",
            "User-Agent": (
                "channel=FamilyParcelHub,os=15,deviceType=FamilyParcelHub,"
                "platform=Android,versionCode=6007000,versionName=6.7.0,"
                f"deviceId={device_id},timestamp={int(time.time() * 1000)}"
            ),
        }
        if authorization:
            headers["Authorization"] = authorization
        return headers

    @staticmethod
    def _failure_kind(payload: dict[str, Any], status: int = 200) -> str:
        # Do not include arbitrary upstream text in errors: it can contain PII.
        values = [payload.get(k, "") for k in ("message", "msg", "error", "code")]
        detail = " ".join(str(v) for v in values).lower()
        data = payload.get("data")
        if isinstance(data, dict):
            detail += " " + " ".join(str(data.get(k, "")) for k in ("message", "msg", "code"))
        if status == 429 or any(word in detail for word in (
            "过于频繁", "频繁请求", "请求频繁", "请求限流", "操作太频繁",
            "操作频繁", "访问频繁", "请求频率过高", "too many requests", "rate limit",
        )):
            return "rate_limited"
        if any(word in detail for word in ("验证码", "滑块", "验证操作", "人机", "captcha", "slider", "verifycode")):
            return "verification_required"
        if status == 401 or any(word in detail for word in (
            "未登录", "登录失效", "登录过期", "重新登录", "登录已过期", "授权失效",
            "token expired", "invalid token", "unauthorized", "not login", "token失效", "token过期",
        )):
            return "auth_expired"
        return "upstream_error"

    @staticmethod
    def _raise_failure(kind: str, *, stage: str = "", code: Any = None) -> None:
        messages = {
            "auth_expired": "丰巢登录已失效，请重新验证登录；之前的快递记录已保留。",
            "verification_required": "丰巢要求验证码或人工安全验证，请完成验证后重试。",
            "rate_limited": "丰巢请求过于频繁，请稍后重试；之前的快递记录已保留。",
            "upstream_error": "丰巢接口返回异常，未将本次结果视为没有快递；请稍后重试。",
        }
        message = messages[kind]
        if stage:
            # Only a bounded numeric business code is safe to expose; never
            # reflect arbitrary upstream text, login params or response bodies.
            code_text = str(code) if code is not None else ""
            suffix = f"（平台代码 {code_text}）" if re.fullmatch(r"\d{1,12}", code_text) else ""
            message = f"丰巢{stage}未完成{suffix}：" + message.removeprefix("丰巢")
        raise ProviderError(kind, message)

    def _request(
        self, method: str, path: str, *, device_id: str,
        authorization: str = "", params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        session_credentials: dict[str, Any] | None = None,
    ) -> tuple[httpx.Response, dict[str, Any]]:
        stage = _STAGES.get(path, "在线请求")
        try:
            request = self._client.build_request(
                method, _ORIGIN + path, headers=self._headers(device_id, authorization),
                params=params, data=data, timeout=_TIMEOUT,
            )
            # The protocol uses explicit per-account Authorization, not a shared
            # browser session. Never leak a previous account's Set-Cookie to the
            # next account when this provider/client is reused by the scheduler.
            request.headers.pop("cookie", None)
            response = self._client.send(request, follow_redirects=False)
        except (httpx.HTTPError, OSError):
            raise ProviderError("network_error", f"丰巢{stage}连接失败，请稍后重试；之前的记录已保留。") from None
        # The official consumer 6.47.0 bundled request adapter persists a new
        # Authorization response header on HTTP 200. This is passive rotation,
        # not a refresh grant or a promise of any session lifetime. Keep it in
        # this sync's local dictionary, even if later JSON/pagination fails.
        if session_credentials is not None:
            rotated = self._rotated_authorization(response)
            if rotated:
                session_credentials["authorization"] = rotated
        # HTTP rate limiting is conclusive even when a gateway returns HTML or
        # no body. Do not misclassify it as malformed parcel JSON or auth expiry.
        if response.status_code == 429:
            self._raise_failure("rate_limited", stage=stage)
        try:
            body = response.json()
        except (ValueError, UnicodeDecodeError):
            if response.status_code == 401:
                self._raise_failure("auth_expired", stage=stage)
            self._raise_failure("upstream_error", stage=stage)
        if not isinstance(body, dict):
            self._raise_failure("upstream_error", stage=stage)
        if response.status_code != 200:
            self._raise_failure(self._failure_kind(body, response.status_code), stage=stage, code=body.get("code"))
        # Current /v1/account responses use code/msg/data with success code
        # 150100000 (verified on the public login-parameter route). Older
        # references and /post queries use success/data. Never apply the login
        # envelope exception to a parcel list, or turn failure into empty data.
        if path.startswith("/v1/account/"):
            code = body.get("code")
            accepted = body.get("success") is not False and (
                str(code) == _LOGIN_SUCCESS_CODE
                or (code is None and body.get("success") is True)
            )
        else:
            accepted = body.get("success") is True
        if not accepted:
            self._raise_failure(self._failure_kind(body), stage=stage, code=body.get("code"))
        return response, body

    @staticmethod
    def _rotated_authorization(response: httpx.Response) -> str:
        if response.status_code != 200:
            return ""
        values = response.headers.get_list("Authorization")
        if len(values) != 1:
            return ""
        if any(ord(character) < 32 or ord(character) > 126 for character in values[0]):
            return ""
        candidate = values[0].strip()
        # Accept an opaque token68 value or its Bearer form, never controls,
        # Unicode, concatenated headers, arbitrary schemes or placeholder text.
        if (not 1 <= len(candidate) <= 8192
                or candidate.lower() in {"null", "undefined", "true", "false", "bearer"}
                or not _AUTHORIZATION_VALUE.fullmatch(candidate)):
            return ""
        return candidate

    @staticmethod
    def _required_text(data: dict[str, Any], key: str) -> str:
        value = data.get(key)
        if not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value).strip():
            FengchaoProvider._raise_failure("upstream_error")
        return str(value)

    @staticmethod
    def _signature(text: str, public_key: str) -> str:
        try:
            if "-----BEGIN" in public_key:
                key = serialization.load_pem_public_key(public_key.encode("ascii"))
            else:
                key = serialization.load_der_public_key(base64.b64decode(public_key))
            if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 1024:
                raise ValueError("Invalid RSA public key")
            return base64.b64encode(key.encrypt(text.encode("utf-8"), padding.PKCS1v15())).decode("ascii")
        except (ValueError, TypeError, UnicodeError):
            raise ProviderError("upstream_error", "丰巢登录加密参数异常，请重新获取验证码。") from None

    def start_sms(self, phone: str, slider_ticket: str = "", slider_randstr: str = "", *, device_id: str = "") -> dict[str, Any]:
        """Send a login code only when explicitly requested by the application."""
        phone = str(phone).strip()
        if not _PHONE.fullmatch(phone):
            raise ProviderError("invalid_input", "请输入有效的中国大陆手机号。")
        if device_id and not re.fullmatch(r"[a-fA-F0-9]{32}", device_id):
            raise ProviderError("invalid_input", "已保存的丰巢设备标识无效，请检查连接配置。")
        with self._challenge_lock:
            previous = next((c.device_id for c in self._challenges.values()
                             if c.phone == phone and c.expires_at > time.monotonic()), "")
        device_id = device_id or previous or uuid.uuid4().hex
        _, checked = self._request("GET", "/v1/account/secureCheckMobile", device_id=device_id, params={
            "mobile": phone, "type": "11", "opCode": _OP_CODE, "nationCode": "86",
        })
        values = checked.get("data")
        if not isinstance(values, dict):
            self._raise_failure("upstream_error")
        order = self._required_text(values, "keyOrder").split(",")
        if len(order) != 5 or set(order) != {"1", "2", "3", "4", "5"}:
            self._raise_failure("upstream_error")
        public_key = "".join(self._required_text(values, f"key{part}") for part in order)
        client_ip = self._required_text(values, "clientIp")
        request_code = self._required_text(values, "requestCode")
        timestamp = self._required_text(values, "timestamp")
        need_slider = values.get("needSliderCode") in (True, "true", "1", 1)
        if need_slider and not (slider_ticket and slider_randstr):
            self._raise_failure("verification_required")
        slider_fields = f"{slider_ticket}{slider_randstr}" if need_slider else ""
        digest = hashlib.md5(
            f"86{phone}11{slider_fields}{timestamp}{client_ip}{request_code}{_OP_CODE}".encode()
        ).hexdigest()
        sign = self._signature(f"86{phone}{digest}", public_key)
        self._request("POST", "/v1/account/secureSendCode", device_id=device_id, params={
            "mobile": phone, "type": "11", "opCode": _OP_CODE, "nationCode": "86",
            "sliderTicket": slider_ticket, "sliderRandstr": slider_randstr, "sign": sign,
        })
        challenge_id = secrets.token_urlsafe(32)
        with self._challenge_lock:
            now = time.monotonic()
            self._challenges = {key: c for key, c in self._challenges.items() if c.expires_at > now}
            self._challenges[challenge_id] = _Challenge(
                phone, device_id, public_key, client_ip, request_code, timestamp, now + self.challenge_ttl
            )
        return {"challenge_id": challenge_id, "status": "code_sent", "message": "丰巢登录验证码已发送，请在有效期内填写。"}

    def complete_sms(self, challenge_id: str, code: str) -> dict[str, Any]:
        """Compatibility API: return only the existing credential dictionary."""
        return self.complete_sms_with_identity(challenge_id, code)["credentials"]

    def complete_sms_with_identity(self, challenge_id: str, code: str) -> dict[str, Any]:
        """Return verified login identity separately from private credentials.

        Only a successful OTP login authenticates the challenge phone. Parcel
        recipients, relatives and unverified input never enter this result.
        """
        code = str(code).strip()
        if not re.fullmatch(r"\d{4,8}", code):
            raise ProviderError("invalid_input", "请输入收到的登录验证码。")
        with self._challenge_lock:
            challenge = self._challenges.get(challenge_id)
            if challenge and challenge.expires_at <= time.monotonic():
                self._challenges.pop(challenge_id, None)
                challenge = None
        if challenge is None:
            raise ProviderError("verification_required", "登录验证已过期或服务已重启，请重新获取验证码。")
        digest = hashlib.md5(
            f"86{challenge.phone}{code}01{challenge.timestamp}{challenge.client_ip}{challenge.request_code}{_OP_CODE}".encode()
        ).hexdigest()
        sign = self._signature(f"86{challenge.phone}{digest}", challenge.rsa_public_key)
        response, body = self._request("POST", "/v1/account/secureLoginByPhone", device_id=challenge.device_id, params={
            "mobile": challenge.phone, "verifyCode": code, "channel": "0", "type": "1",
            "weiXinUser": "", "nationCode": "86", "opCode": _OP_CODE, "sign": sign,
        })
        authorization = response.headers.get("Authorization", "").strip()
        if not authorization or "\r" in authorization or "\n" in authorization:
            self._raise_failure("upstream_error")
        data = body.get("data")
        if not isinstance(data, dict):
            self._raise_failure("upstream_error")
        with self._challenge_lock:
            self._challenges.pop(challenge_id, None)
        credentials = {"authorization": authorization, "user_id": str(data.get("userId", "")),
                       "phone": challenge.phone, "device_id": challenge.device_id}
        user_id = data.get("userId")
        if type(user_id) is int and user_id > 0:
            user_id = str(user_id)
        user_id = (user_id if isinstance(user_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", user_id)
                   and user_id.lower() not in {"0", "null", "none", "undefined", "true", "false"} else "")
        identity = {"provider_account_id": user_id, "alias": "", "phone_verified_full": challenge.phone,
                    "phone_masked": challenge.phone[:3] + "****" + challenge.phone[-4:], "evidence": "sms_verified"}
        return {"credentials": credentials, "account_identity": identity}

    @staticmethod
    def _text(value: Any) -> str:
        return str(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""

    @staticmethod
    def _time(value: Any) -> str:
        if value is None or isinstance(value, bool):
            return ""
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdecimal()):
            try:
                number = float(value)
                if number > 10**11:
                    number /= 1000
                return datetime.fromtimestamp(number, timezone.utc).isoformat() if number > 0 else ""
            except (ValueError, OverflowError, OSError):
                return ""
        return FengchaoProvider._text(value)

    @staticmethod
    def _event_time(value: str) -> float | None:
        """Only a complete actual clock can join two locker lifecycle records."""
        if not isinstance(value, str) or not re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}", value):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("/", "-").replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone(timedelta(hours=8)))
            return parsed.timestamp() if 2000 <= parsed.year <= 2100 else None
        except (ValueError, OverflowError, OSError):
            return None

    @staticmethod
    def _carrier_key(value: str) -> str:
        value = value.strip().lower()
        aliases = {"zto":"中通", "中通快递":"中通", "中通速递":"中通", "sto":"申通", "申通快递":"申通",
                   "sf":"顺丰", "顺丰快递":"顺丰", "顺丰速运":"顺丰", "jd":"京东", "jdl":"京东",
                   "京东快递":"京东", "京东物流":"京东", "yt":"圆通", "圆通快递":"圆通", "圆通速递":"圆通",
                   "yunda":"韵达", "韵达快递":"韵达", "jt":"极兔", "j&t":"极兔", "极兔快递":"极兔", "极兔速递":"极兔"}
        return aliases.get(value, value) if value not in {"", "unknown", "未知", "未知快递", "其他", "其它", "null", "none"} else ""

    def _history_matches_waiting(self, waiting: Parcel, history: Parcel, original: dict, row: dict) -> bool:
        same_tracking = bool(waiting.tracking_number and waiting.tracking_number == history.tracking_number)
        carrier = self._carrier_key(waiting.carrier)
        same_carrier = bool(carrier and carrier == self._carrier_key(history.carrier))
        old_post, new_post = self._text(original.get("postId")), self._text(row.get("postId"))
        same_post = not old_post or not new_post or old_post == new_post
        arrival = self._event_time(waiting.updated_at)
        history_arrival = self._event_time(self._time(row.get("sendTm")))
        picked = self._event_time(history.collected_at)
        return bool(same_tracking and same_carrier and same_post and arrival is not None
                    and arrival == history_arrival and picked is not None and picked > arrival)

    def _parcel(self, item: Any, *, collected: bool, credentials: dict[str, Any], location: str = "") -> Parcel:
        if not isinstance(item, dict):
            self._raise_failure("upstream_error")
        express_id = self._text(item.get("expressId")).strip()
        post_id = self._text(item.get("postId")).strip()
        source_id = express_id or post_id
        if not source_id:
            self._raise_failure("upstream_error")
        # Live, authorized cross-source verification established that expressId
        # is the carrier waybill; postId is Fengchao's FC-prefixed internal ID.
        # Keep the existing stable source_id, so stored records update in place.
        # Never promote a known internal ID into a cross-platform dedup key.
        tracking_number = express_id
        if express_id == post_id or re.fullmatch(r"FC[A-Za-z0-9]{20,}", express_id, re.IGNORECASE):
            tracking_number = ""
        stored_at, picked_at = self._time(item.get("sendTm")), self._time(item.get("pickTm"))
        status_text = self._text(item.get("pickStatusDesc")) or ("已取件" if collected else "待取件")
        events = []
        if stored_at:
            events.append({"time": stored_at, "status": "pending", "description": "丰巢入柜"})
        if collected and picked_at:
            events.append({"time": picked_at, "status": "collected", "description": status_text})
        recipient_phone = self._text(item.get("clientMobile")).strip() or self._text(item.get("pickerPhone")).strip()
        return FengchaoParcel(
            _locker_status_reported=bool(self._text(item.get("pickStatusDesc")).strip()),
            source_id=source_id,
            tracking_number=tracking_number, carrier=self._text(item.get("companyName")),
            status="collected" if collected else "pending", owner=self._text(item.get("clientName")),
            phone=recipient_phone or self._text(credentials.get("phone")),
            phone_origin="recipient" if recipient_phone else "account",
            pickup_code=self._text(item.get("code")),
            location=location or self._text(item.get("address") or item.get("boxLocation")),
            updated_at=picked_at if collected else stored_at, collected_at=picked_at if collected else "",
            status_raw=status_text, events=events,
        )

    @staticmethod
    def _total(data: dict[str, Any]) -> int | None:
        total = data.get("total")
        if total is None:
            return None
        if isinstance(total, bool) or not str(total).isdecimal():
            FengchaoProvider._raise_failure("upstream_error")
        return int(total)

    @staticmethod
    def _more(data: dict[str, Any]) -> bool | None:
        if "hasMore" not in data:
            return None
        value = data["hasMore"]
        if value in (True, "true", 1, "1"):
            return True
        if value in (False, "false", 0, "0"):
            return False
        FengchaoProvider._raise_failure("upstream_error")

    def sync(self, credentials: dict[str, Any]) -> SyncResult:
        authorization = credentials.get("authorization")
        if not isinstance(authorization, str) or not authorization.strip() or any(c in authorization for c in "\r\n"):
            self._raise_failure("auth_expired")
        updated_credentials = dict(credentials)
        try:
            return self._sync(updated_credentials)
        except (httpx.HTTPError, OSError):
            error = ProviderError("network_error", "丰巢连接失败，请稍后重试；之前的记录已保留。")
            if updated_credentials.get("authorization") != credentials.get("authorization"):
                error.credentials_update = dict(updated_credentials)
            raise error from None
        except ProviderError as error:
            if updated_credentials.get("authorization") != credentials.get("authorization"):
                # Secret material is deliberately outside message/args/repr.
                # The caller may persist it only for this account and original
                # credentials_version through CAS, while preserving parcel data.
                error.credentials_update = dict(updated_credentials)
            raise

    def _sync(self, updated_credentials: dict[str, Any]) -> SyncResult:
        device_id = updated_credentials.get("device_id")
        if not isinstance(device_id, str) or not device_id.strip() or any(c in device_id for c in "\r\n"):
            raise ProviderError("auth_expired", "丰巢登录缺少原验证设备信息，请重新验证登录；之前的记录已保留。")
        warnings: list[str] = []
        complete = True
        parcels: dict[str, Parcel] = {}
        waiting_rows: dict[str, dict] = {}
        _, response = self._request("GET", "/post/mobilePick/queryWaitPick", device_id=device_id,
                                    authorization=updated_credentials["authorization"], params={"channelCode": "ANDROID_FC_APP"},
                                    session_credentials=updated_credentials)
        data = response.get("data")
        if not isinstance(data, dict):
            self._raise_failure("upstream_error")
        cabinets = data.get("cabinets")
        # The live endpoint can explicitly report zero pending parcels with
        # cabinets:null. This is empty pending state only: history must still
        # be read, and missing/unknown/nonzero totals remain errors.
        if "cabinets" in data and cabinets is None and self._total(data) == 0 and self._more(data) is not True:
            cabinets = []
        if not isinstance(cabinets, list):
            self._raise_failure("upstream_error")
        pending_count = 0
        for cabinet in cabinets:
            if not isinstance(cabinet, dict) or not isinstance(cabinet.get("boxes"), list):
                self._raise_failure("upstream_error")
            for box in cabinet["boxes"]:
                if not isinstance(box, dict) or not isinstance(box.get("packages"), list):
                    self._raise_failure("upstream_error")
                for package in box["packages"]:
                    parcel = self._parcel(package, collected=False, credentials=updated_credentials,
                                          location=self._text(cabinet.get("address")))
                    parcels[parcel.source_id] = parcel
                    waiting_rows[parcel.source_id] = package
                    pending_count += 1
        pending_total = self._total(data)
        if self._more(data) is True or (pending_total is not None and pending_total != pending_count):
            complete = False
            warnings.append("丰巢待取列表可能不完整，之前的记录已保留。")

        completed_ids: set[str] = set()
        expected_total: int | None = None
        for page in range(1, self.max_pages + 1):
            _, response = self._request("POST", "/post/express/pageQuery4App", device_id=device_id,
                                        authorization=updated_credentials["authorization"], session_credentials=updated_credentials, data={
                                            "expressStatus": "2", "pageNo": str(page), "pageSize": str(self.page_size),
                                        })
            data = response.get("data")
            if not isinstance(data, dict):
                self._raise_failure("upstream_error")
            rows = data.get("expressInfoDtos", data.get("data"))
            total = self._total(data)
            more = self._more(data)
            # Verified empty-history responses explicitly contain data:null
            # with total=0 inside the successful envelope. Missing list keys,
            # unknown/nonzero totals and a next-page flag remain failures.
            if (("expressInfoDtos" in data or "data" in data)
                    and rows is None and total == 0 and more is not True):
                rows = []
            if not isinstance(rows, list) or len(rows) > self.page_size:
                self._raise_failure("upstream_error")
            if total is not None:
                if expected_total is not None and total != expected_total:
                    complete = False
                    warnings.append("丰巢已取列表在同步时发生变化，请再次刷新确认。")
                expected_total = total
            new_count = 0
            for row in rows:
                parcel = self._parcel(row, collected=True, credentials=updated_credentials)
                if parcel.source_id not in completed_ids:
                    new_count += 1
                completed_ids.add(parcel.source_id)
                waiting = parcels.get(parcel.source_id)
                if waiting and waiting.status == "pending" and parcel.source_id in waiting_rows:
                    if self._history_matches_waiting(waiting, parcel, waiting_rows[parcel.source_id], row):
                        parcels[parcel.source_id] = parcel
                    else:
                        # Keep the real history visible, but a different or
                        # undated locker episode cannot finish current stock.
                        audit = [{**event, "state_scope": "unmatched_lifecycle"} for event in parcel.events]
                        parcels[parcel.source_id] = replace(waiting, events=[*waiting.events, *audit])
                        complete = False
                        warnings.append("丰巢当前待取与历史取件记录未能对应同一次入柜，已保留当前取件信息及历史轨迹。")
                else:
                    parcels[parcel.source_id] = parcel
            if rows and new_count != len(rows):
                complete = False
                warnings.append("丰巢已取分页出现重复记录，之前的记录已保留。")
                break
            if expected_total is not None and len(completed_ids) > expected_total:
                complete = False
                warnings.append("丰巢已取列表数量不一致，之前的记录已保留。")
                break
            if more is True and (not rows or len(completed_ids) == expected_total):
                complete = False
                warnings.append("丰巢仍标记有后续已取记录，分页结果待核对。")
                break
            if expected_total is not None and len(completed_ids) == expected_total:
                break
            if more is False or (len(rows) < self.page_size and more is not True):
                if expected_total is not None and len(completed_ids) != expected_total:
                    complete = False
                    warnings.append("丰巢已取分页提前结束，之前的记录已保留。")
                break
            if page == self.max_pages:
                complete = False
                warnings.append("丰巢已取历史达到本次分页上限，之前的记录已保留。")
        return SyncResult(parcels=list(parcels.values()), credentials=updated_credentials,
                          complete=complete, warnings=list(dict.fromkeys(warnings)))
