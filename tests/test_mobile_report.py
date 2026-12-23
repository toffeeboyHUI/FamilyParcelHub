"""Synthetic snapshots only; never open the household database or network."""

import io
import json

import pytest
from PIL import Image, ImageDraw, ImageFont

from app import mobile_report
from app.mobile_report import DEFAULT_FONT, MobileReportError, render_mobile_report, write_mobile_report


NOW = "2026-10-21T08:00:00+00:00"
PHONE = "19900000000"  # Synthetic only, never contacted.


def account(**changes):
    return {"provider": "fengchao", "label": "合成家庭账号", "status": "ready", "enabled": True,
            "last_success": "2026-10-21T07:55:00+00:00", **changes}


def parcel(status="pending", **changes):
    return {"status": status, "owner": "合成家人", "phone": PHONE, "carrier": "合成快递",
            "pickup_code": "A-1-999", "location": "合成测试驿站", **changes}


@pytest.fixture
def drawn_text(monkeypatch):
    values = []
    original = ImageDraw.ImageDraw.text

    def capture(self, xy, text, *args, **kwargs):
        values.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capture)
    return values


def test_real_cjk_font_metric_wrapping_keeps_long_chinese_and_latin_inside_width():
    font = ImageFont.truetype(str(DEFAULT_FONT), 36)
    for text in ("合成中文很长的取件位置和家庭归属" * 80, "SYNTHETIC_LONG_UNBROKEN_VALUE_" * 80):
        lines = mobile_report._wrap(text, font, 952, 4)
        assert len(lines) == 4 and lines[-1].endswith("…")
        assert all(font.getlength(line) <= 952 for line in lines)


def test_png_is_1080_wide_pending_first_and_uses_existing_states(drawn_text):
    records = [parcel("unknown", status_raw="合成原文：暂存驿站", pickup_code="UNKNOWN-CODE"),
               parcel("in_transit"), parcel("collected"), parcel("pending"), parcel("exception")]
    png, metadata = render_mobile_report(records, [account()], NOW)
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG" and image.width == 1080
        assert 1200 <= image.height <= 24000
        assert image.info == {}
    assert metadata["counts"] == {"pending": 1, "in_transit": 1, "exception": 1, "unknown": 1, "collected": 1}
    assert all(value == 0 for value in metadata["omitted"].values())
    assert drawn_text.index("待取件 · 共 1 件") < drawn_text.index("在途 · 共 1 件") < drawn_text.index("状态未知 · 请核对 · 共 1 件")
    assert drawn_text.index("取件码 A-1-999") < drawn_text.index("账号查询情况")
    assert sum("取件码 A-1-999" in line for line in drawn_text) == 1
    assert not any("UNKNOWN-CODE" in line for line in drawn_text)
    assert any("已取件 1 件仅作数量汇总" in line for line in drawn_text)


def test_phone_masking_applies_to_phone_and_account_labels(drawn_text):
    render_mobile_report([parcel(), parcel(phone="+86 199 0000 0000"), parcel(phone="199****0000")],
                         [account(label="合成账号 " + PHONE)], NOW)
    text = "\n".join(drawn_text)
    assert PHONE not in text and "199 0000 0000" not in text
    assert text.count("199••••0000") >= 4


def test_historical_logistics_time_is_separate_from_query_and_generation(drawn_text):
    render_mobile_report([parcel(events=[{"time": "2026-08-11T02:03:04+00:00", "text": "合成测试：正在运输"}],
                                 seen_at="2026-10-21T07:55:01+00:00")], [account()], NOW)
    text = "\n".join(drawn_text)
    assert "物流变动：2026-08-11 10:03:04（北京时间）" in text
    assert "本次查询：2026-10-21 15:55:01" in text
    assert "生成于 2026-10-21 16:00:00" in text


@pytest.mark.parametrize("events", [[], [{"time": "", "text": "合成测试：时间缺失"}],
                                     [{"time": "SYNTHETIC_INVALID_EVENT_TIME", "text": "合成测试：时间无效"}]])
def test_missing_event_time_never_uses_query_or_generic_update_time(drawn_text, events):
    render_mobile_report([parcel(events=events, updated_at=NOW, seen_at=NOW)], [account()], NOW)
    text = "\n".join(drawn_text)
    assert "物流变动：平台未提供明确时间" in text
    assert "物流变动：2026-10" not in text
    assert "SYNTHETIC_INVALID_EVENT_TIME" not in text


@pytest.mark.parametrize("value,expected", [
    ("2026-08-11", "2026-08-11（来源仅提供日期）"),
    ("2026-08-11 10:03", "2026-08-11 10:03（北京时间）"),
    ("1786413784000", "2026-08-11 10:03:04（北京时间）"),
])
def test_event_time_preserves_precision_and_formats_epoch(value, expected):
    assert mobile_report._event_when({"events": [{"time": value, "text": "合成物流事件"}]}) == expected


