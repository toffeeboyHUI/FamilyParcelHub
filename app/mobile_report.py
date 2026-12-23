"""Opt-in, read-only PNG summaries from already merged dashboard records.

No database, scheduler, upstream account access or publication lives here. The
caller supplies a snapshot and explicitly chooses when/where to write it.
"""

from __future__ import annotations

import io
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont


DEFAULT_FONT = Path(__file__).resolve().parent / "assets" / "fonts" / "NotoSansCJKsc-Regular.otf"
_CHINA = timezone(timedelta(hours=8))
_STATUSES = ("pending", "in_transit", "exception", "unknown", "collected")
_PROVIDERS = {"cainiao": "菜鸟", "fengchao": "丰巢", "jd": "京东", "pdd": "拼多多"}
_HEALTH = {
    "ready": "查询正常", "syncing": "正在刷新，以下为上次成功结果", "connected": "已授权，等待首次查询",
    "not_connected": "尚未授权", "auth_expired": "授权过期，需重新登录", "auth": "需重新登录",
    "verification_required": "需人工验证", "verification": "需人工验证", "rate_limit": "查询暂受限",
    "upstream_error": "平台查询异常，保留旧记录", "upstream": "平台查询异常，保留旧记录",
    "network": "网络异常，保留旧记录", "schema": "平台响应变化，保留旧记录",
    "incomplete": "查询不完整，保留旧记录", "partial": "查询不完整，保留旧记录",
    "config": "连接配置需检查", "unsupported": "当前连接方式需调整",
}


class MobileReportError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def _mask_numbers(value: str) -> str:
    # Apply to every displayed field, including user-chosen account labels.
    return re.sub(r"(?<!\d)(?:\+?86[- ]?)?(1[3-9]\d)[- ]?(\d{4})[- ]?(\d{4})(?!\d)", lambda m: m[1] + "••••" + m[3], value)


def _text(value: Any, limit: int = 80) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(value))
    text = _mask_numbers(" ".join(text.split()))
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _phone(value: Any) -> str:
    text = _text(value, 40)
    digits = re.sub(r"\D", "", text)
    if len(digits) >= 7:
        # Handles country prefixes/spaces as well as ordinary mainland numbers.
        return digits[-11:][:3] + "••••" + digits[-4:]
    if re.search(r"[*•xX]", text) and re.search(r"\d", text):
        return text[:24]
    return ""


def _pickup_point(value: Any) -> str:
    """Only a pickup-point label, never an arbitrary residential address."""
    text = _text(value, 240)
    markers = r"丰巢|菜鸟|驿站|快递柜|取件柜|代收点|自提点|快递站|快递点|妈妈驿站|兔喜|便利店"
    parts = re.split(r"[，,；;|]", text)
    part = next((part.strip() for part in reversed(parts) if re.search(markers, part)), "")
    if not part:
        return "取件点待核对"
    marker = re.search(markers, part)
    # If an address precedes the label, remove it rather than publishing it.
    if re.search(r"省|自治区|市|区|县|街道|路|街|巷|\d+\s*(?:号|栋|幢|室|单元|楼)", part[:marker.start()]):
        part = part[marker.start():]
    # Parentheses often contain a full street/room address. Keep a short shop
    # name when harmless, but remove address-bearing annotations altogether.
    part = re.sub(r"[（(][^）)]*(?:省|市|区|县|街道|路|街|巷|\d+\s*(?:号|栋|幢|室|单元|楼))[^）)]*[）)]", "", part)
    suffix = re.search(r"(?:地址|收件人|收货地址|位于|\d+\s*(?:号|栋|幢|室|单元|楼))", part)
    if suffix:
        part = part[:suffix.start()]
    # Anything still looking like an address is represented by its known point
    # marker alone. The main private dashboard retains the detailed location.
    if re.search(r"省|自治区|市|区|县|街道|路|街|巷", part):
        found = re.search(markers, part)
        part = found.group() if found else ""
    return _text(part.strip(" -:：()（）"), 48) or "取件点待核对"


def _pickup_code(value: Any) -> str:
    value = _text(value, 64)
    return value if re.fullmatch(r"[A-Za-z0-9\-－ ]{1,32}", value) else "待核对"


