"""Agreed completed doorstep drops are carrier delivery, never personal pickup."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest
from app.providers.base import Parcel, SyncResult
from app.providers.pinduoduo import transport_status, transport_event_status, transport_completion_kind, transport_stage, _events
from app.storage import Store

WHEN = "2026-02-22 12:00:00"
CASES = [
    ("合成：【客户同意】快件已放在（家门口），如需查找请联系平台。", "collected"),
    ("合成：经收件人同意，包裹已经放在您的家门口。", "collected"),
    ("合成：客户已同意，快件已放在合成B座二层门口。", "collected"),
    ("合成：收件人同意，快件已放置在家门口。", "collected"),
    ("合成：您同意，快件已放在门口。", "collected"),
    ("合成：客户同意，快件已放在[家门口]，联系派件员查询取件信息。", "collected"),
    ("合成：客户未同意，快件已放在家门口。", "unknown"),
    ("合成：未经客户同意，快件已放在家门口。", "unknown"),
    ("合成：客户不同意，快件已放在家门口。", "unknown"),
    ("合成：若客户同意，快件已放在家门口。", "unknown"),
    ("合成：客户同意吗？快件已放在家门口。", "unknown"),
    ("合成：客户同意，准备放在家门口。", "unknown"),
    ("合成：客户同意，正在放在家门口。", "unknown"),
    ("合成：客户同意，尚未放在家门口。", "unknown"),
    ("合成：客户同意，预计放在家门口。", "unknown"),
    ("合成：快件已放在家门口。", "unknown"),
    ("合成：客户同意，快件放在家门口。", "unknown"),
    ("合成：客户同意，快件已放在快递柜门口暂存。", "pending"),
    ("合成：客户同意，快件已放在门卫室门口暂存。", "pending"),
    ("合成：客户同意，快件已放在合成中转站门口。", "unknown"),
    ("合成：客户同意，快件已放在合成网点门口。", "unknown"),
    ("合成：客户同意，快件已放在家门口附近的驿站。", "pending"),
    ("合成：客户同意，快件已放在家门口，仍在柜机暂存等待领取。", "pending"),
]


@pytest.mark.parametrize("text,expected", CASES)
def test_home_drop_needs_both_consent_and_completed_actual_residential_placement(text, expected):
    assert transport_status(text) == expected
    event = {"time": WHEN, "text": text}
    assert transport_event_status(event) == expected
    assert transport_completion_kind(event) == ("carrier_receipt" if expected == "collected" else "")
    if expected == "collected":
        assert transport_stage(event) == {"stage": "已放家门口", "stage_origin": "derived"}


@pytest.mark.parametrize("text", [text for text, state in CASES[6:15] if state == "unknown"])
def test_explicit_unconfirmed_home_drop_cannot_be_overridden_by_a_delivery_source_label(text):
    assert transport_event_status({"time": WHEN, "text": text, "stage": "DELIVERED", "stage_origin": "source"}) != "collected"


def test_home_rule_keeps_ordinary_personal_pickup_and_does_not_promote_business_flow():
    assert transport_completion_kind({"text": "合成：本人已从前台取走。"}) == "recipient_withdrawal"
    assert transport_completion_kind({"text": "合成：本人已从家门口取走。"}) == "recipient_withdrawal"
    physical, workflow = _events([{"info": "合成：订单已完成。", "time": WHEN}])
    assert not physical and len(workflow) == 1


@pytest.mark.parametrize("waiting_provider", ["fengchao", "cainiao"])
def test_current_inventory_keeps_its_code_against_generic_home_carrier_receipt(tmp_path, waiting_provider):
    store = Store(tmp_path)
    try:
        pending = store.add_account(waiting_provider, "合成当前库存")
        delivered = store.add_account("pdd", "合成平台配送")
        store.success(pending["id"], SyncResult([Parcel("SYNTHETIC_WAIT", tracking_number="SYNTHETIC_TRACKING", carrier="中通",
            status="pending", pickup_code="SYNTHETIC_CURRENT", location="合成快递柜", status_raw="合成：已入柜，等待领取",
            updated_at="2026-02-22 11:00:00", events=[{"time": "2026-02-22 11:00:00", "text": "合成：已入柜，等待领取"}])]))
        text = CASES[0][0]
        store.success(delivered["id"], SyncResult([Parcel("SYNTHETIC_DROP", order_id="SYNTHETIC_ORDER", tracking_number="SYNTHETIC_TRACKING",
            carrier="中通", status="unknown", events=[{"time": WHEN, "text": text}])]))
        item = store.parcels()[0]
        assert item["status"] == "pending" and item["pickup_code"] == "SYNTHETIC_CURRENT"
        assert item["status_conflict"] and len(item["sources"]) == 2
    finally:
        store.db.close()


@pytest.mark.skipif(shutil.which("node") is None, reason="Joint contract requires Node")
def test_worker_home_placement_text_parity_is_exact():
    script = "import {transportTextEvidence} from './browser-worker/browser.mjs'; console.log(JSON.stringify(JSON.parse(process.argv[1]).map(text=>transportTextEvidence(text))));"
    process = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script,
                              json.dumps([text for text, _ in CASES], ensure_ascii=False)],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", timeout=15, check=True)
    assert json.loads(process.stdout) == [expected for _, expected in CASES]
