"""Synthetic carrier delivery wording, never order completion or real accounts."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from app.providers.base import Parcel, SyncResult
from app.providers.jd import _modern_detail, _parcels
from app.providers.pinduoduo import _events, transport_event_status, transport_stage, transport_status
from app.storage import Store

EARLY = "2026-02-20 10:00:00"
LATE = "2026-02-22 12:00:00"
CASES = [
    ("合成：您的快件已送达。", "collected"),
    ("合成：快件已经送达收件人。", "collected"),
    ("合成：您的包裹配送完成。", "collected"),
    ("合成：快件配送已完成。", "collected"),
    ("合成：已完成配送。", "collected"),
    ("合成：您的快件已派送成功。", "collected"),
    ("合成：快件派送成功。", "collected"),
    ("合成：您的快件已投递。", "collected"),
    ("合成：您的快件已派送至本人。", "collected"),
    ("合成：您的快件已派送至收件人。", "collected"),
    ("合成：已派送至本人，如有问题联系派件员，取件服务电话见平台。", "collected"),
    ("合成：快件已送达合成配送站。", "in_transit"),
    ("合成：已送达合成分拣中心。", "in_transit"),
    ("合成：已送达合成网点暂存，等待转运。", "in_transit"),
    ("合成：快件已到达合成配送站。", "in_transit"),
    ("合成：配送完成，已到达合成配送站。", "in_transit"),
    ("合成：快件到达合成配送中心。", "in_transit"),
    ("合成：已到达合成分拣中心。", "in_transit"),
    ("合成：已送达合成快递营业厅。", "in_transit"),
    ("合成：已投递至合成配送站。", "in_transit"),
    ("合成：派送成功至合成网点。", "in_transit"),
    ("合成：已派送至合成分拣中心。", "in_transit"),
    ("合成：已送达合成驿站，收件人凭取件码领取。", "pending"),
    ("合成：配送完成，快件暂存快递柜等待领取。", "pending"),
    ("合成：已送达合成服务点，请自提。", "pending"),
    ("合成：配送完成，请自取。", "pending"),
    ("合成：配送完成，等待自提。", "pending"),
    ("合成：已投递至合成代收点，收件人凭取件码领取。", "pending"),
    ("合成：已投递至合成柜机，收件人凭码领取。", "pending"),
    ("合成：派送成功，收件人凭码在合成驿站领取。", "pending"),
    ("合成：已派送成功至合成驿站。", "pending"),
    ("合成：已派送至本人，快件暂存柜机等待领取。", "pending"),
    ("合成：已送达收件人，本人已取走。", "collected"),
    ("合成：尚未送达。", "unknown"),
    ("合成：未能送达，稍后重派。", "unknown"),
    ("合成：预计明日送达。", "unknown"),
    ("合成：预计明天配送完成。", "unknown"),
    ("合成：尚未投递。", "unknown"),
    ("合成：未能投递。", "unknown"),
    ("合成：预计投递成功。", "unknown"),
    ("合成：派送未成功。", "unknown"),
    ("合成：尚未派送至本人。", "unknown"),
    ("合成：未派送成功。", "unknown"),
    ("合成：配送未完成。", "unknown"),
    ("合成：配送尚未完成。", "unknown"),
    ("合成：配送失败。", "exception"),
    ("合成：派送失败。", "exception"),
    ("合成：投递失败。", "exception"),
    ("合成：快件已派送。", "in_transit"),
    ("合成：正在配送。", "in_transit"),
    ("合成：正在派送，请准备签收。", "in_transit"),
    ("合成：订单已完成。", "unknown"),
    ("合成：交易成功，配送服务结束。", "unknown"),
]


def modern(text, label="", *, tracking="SYNTHETIC_WAYBILL", status=""):
    order = {"orderId": "SYNTHETIC_ORDER", "progressInfo": {"content": "订单已完成"}}
    raw = {"multiPackageTrackInfoList": [{
        "carriageInfo": {"carrier": "京东", "carriageId": tracking},
        "trackGroupInfo": {"orderTrackShowList": [
            {"Content": "合成：运输中", "CreationTime": EARLY, "Status": "0005", "StatusName": "运输中"},
            {"Content": text, "CreationTime": LATE, "Status": status, "StatusName": label},
        ]},
    }]}
    details, _ = _modern_detail(order, raw)
    return _parcels(order, details, "")[0][0]


@pytest.mark.parametrize("text,expected", CASES)
def test_explicit_delivery_words_use_physical_boundaries(text, expected):
    assert transport_status(text) == expected
    assert transport_event_status({"time": LATE, "text": text}) == expected


@pytest.mark.parametrize("label", ["已送达", "配送完成", "配送已完成", "已完成配送", "已派送成功", "派送成功", "已投递", "已派送至本人", "DELIVERED"])
def test_real_track_labels_are_retained_verbatim_and_finish_after_older_movement(label, tmp_path):
    item = modern("合成：本次服务结果已更新。", label)
    assert item.status == "collected" and item.collected_at == LATE
    assert item.events[-1]["stage"] == label and item.events[-1]["stage_origin"] == "source"
    assert not item.pickup_code
    store = Store(tmp_path)
    try:
        account = store.add_account("jd", "合成京东")
        store.success(account["id"], SyncResult([item]))
        result = store.parcels()[0]
        assert result["status"] == "collected" and result["collected_at"] == LATE
        assert result["events"][0]["stage"] == label
    finally:
        store.db.close()


def test_literal_delivered_status_requires_bound_track_and_not_business_summary():
    item = modern("合成：本次服务结果已更新。", status="DELIVERED")
    assert item.status == "collected" and item.events[-1]["stage"] == "DELIVERED"
    assert modern("合成：本次服务结果已更新。", "DELIVERED", tracking="").status == "in_transit"
    assert modern("合成：本次服务结果已更新。", "DELIVERED", tracking="SYNTHETIC_ORDER").status == "in_transit"
    business = modern("合成：订单已完成。", "DELIVERED")
    assert business.status == "in_transit" and len(business.events) == 1 and len(business.order_events) == 1
    assert modern("合成：本次服务结果已更新。", status="0007").status != "collected"
    assert transport_status("DELIVERED") == "unknown"


@pytest.mark.parametrize("text,expected", [(text, state) for text, state in CASES if state != "collected"])
def test_source_delivery_label_cannot_override_negative_transit_or_pickup_instructions(text, expected):
    actual = transport_event_status({"time": LATE, "text": text, "stage": "DELIVERED", "stage_origin": "source"})
    assert actual == expected


def test_delivery_labels_are_not_invented_from_order_or_derived_label():
    assert transport_event_status({"text": "合成：服务结果已更新。", "stage": "DELIVERED", "stage_origin": "derived"}) == "unknown"
    physical, business = _events([{"info": "合成：订单已完成。", "time": LATE, "status": "DELIVERED"}])
    assert not physical and len(business) == 1
    physical, business = _events([{"info": "合成：服务结果已更新。", "time": LATE, "status": "DELIVERED"}])
    assert not business and physical[0]["stage"] == "DELIVERED" and transport_event_status(physical[0]) == "collected"
    assert transport_stage({"text": "合成：快件配送完成。"}) == {"stage": "配送完成", "stage_origin": "derived"}
    assert transport_stage({"text": "合成：快件已送达。"}) == {"stage": "已送达", "stage_origin": "derived"}
    assert transport_stage({"text": "合成：快件已投递。"}) == {"stage": "已投递", "stage_origin": "derived"}
    assert transport_stage({"text": "合成：快件已派送成功。"}) == {"stage": "派送成功", "stage_origin": "derived"}
    assert transport_stage({"text": "合成：快件已派送至本人。"}) == {"stage": "已派送至本人", "stage_origin": "derived"}


@pytest.mark.parametrize("summary", ["已派送成功", "已送达", "已投递", "已派送至本人", "订单已完成", "交易成功"])
def test_order_summary_without_physical_events_still_cannot_create_delivery(summary):
    order = {"orderId": "SYNTHETIC_ORDER", "progressInfo": {"content": summary}}
    items, _ = _parcels(order, {"packageList": [{"carrier": "京东", "carriageId": "SYNTHETIC_WAYBILL", "dealLogList": []}]}, "")
    assert items[0].status == "unknown" and not items[0].collected_at and not items[0].updated_at


@pytest.mark.parametrize("text", [text for text, state in CASES if state == "collected"])
def test_cached_jd_transit_is_repaired_by_actual_newer_delivery_node(text, tmp_path):
    item = Parcel(source_id="SYNTHETIC_SOURCE", order_id="SYNTHETIC_ORDER", tracking_number="SYNTHETIC_WAYBILL",
                  carrier="京东", status="in_transit", pickup_code="SYNTHETIC_OLD_CODE", status_raw="合成：运输中",
                  updated_at=EARLY, events=[{"time": EARLY, "text": "合成：运输中"}, {"time": LATE, "text": text}])
    store = Store(tmp_path)
    try:
        account = store.add_account("jd", "合成京东")
        store.success(account["id"], SyncResult([item]))
        merged = store.parcels()[0]
        assert merged["status"] == "collected" and merged["collected_at"] == LATE
        assert not merged["pickup_code"] and not merged["manual_collected"]
    finally:
        store.db.close()


@pytest.mark.skipif(shutil.which("node") is None, reason="Joint contract requires Node")
def test_worker_text_parity_for_every_delivery_positive_and_negative():
    texts = [text for text, _ in CASES]
    script = "import {transportTextEvidence} from './browser-worker/browser.mjs'; console.log(JSON.stringify(JSON.parse(process.argv[1]).map(text=>transportTextEvidence(text))));"
    result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, json.dumps(texts, ensure_ascii=False)],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", timeout=15, check=True)
    assert json.loads(result.stdout) == [expected for _, expected in CASES]