def _datetime(value: Any) -> datetime | None:
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=_CHINA)
        return stamp.astimezone(_CHINA)
    except (ValueError, TypeError, OverflowError):
        return None


def _when(value: Any) -> str:
    stamp = _datetime(value)
    return stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp else "尚无成功查询"


def _event_when(record: Mapping[str, Any]) -> str:
    # Use the time attached to the displayed latest logistics event. Neither
    # observation time nor the report's generation time is event evidence.
    events = record.get("events")
    event = events[0] if isinstance(events, list) and events and isinstance(events[0], Mapping) else {}
    value = event.get("time")
    raw = str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""
    if re.fullmatch(r"\d{10}|\d{13}", raw):
        try:
            stamp = datetime.fromtimestamp(int(raw) / (1000 if len(raw) == 13 else 1), _CHINA)
            return stamp.strftime("%Y-%m-%d %H:%M:%S") + "（北京时间）" if 2000 <= stamp.year <= 2100 else "平台未提供明确时间"
        except (ValueError, OverflowError, OSError):
            return "平台未提供明确时间"
    stamp = _datetime(raw.replace("/", "-"))
    if stamp is None:
        return "平台未提供明确时间"
    if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}", raw):
        return stamp.strftime("%Y-%m-%d") + "（来源仅提供日期）"
    if not re.match(r"^\d{4}[-/]\d{2}[-/]\d{2}[ T]\d{2}:\d{2}", raw):
        return "平台未提供明确时间"
    # Keep source precision: a minute-only event does not prove second zero.
    precision = "%Y-%m-%d %H:%M:%S" if re.match(r"^.{10}[ T]\d{2}:\d{2}:\d{2}", raw) else "%Y-%m-%d %H:%M"
    return stamp.strftime(precision) + "（北京时间）"


def _wrap(text: str, font: ImageFont.FreeTypeFont, width: int, max_lines: int) -> list[str]:
    """Metric-based wrapping works for CJK and unbroken Latin pickup codes."""
    lines: list[str] = []
    current = ""
    for char in text:
        if current and font.getlength(current + char) > width:
            lines.append(current)
            current = char
        else:
            current += char
    if current:
        lines.append(current)
    lines = lines or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and font.getlength(last + "…") > width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


@dataclass
class _Block:
    lines: list[tuple[str, str]]
    background: str = "white"
    border: str = "#d9e1ec"


class _Layout:
    def __init__(self, font_path: Path, width: int):
        self.width = width
        try:
            self.fonts = {name: ImageFont.truetype(str(font_path), size) for name, size in {
                "title": 56, "heading": 42, "body": 36, "small": 29, "code": 58,
            }.items()}
        except (OSError, ValueError):
            raise MobileReportError("font", "中文字体不可用，上一份清单已保留。") from None

    def block(self, rows: Sequence[tuple[str, str, int]], **colors: str) -> _Block:
        lines = []
        for style, text, maximum in rows:
            lines.extend((style, line) for line in _wrap(text, self.fonts[style], self.width - 128, maximum))
        return _Block(lines, **colors)

    def height(self, block: _Block) -> int:
        return 42 + sum(self.fonts[style].size + 16 for style, _ in block.lines) + 18


