"""Synthetic long-gap same-order waybill histories, never real household data."""
from dataclasses import replace

import pytest

from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.storage import Store


PICKED = {"time": "2026-02-03 12:12:12", "text": "合成：您的快件已取走【合成甲驿站】。"}
LATER = {"time": "2026-08-04 14:14:14", "text": "合成：您的快件已派送至【合成乙服务站】，请您凭取件码领取。"}


@pytest.fixture
def hub(tmp_path):
    value = Store(tmp_path)
    yield value
    value.db.close()


def account(hub):
    aid = hub.add_account("pdd", "合成账户")["id"]
    hub.save_credentials(aid, {"synthetic": True})
    return aid


def parcel(**changes):
    value = Parcel("SYNTHETIC_SOURCE", order_id="SYNTHETIC_ORDER", carrier="邮政",
                   tracking_number="SYNTHETIC_WAYBILL", status="pending", pickup_code="SYNTHETIC_OLD_CODE",
                   location="合成甲驿站", updated_at=LATER["time"], events=[PICKED, LATER])
    return replace(value, **changes)


@pytest.mark.parametrize("complete", [False, True])
def test_cached_long_gap_is_collected_with_actual_terminal_date_and_all_history(hub, complete):
    aid = account(hub)
    hub.success(aid, SyncResult([parcel()], complete=complete))
    original = dict(hub.query("SELECT payload,seen_at FROM source_parcels")[0])
    row = hub.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == PICKED["time"]
    assert row["updated_at"] == PICKED["time"] and row["pickup_code"] == ""
    assert row["status_raw"] == PICKED["text"] and row["status_conflict"]
    assert "运单复用" in row["status_conflict_message"]
    assert {e["text"] for e in row["events"]} == {PICKED["text"], LATER["text"]}
    assert dict(hub.query("SELECT payload,seen_at FROM source_parcels")[0]) == original
    feed = build_mobile_feed({"parcels": [row], "accounts": [], "phones": []})["parcels"][0]
    assert feed["status"] == "collected" and feed["pickup_code"] == ""
    assert feed["status_conflict_message"] == row["status_conflict_message"]


@pytest.mark.parametrize("complete", [False, True])
def test_subsequent_same_order_capture_cannot_erase_proven_personal_pickup(hub, complete):
    aid = account(hub)
    hub.success(aid, SyncResult([parcel(status="collected", pickup_code="", collected_at=PICKED["time"],
                                       updated_at=PICKED["time"], events=[PICKED])]))
    hub.success(aid, SyncResult([parcel(location="合成乙服务站", events=[LATER])], complete=complete))
    row = hub.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == PICKED["time"]
    assert row["pickup_code"] == "" and row["status_conflict"]
    assert len(row["events"]) == 2


@pytest.mark.parametrize("change", [{"order_id": "SYNTHETIC_NEW_ORDER"},
                                  {"tracking_number": "SYNTHETIC_NEW_WAYBILL"},
                                  {"carrier": "中通"}])
def test_different_shipment_complete_capture_does_not_inherit_old_terminal(hub, change):
    aid = account(hub)
    hub.success(aid, SyncResult([parcel(status="collected", pickup_code="", collected_at=PICKED["time"], events=[PICKED])]))
    hub.success(aid, SyncResult([parcel(events=[LATER], **change)]))
    row = hub.parcels()[0]
    assert row["status"] == "pending" and not row["status_conflict"]


def test_cabinet_signature_never_becomes_old_recipient_withdrawal(hub):
    aid = account(hub)
    cabinet = {**PICKED, "text": "合成：【自提柜】包裹已签收。"}
    hub.success(aid, SyncResult([parcel(events=[cabinet, LATER])]))
    row = hub.parcels()[0]
    assert row["status"] == "pending" and not row["status_conflict"]


def test_missing_order_never_enables_long_gap_identity_inference(hub):
    aid = account(hub)
    hub.success(aid, SyncResult([parcel(order_id="")]))
    assert hub.parcels()[0]["status"] == "pending"


def test_old_derived_stage_arrays_cannot_override_recomputed_cabinet_receipt(hub):
    aid = account(hub)
    event = {**LATER, "text": "合成：您的快件已由【自提柜】签收。", "stage": "待取件", "stage_origin": "derived",
             "stages": [{"stage": "待取件", "origin": "derived"}]}
    hub.success(aid, SyncResult([parcel(events=[event])]))
    row = hub.parcels()[0]
    assert row["events"][0]["stage"] == "已签收"
    assert {s["stage"] for s in row["events"][0]["stages"]} == {"已签收"}
    assert row["status"] == "collected" and row["pickup_verification"] is None
    assert not row["manual_collected"] and row["pickup_code"] == ""


@pytest.mark.parametrize("complete", [False, True])
def test_explicit_later_redelivery_can_reopen_same_shipment(hub, complete):
    aid = account(hub)
    hub.success(aid, SyncResult([parcel(status="collected", pickup_code="", collected_at=PICKED["time"],
                                       updated_at=PICKED["time"], events=[PICKED])]))
    reopen = {"time": "2026-02-06 14:14:14", "text": "合成：原签收记录更正，快件已重新派送至【合成乙驿站】，待取件。"}
    hub.success(aid, SyncResult([parcel(pickup_code="SYNTHETIC_NEW_CODE", location="合成乙驿站",
                                       updated_at=reopen["time"], events=[reopen])], complete=complete))
    row = hub.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == "SYNTHETIC_NEW_CODE"
    assert not row["status_conflict"] and row["collected_at"] == ""


@pytest.mark.parametrize("when", ["2026-02-02 14:14:14", "今天 14:14:14", ""])
def test_unproven_or_older_redelivery_never_revokes_actual_withdrawal(hub, when):
    aid = account(hub)
    hub.success(aid, SyncResult([parcel(status="collected", pickup_code="", collected_at=PICKED["time"],
                                       updated_at=PICKED["time"], events=[PICKED])]))
    reopen = {"time": when, "text": "合成：原签收记录更正，快件已重新派送至【合成乙驿站】，待取件。"}
    hub.success(aid, SyncResult([parcel(events=[reopen])], complete=False))
    assert hub.parcels()[0]["status"] == "collected"
