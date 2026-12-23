"""Synthetic complete-list replies can still omit a newer shipment terminal."""
import pytest
from app.providers.base import Parcel, SyncResult
from app.storage import Store

EARLY = "2026-02-20 10:00:00"
LATE = "2026-02-22 12:00:00"
REOPEN = "2026-02-23 13:00:00"

@pytest.fixture
def hub(tmp_path):
    store = Store(tmp_path)
    yield store
    store.db.close()

def parcel(**fields):
    base = dict(source_id="SYNTHETIC_SOURCE", order_id="SYNTHETIC_ORDER", carrier="中通",
                tracking_number="SYNTHETIC_FULL_WAYBILL", status="in_transit", status_raw="合成：运输中",
                updated_at=EARLY, events=[{"time": EARLY, "text": "合成：运输中"}])
    base.update(fields)
    return Parcel(**base)

@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize("new_time", [EARLY, ""])
def test_short_older_or_undated_list_cannot_erase_explicit_withdrawal(hub, complete, new_time):
    aid = hub.add_account("pdd", "合成账号")["id"]
    text = "合成：您的快件已取走【合成驿站】。如有问题请联系服务点，后附快递员联系方式。"
    old = parcel(status="collected", collected_at=LATE, updated_at=LATE,
                 status_raw=text, events=[{"time": EARLY, "text": "合成：运输中"}, {"time": LATE, "text": text}])
    hub.success(aid, SyncResult([old], complete=False))
    hub.success(aid, SyncResult([parcel(updated_at=new_time, events=[{"time": new_time, "text": "合成：运输中"}])], complete=complete))
    result = hub.parcels()[0]
    assert result["status"] == "collected" and result["collected_at"] == LATE
    assert not result["manual_collected"] and not result["pickup_code"]
    assert any(event["text"] == text and event["time"] == LATE for event in result["events"])

def test_complete_older_reply_keeps_current_pending_code_and_real_time(hub):
    aid = hub.add_account("pdd", "合成账号")["id"]
    old = parcel(status="pending", pickup_code="SYNTHETIC-CURRENT", location="合成驿站", updated_at=LATE,
                 status_raw="合成：驿站待取件", events=[{"time": LATE, "text": "合成：驿站待取件"}])
    hub.success(aid, SyncResult([old]))
    hub.success(aid, SyncResult([parcel()], complete=True))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-CURRENT"
    assert result["updated_at"] == LATE and result["location"] == "合成驿站"

def test_actual_later_collection_still_completes_current_pending(hub):
    aid = hub.add_account("pdd", "合成账号")["id"]
    hub.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-CURRENT",
        status_raw="合成：驿站待取件", events=[{"time": EARLY, "text": "合成：驿站待取件"}])]))
    hub.success(aid, SyncResult([parcel(status="collected", status_raw="合成：您的快件已取走", updated_at=LATE,
        collected_at=LATE, events=[{"time": LATE, "text": "合成：您的快件已取走"}])]))
    result = hub.parcels()[0]
    assert result["status"] == "collected" and result["collected_at"] == LATE and not result["pickup_code"]

def test_explicit_later_correction_reopens_without_a_permanent_collected_latch(hub):
    aid = hub.add_account("pdd", "合成账号")["id"]
    hub.success(aid, SyncResult([parcel(status="collected", collected_at=LATE, updated_at=LATE,
        status_raw="合成：您的快件已取走", events=[{"time": LATE, "text": "合成：您的快件已取走"}])]))
    text = "合成：原签收记录更正，快件已重新派送至合成驿站，待取件。"
    hub.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-REOPEN", updated_at=REOPEN,
        status_raw=text, events=[{"time": REOPEN, "text": text}])]))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-REOPEN"
    assert not result["collected_at"] and not result["manual_collected"]

@pytest.mark.parametrize("change", [{"order_id": "SYNTHETIC_OTHER_ORDER"}, {"tracking_number": "SYNTHETIC_OTHER_TRACK"}, {"carrier": "顺丰"}])
def test_changed_physical_binding_does_not_inherit_the_old_end(hub, change):
    aid = hub.add_account("pdd", "合成账号")["id"]
    hub.success(aid, SyncResult([parcel(status="collected", collected_at=LATE, updated_at=LATE,
        events=[{"time": LATE, "text": "合成：您的快件已取走"}])]))
    hub.success(aid, SyncResult([parcel(**change)]))
    assert hub.parcels()[0]["status"] == "in_transit"
