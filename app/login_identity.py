"""Login principal evidence, never inferred from parcel recipients or cards."""
from __future__ import annotations

import re

_PHONE = re.compile(r"1[0-9]{10}\Z")
_MASKED = re.compile(r"1[0-9*•xX]{10}\Z")
_EVIDENCE = {"sms_verified", "authenticated_session", "account_cookie", "platform_profile"}


def _text(value, limit):
    return value.strip() if isinstance(value, str) and len(value) <= limit and not any(ord(c) < 32 or ord(c) == 127 for c in value) else ""


def normalize_identity(value):
    value = value if isinstance(value, dict) else {}
    evidence = value.get("evidence")
    evidence = evidence if isinstance(evidence, str) and evidence in _EVIDENCE else "authenticated_session"
    phone = _text(value.get("phone_verified_full"), 11)
    # Account identifiers and nicknames are not proof of a bound phone number.
    if evidence not in {"sms_verified", "platform_profile"} or not _PHONE.fullmatch(phone):
        phone = ""
    masked = _text(value.get("phone_masked"), 11)
    if not _MASKED.fullmatch(masked) or not any(c in masked for c in "*•xX"):
        masked = ""
    return {"provider_account_id": _text(value.get("provider_account_id"), 160),
            "alias": _text(value.get("alias"), 100), "phone_verified_full": phone,
            "phone_masked": masked, "evidence": evidence}


def _mask(number):
    return number[:3] + "****" + number[-4:] if _PHONE.fullmatch(number) else number


def present_login_identity(value, target_phone="", phones=(), *, confirmed=False, previous=None):
    identity = normalize_identity(value)
    target = target_phone if isinstance(target_phone, str) and _PHONE.fullmatch(target_phone) else ""
    full, masked = identity["phone_verified_full"], identity["phone_masked"]
    reported = full or masked
    name = identity["alias"]
    if not name and identity["provider_account_id"]:
        name = "平台账号尾号 " + identity["provider_account_id"][-4:]
    if _PHONE.fullmatch(name):
        name = _mask(name)
    status = "unverified"
    message = "平台未返回绑定手机号，请核对实际账号后确认归属。"
    if full and target:
        status = "matched" if full == target else "mismatch"
        message = "验证码或平台资料确认的手机号与当前号码卡一致。" if status == "matched" else "实际登录手机号与当前号码卡不同，尚未替换原登录。"
    elif masked and target:
        visible_match = all(c in "*•xX" or c == target[i] for i, c in enumerate(masked))
        status = "masked_consistent" if visible_match else "mismatch"
        message = "平台只返回脱敏手机号，可见位一致；请再核对后确认。" if visible_match else "平台手机号的可见部分与当前号码卡不符，请选择正确号码卡。"
    elif confirmed:
        status = "confirmed"
        message = "已由本人确认账号归属；平台未返回可完整核验的绑定手机号。"
    old = normalize_identity(previous)
    same = bool(identity["provider_account_id"] and old["provider_account_id"] == identity["provider_account_id"])
    suggested = next((p for p in phones if full and p.get("phone") == full), None)
    can_move = bool(suggested and suggested.get("phone") != target)
    return {"status": status, "target_phone": target, "reported_phone": reported,
            "account_name": name, "message": message, "same_account": same,
            "can_move": can_move, "suggested_phone_id": suggested.get("id", "") if can_move else "",
            "suggested_owner": suggested.get("owner", "") if can_move else "",
            "suggested_phone": full if can_move else ""}
