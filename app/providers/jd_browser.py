"""Private isolated official JD login; no cookies cross the public hub API."""
from __future__ import annotations

import math
import re
import threading
import time
from urllib.parse import unquote
from pathlib import Path
from typing import Callable

import httpx

from .base import ProviderError
from .jd import _authenticated_cookie_identity
from .pinduoduo import PinduoduoProvider

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")
_TOKEN = re.compile(r"[a-f0-9]{48}\Z")
_EMPTY_SCOPE = "pc_recent_3_months"
_EMPTY_EVIDENCE = frozenset(("authenticated", "official_empty_component", "natural_list_empty",
                             "matched_filters", "one_list_request", "same_principal"))


def _empty_cookie_values(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 32000:
        raise ProviderError("schema", "京东官网范围核验会话格式无效，旧记录已保留。")
    values = {}
    for part in value.split(";"):
        name, sep, text = part.strip().partition("=")
        if (not sep or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", name)
                or not text or len(text) > 16384 or name in values
                or any(ord(char) < 33 or ord(char) > 126 or char == ";" for char in text)):
            raise ProviderError("schema", "京东官网范围核验会话格式无效，旧记录已保留。")
        values[name] = text
    if not values.get("thor") or not values.get("pin"):
        raise ProviderError("schema", "京东官网范围核验缺少同一账号证据，旧记录已保留。")
    return values


class JdBrowserAuth:
    def __init__(self, *, browser_url: str, key_file: str | Path,
                 check_session: Callable, client: httpx.Client | None = None):
        # Reuse the bounded authenticated private transport, never its PDD
        # account manager, credentials, endpoints or browser state.
        self._transport = PinduoduoProvider(client, browser_url=browser_url, key_file=key_file)
        self._check_session = check_session
        self._challenges = {}
        self._lock = threading.Lock()

    def close(self):
        self._transport.close()

    def verify_empty(self, credentials):
        """Private positive proof; a missing API list alone is never empty."""
        initial = _empty_cookie_values(credentials.get("cookie") if isinstance(credentials, dict) else None)
        result = self._rpc("POST", "/v1/jd/orders/verify-empty",
                           {"cookie": credentials["cookie"], "scope": _EMPTY_SCOPE})
        evidence = result.get("evidence") if isinstance(result, dict) else None
        renewed = result.get("credentials") if isinstance(result, dict) else None
        if (not isinstance(result, dict) or set(result) != {"schema_version", "status", "scope", "evidence", "credentials"}
                or type(result["schema_version"]) is not int or result["schema_version"] != 1
                or result["status"] != "verified_empty" or result["scope"] != _EMPTY_SCOPE
                or not isinstance(evidence, dict) or set(evidence) != _EMPTY_EVIDENCE
                or any(value is not True for value in evidence.values())
                or not isinstance(renewed, dict) or set(renewed) != {"cookie", "query_mode"}
                or renewed["query_mode"] != "pc"):
            raise ProviderError("schema", "京东官网尚未完整证明近三个月无订单，旧记录已保留。")
        final = _empty_cookie_values(renewed["cookie"])
        if unquote(initial["pin"]) != unquote(final["pin"]):
            raise ProviderError("schema", "京东官网核验账号变化，旧记录已保留。")
        return {"scope": _EMPTY_SCOPE, "credentials": dict(renewed)}

    def _rpc(self, method, path, body=None, *, png=False):
        try:
            return self._transport._rpc(method, path, body, png=png)
        except ProviderError as error:
            kind = "expired" if error.kind == "auth_expired" and "/auth/" in path else error.kind
            raise ProviderError(kind, str(error).replace("拼多多", "京东")) from None

    def start_browser(self, account_id):
        if not isinstance(account_id, str) or not _ID.fullmatch(account_id):
            raise ProviderError("schema", "京东账号标识无效。")
        result = self._rpc("POST", "/v1/jd/auth/start", {"account_id": account_id})
        challenge, viewport = result.get("challenge_id"), result.get("viewport")
        if (not isinstance(challenge, str) or not _TOKEN.fullmatch(challenge)
                or result.get("status") != "pending" or not isinstance(viewport, dict)
                or set(viewport) != {"width", "height"}
                or any(type(viewport[n]) is not int or not 1 <= viewport[n] <= 4096 for n in viewport)):
            raise ProviderError("schema", "京东独立登录画面尚未就绪。")
        with self._lock:
            self._challenges = {key: value for key, value in self._challenges.items() if value["expires"] > time.monotonic()}
            self._challenges[challenge] = {"account_id": account_id, "expires": time.monotonic() + 900,
                                           "viewport": viewport, "export_id": None}
        qr_status = result.get("qr_status")
        if qr_status not in ("ready", "loading", "failed", "unavailable"):
            qr_status = "unavailable"
        return {"challenge_id": challenge, "status": "pending", "viewport": viewport,
                "mode": "qr" if qr_status == "ready" else "web", "qr_status": qr_status}

    def _challenge(self, challenge):
        with self._lock:
            entry = self._challenges.get(challenge) if isinstance(challenge, str) and _TOKEN.fullmatch(challenge) else None
        if not entry or entry["expires"] <= time.monotonic():
            raise ProviderError("expired", "京东独立登录画面已过期，请重新连接。")
        return entry

    def browser_frame(self, challenge):
        self._challenge(challenge)
        return self._rpc("GET", f"/v1/jd/auth/{challenge}/frame", png=True)

    def browser_qr(self, challenge):
        self._challenge(challenge)
        return self._rpc("GET", f"/v1/jd/auth/{challenge}/qr", png=True)

    def browser_input(self, challenge, body):
        entry = self._challenge(challenge)
        if not isinstance(body, dict):
            raise ProviderError("schema", "官方画面操作格式无效。")
        def point(value):
            return (isinstance(value, dict) and set(value) == {"x", "y"}
                    and all(isinstance(value[n], (int, float)) and not isinstance(value[n], bool)
                            and math.isfinite(value[n]) and 0 <= value[n] < entry["viewport"][dim]
                            for n, dim in (("x", "width"), ("y", "height"))))
        kind = body.get("kind")
        allowed = (
            kind == "click" and set(body) == {"kind", "x", "y"} and point({"x": body["x"], "y": body["y"]})
            or kind == "drag" and set(body) == {"kind", "from", "to"} and point(body["from"]) and point(body["to"])
            or kind == "type" and set(body) == {"kind", "text"} and isinstance(body["text"], str) and 1 <= len(body["text"]) <= 256
            or kind == "key" and set(body) == {"kind", "key"} and isinstance(body["key"], str) and body["key"] in {
                "Backspace", "Delete", "Tab", "Enter", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "Control+A", "Meta+A"}
        )
        if not allowed:
            raise ProviderError("schema", "官方画面操作超出允许范围。")
        result = self._rpc("POST", f"/v1/jd/auth/{challenge}/input", body)
        if result.get("ok") is not True:
            raise ProviderError("schema", "官方画面未确认此操作。")
        return {"ok": True, "status": "pending"}

    def poll_browser(self, challenge):
        entry = self._challenge(challenge)
        result = self._rpc("POST", f"/v1/jd/auth/{challenge}/poll", {})
        if result.get("status") != "confirmed":
            if result.get("status") not in ("pending", "verification_required", "expired"):
                raise ProviderError("schema", "京东官方登录状态尚无法核对。")
            pending = {"status": result["status"]}
            if result.get("qr_status") in ("ready", "loading", "failed", "unavailable"):
                pending["qr_status"] = result["qr_status"]
            if result.get("phase") in ("waiting_scan", "scanned", "verifying", "verification_required"):
                pending["phase"] = result["phase"]
            navigation = result.get("navigation")
            if (result["status"] == "pending" and isinstance(navigation, dict)
                    and navigation.get("reason") in ("blocked_navigation", "unsupported_document")):
                # Service-owned navigation trouble is not proof of an official
                # challenge. Export only this enum, never a host/path or URL.
                pending["login_problem"] = "service_navigation"
            return pending
        export = result.get("export_id")
        credentials = result.get("credentials")
        if (result.get("account_id") != entry["account_id"] or not isinstance(export, str) or not _TOKEN.fullmatch(export)
                or not isinstance(credentials, dict) or set(credentials) != {"cookie", "query_mode"}
                or credentials["query_mode"] != "pc" or not isinstance(credentials["cookie"], str)
                or not 1 <= len(credentials["cookie"]) <= 65536):
            raise ProviderError("schema", "京东独立登录结果与当前账号不匹配，原登录保留。")
        cookies = {}
        for part in credentials["cookie"].split(";"):
            name, separator, value = part.strip().partition("=")
            if (not separator or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", name)
                    or not value or len(value) > 16384 or any(ord(char) < 33 or ord(char) > 126 or char == ";" for char in value)
                    or name in cookies):
                raise ProviderError("schema", "京东登录凭据格式需要核对，原登录保留。")
            cookies[name] = value
        if not cookies.get("thor"):
            raise ProviderError("auth_expired", "京东官方尚未签发完整电脑登录态，请在官方画面完成验证。")
        validated = {"cookie": credentials["cookie"], "query_mode": "pc"}
        # Browser navigation/cookie presence alone is not accepted as login.
        checked = self._check_session(validated)
        if checked.get("authenticated") is not True:
            raise ProviderError("auth_expired", "京东官方未确认新登录有效，原账号授权继续保留。")
        if "credentials" in checked:
            renewed = checked["credentials"]
            if (not isinstance(renewed, dict) or set(renewed) not in ({"cookie", "query_mode"}, {"cookie", "query_mode", "cookie_jar"})
                    or renewed["query_mode"] != "pc" or not isinstance(renewed["cookie"], str)
                    or not 1 <= len(renewed["cookie"]) <= 65536 or "\r" in renewed["cookie"] or "\n" in renewed["cookie"]
                    or not re.search(r"(?:^|;\s*)thor=[^;\s]+(?:;|$)", renewed["cookie"])):
                raise ProviderError("auth_expired", "京东核对后的最终会话不完整，原账号授权继续保留。")
            validated = dict(renewed)
        with self._lock:
            if entry["export_id"] is not None and entry["export_id"] != export:
                raise ProviderError("schema", "京东登录结果已变化，请重新连接。")
            entry["export_id"] = export
        final_cookies = dict(part.strip().partition("=")[::2] for part in validated["cookie"].split(";") if "=" in part)
        return {"status": "confirmed", "account_id": entry["account_id"], "credentials": validated,
                "account_identity": _authenticated_cookie_identity(final_cookies)}

    def finish_browser(self, challenge):
        entry = self._challenge(challenge)
        if not entry["export_id"]:
            raise ProviderError("schema", "京东登录尚未完成核对。")
        result = self._rpc("POST", f"/v1/jd/auth/{challenge}/ack", {"export_id": entry["export_id"]})
        if result.get("ok") is not True:
            raise ProviderError("upstream_error", "京东登录已保存，临时登录画面稍后关闭。")
        with self._lock:
            self._challenges.pop(challenge, None)