def render_mobile_report(
    records: Sequence[Mapping[str, Any]], accounts: Sequence[Mapping[str, Any]], now: datetime | str,
    *, font_path: str | Path = DEFAULT_FONT, width: int = 1080, max_height: int = 24000,
) -> tuple[bytes, dict[str, Any]]:
    """Return PNG bytes and PII-free counts. Never infer parcel status again.

    All pending rows and account health fit or the render fails explicitly.
    Lower-priority rows can be omitted with visible per-group counts. This
    bounded single-image contract never silently drops a pending parcel.
    """
    if width != 1080 or not 1200 <= max_height <= 32000:
        raise MobileReportError("config", "清单尺寸配置无效。")
    if not isinstance(records, (list, tuple)) or not isinstance(accounts, (list, tuple)) or any(not isinstance(row, Mapping) for row in (*records, *accounts)):
        raise MobileReportError("schema", "清单快照结构无效，上一份清单已保留。")
    stamp = _datetime(now)
    if stamp is None:
        raise MobileReportError("schema", "清单生成时间无效，上一份清单已保留。")
    layout = _Layout(Path(font_path), width)
    grouped: dict[str, list[Mapping[str, Any]]] = {status: [] for status in _STATUSES}
    for record in records:
        status = record.get("status")
        grouped[status if isinstance(status, str) and status in grouped else "unknown"].append(record)
    counts = {status: len(grouped[status]) for status in _STATUSES}
    shown = {status: 0 for status in _STATUSES}
    shown["collected"] = counts["collected"]  # Summary only, no individual rows.
    account_errors = sum(bool(a.get("enabled", True)) and a.get("status") not in ("ready", "syncing") for a in accounts)
    blocks = [layout.block([
        ("title", "家庭取件清单", 1),
        ("body", "生成于 " + stamp.strftime("%Y-%m-%d %H:%M:%S") + "（北京时间）", 2),
        ("body", f"待取 {counts['pending']}  ·  在途 {counts['in_transit']}  ·  已取 {counts['collected']}", 1),
        ("small", f"异常 {counts['exception']}  ·  状态未知 {counts['unknown']}  ·  账号需关注 {account_errors}", 1),
        ("small", "这是生成时的只读快照，请先看时间；签收不代表家人已取。", 2),
    ], background="#eef5ff")]
    account_blocks = [layout.block([("heading", "账号查询情况", 1)])]
    if not accounts:
        account_blocks.append(layout.block([("body", "尚无账号查询信息，覆盖范围未确认。", 2)], background="#fff5e6"))
    for account in accounts:
        active = bool(account.get("enabled", True))
        provider = _PROVIDERS.get(_text(account.get("provider")), "平台")
        label = _text(account.get("label"), 48) or provider + "账号"
        health = "已暂停查询" if not active else _HEALTH.get(_text(account.get("status")), "查询状态需检查，保留旧记录")
        account_blocks.append(layout.block([
            ("body", label + " · " + provider, 2),
            ("small", "最后成功：" + _when(account.get("last_success")) + " · " + health, 2),
        ], background="#f4f8fc" if account.get("status") == "ready" else "#fff5e6"))
    blocks.append(layout.block([("heading", f"待取件 · 共 {counts['pending']} 件", 1)], background="#e8f7ef", border="#9acfb0"))
    if not grouped["pending"]:
        blocks.append(layout.block([("body", "本次归并记录中没有明确待取件。", 2), ("small", "请同时核对账号异常和状态未知，避免漏件。", 2)]))

    def parcel_block(record: Mapping[str, Any], number: int, status: str) -> _Block:
        owner = _text(record.get("owner"), 64) or "归属待核对"
        phone = _phone(record.get("phone"))
        carrier = _text(record.get("carrier"), 32) or "承运商未提供"
        rows = [("body", f"{number}. {owner}" + (" · " + phone if phone else ""), 2)]
        if status == "pending":
            rows.extend([("code", "取件码 " + _pickup_code(record.get("pickup_code")), 2),
                         ("body", "取件点：" + _pickup_point(record.get("location")), 2)])
        rows.append(("small", carrier, 1))
        rows.append(("small", "物流变动：" + _event_when(record), 2))
        rows.append(("small", "本次查询：" + _when(record.get("seen_at")), 2))
        if record.get("needs_review") or record.get("status_conflict") or record.get("owner_conflict") or record.get("absent"):
            rows.append(("small", "来源或归属信息需核对，记录可能尚未更新。", 2))
        return layout.block(rows, background="#f2fbf5" if status == "pending" else "white")

    for number, record in enumerate(grouped["pending"], 1):
        blocks.append(parcel_block(record, number, "pending"))
        shown["pending"] += 1
    # Put every pickup code near the top; detailed per-account freshness follows
    # pending parcels, while the header already flags unhealthy accounts.
    blocks.extend(account_blocks)
    # Reserve space for every other section and the overflow/footer notices.
    optional_headings = [layout.block([("heading", label + f" · 共 {counts[status]} 件", 1)])
                         for status, label in (("in_transit", "在途"), ("exception", "异常 · 请核对"), ("unknown", "状态未知 · 请核对"))]
    reserve = sum(layout.height(block) for block in optional_headings) + 620
    height = 48 + sum(layout.height(block) for block in blocks)
    if height + reserve > max_height:
        raise MobileReportError("overflow", "待取件与账号信息超过单张清单高度上限，未省略待取件；上一份清单已保留。")
    for heading, status in zip(optional_headings, ("in_transit", "exception", "unknown")):
        blocks.append(heading)
        height += layout.height(heading)
        reserve -= layout.height(heading)
        for number, record in enumerate(grouped[status], 1):
            block = parcel_block(record, number, status)
            block_height = layout.height(block)
            if height + block_height + reserve > max_height:
                break
            blocks.append(block)
            height += block_height
            shown[status] += 1
    omitted = {status: counts[status] - shown[status] for status in _STATUSES}
    if any(omitted.values()):
        blocks.append(layout.block([
            ("heading", "清单高度已达展示上限", 1),
            ("small", f"另有在途 {omitted['in_transit']} / 异常 {omitted['exception']} / 未知 {omitted['unknown']} 件未展开。", 2),
            ("small", "以上总量包含未展开记录；全部待取件均已展示。", 2),
        ], background="#fff0e5"))
    blocks.append(layout.block([("small", f"已取件 {counts['collected']} 件仅作数量汇总。", 1),
                                ("small", "此图片含取件信息，请仅通过受保护的私人链接查看。", 2)]))
    height = max(1200, 48 + sum(layout.height(block) for block in blocks))
    if height > max_height:
        raise MobileReportError("overflow", "清单超过高度上限，上一份清单已保留。")
    try:
        image = Image.new("RGB", (width, height), "#e7edf4")
        draw = ImageDraw.Draw(image)
        y = 24
        for block in blocks:
            block_height = layout.height(block)
            draw.rounded_rectangle((24, y, width - 24, y + block_height - 18), radius=20, fill=block.background, outline=block.border, width=2)
            text_y = y + 18
            for style, text in block.lines:
                draw.text((64, text_y), text, font=layout.fonts[style], fill="#172d45", anchor="lt")
                text_y += layout.fonts[style].size + 16
            y += block_height
        output = io.BytesIO()
        image.save(output, format="PNG", compress_level=6)
        png = output.getvalue()
    except (OSError, ValueError, MemoryError):
        raise MobileReportError("render", "图片生成失败，上一份清单已保留。") from None
    return png, {"schema_version": 1, "generated_at": stamp.isoformat(), "width": width, "height": height,
                 "counts": counts, "shown": shown, "omitted": omitted, "account_count": len(accounts),
                 "account_error_count": account_errors, "bytes": len(png)}


def write_mobile_report(
    target: str | Path, *, now: datetime | str, dashboard: Mapping[str, Any] | None = None,
    records: Sequence[Mapping[str, Any]] | None = None, accounts: Sequence[Mapping[str, Any]] | None = None,
    font_path: str | Path = DEFAULT_FONT, max_height: int = 24000,
) -> dict[str, Any]:
    """Render in memory, then atomically replace one explicitly chosen PNG.

    A dashboard supplies ``parcels`` and ``accounts``. Alternatively pass both
    records/accounts. Return only counts and image metadata, never report text.
    """
    if dashboard is not None:
        if not isinstance(dashboard, Mapping) or records is not None or accounts is not None:
            raise MobileReportError("schema", "请传入一个完整快照或独立记录，不能混用。")
        records, accounts = dashboard.get("parcels"), dashboard.get("accounts")
    png, metadata = render_mobile_report(records, accounts, now, font_path=font_path, max_height=max_height)
    target = Path(target)
    temporary: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".mobile-report-", suffix=".tmp", delete=False) as file:
            temporary = file.name
            os.chmod(temporary, 0o600)
            file.write(png)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, target)
    except OSError:
        raise MobileReportError("io", "清单文件更新失败，上一份清单已保留。") from None
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return metadata