def test_only_allowlisted_fields_reach_pixels_or_metadata(drawn_text):
    secret = "SYNTHETIC_SECRET_MUST_NEVER_BE_PRINTED"
    address = "合成省合成市合成区合成路123号5栋502室"
    records = [parcel(title=secret, credentials={"token": secret}, status_raw=secret,
                      events=[{"description": secret}], address=address,
                      location=address + "菜鸟驿站", raw={"secret": secret}, tracking_number=secret)]
    accounts = [account(status="upstream_error", message=secret, phone=PHONE, credentials={"cookie": secret})]
    png, metadata = render_mobile_report(records, accounts, NOW)
    text = "\n".join(drawn_text)
    assert secret not in text and address not in text and "502室" not in text and "123号" not in text
    assert "菜鸟驿站" in text
    assert "平台查询异常，保留旧记录" in text
    assert "10-21 15:55" in text  # UTC source converted to Beijing time.
    assert metadata["account_error_count"] == 1
    assert secret not in json.dumps(metadata) and PHONE not in json.dumps(metadata)
    assert secret.encode() not in png


def test_unrecognized_location_is_not_exported_as_a_full_address(drawn_text):
    address = "合成市合成路123号5栋502室"
    render_mobile_report([parcel(location=address)], [account()], NOW)
    assert not any(address in line for line in drawn_text)
    assert "取件点：取件点待核对" in drawn_text


def test_unknown_status_does_not_become_pending_from_old_text_or_code(drawn_text):
    _, metadata = render_mobile_report([parcel("unknown", pickup_code="SYNTHETIC-OLD-CODE", status_raw="合成测试：快递柜等待领取")], [account()], NOW)
    assert metadata["counts"]["pending"] == 0 and metadata["counts"]["unknown"] == 1
    assert not any("SYNTHETIC-OLD-CODE" in line for line in drawn_text)
    assert "本次归并记录中没有明确待取件。" in drawn_text


def test_lower_priority_overflow_is_visible_and_never_omits_pending(drawn_text):
    records = [parcel("pending")] + [parcel("unknown") for _ in range(100)]
    _, metadata = render_mobile_report(records, [account()], NOW, max_height=3600)
    assert metadata["height"] <= 3600 and metadata["shown"]["pending"] == 1
    assert metadata["omitted"]["pending"] == 0
    assert metadata["counts"]["unknown"] == 100 and metadata["omitted"]["unknown"] > 0
    assert any("清单高度已达展示上限" in line for line in drawn_text)
    assert any("全部待取件均已展示" in line for line in drawn_text)


def test_too_many_pending_fails_explicitly_and_preserves_old_file(tmp_path):
    target = tmp_path / "report.png"; target.write_bytes(b"SYNTHETIC_PREVIOUS_REPORT")
    with pytest.raises(MobileReportError) as caught:
        write_mobile_report(target, records=[parcel() for _ in range(40)], accounts=[account()], now=NOW, max_height=3600)
    assert caught.value.kind == "overflow"
    assert target.read_bytes() == b"SYNTHETIC_PREVIOUS_REPORT"


def test_missing_font_fails_without_destroying_last_success(tmp_path):
    target = tmp_path / "report.png"; target.write_bytes(b"SYNTHETIC_PREVIOUS_REPORT")
    with pytest.raises(MobileReportError) as caught:
        write_mobile_report(target, dashboard={"parcels": [parcel()], "accounts": [account()]}, now=NOW,
                            font_path=tmp_path / "missing-font.otf")
    assert caught.value.kind == "font"
    assert target.read_bytes() == b"SYNTHETIC_PREVIOUS_REPORT"
    assert list(tmp_path.iterdir()) == [target]


def test_atomic_replacement_failure_preserves_old_report_and_cleans_temp(tmp_path, monkeypatch):
    target = tmp_path / "report.png"; target.write_bytes(b"SYNTHETIC_PREVIOUS_REPORT")

    def fail_replace(source, destination):
        assert target.read_bytes() == b"SYNTHETIC_PREVIOUS_REPORT"
        assert source != str(destination)
        raise OSError("SYNTHETIC_FAILURE")

    monkeypatch.setattr(mobile_report.os, "replace", fail_replace)
    with pytest.raises(MobileReportError) as caught:
        write_mobile_report(target, records=[parcel()], accounts=[account()], now=NOW)
    assert caught.value.kind == "io" and "SYNTHETIC_FAILURE" not in str(caught.value)
    assert target.read_bytes() == b"SYNTHETIC_PREVIOUS_REPORT"
    assert list(tmp_path.iterdir()) == [target]


def test_successful_opt_in_atomic_write_returns_only_safe_metadata(tmp_path):
    target = tmp_path / "report.png"
    metadata = write_mobile_report(target, dashboard={"parcels": [parcel()], "accounts": [account()],
                                                     "phones": [{"phone": PHONE}], "access_code": "SYNTHETIC_SECRET"}, now=NOW)
    assert target.read_bytes().startswith(b"\x89PNG")
    assert set(metadata) == {"schema_version", "generated_at", "width", "height", "counts", "shown", "omitted", "account_count", "account_error_count", "bytes"}
    assert metadata["bytes"] == target.stat().st_size
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize("dashboard", [{}, {"parcels": None, "accounts": []}, {"parcels": [None], "accounts": []}])
def test_malformed_snapshots_preserve_old_file(tmp_path, dashboard):
    target = tmp_path / "report.png"; target.write_bytes(b"SYNTHETIC_PREVIOUS_REPORT")
    with pytest.raises(MobileReportError) as caught:
        write_mobile_report(target, dashboard=dashboard, now=NOW)
    assert caught.value.kind == "schema" and target.read_bytes() == b"SYNTHETIC_PREVIOUS_REPORT"
