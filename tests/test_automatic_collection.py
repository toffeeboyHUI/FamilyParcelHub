"""Only synthetic parcels: source evidence, supplemental completion and locker conflicts."""
import pytest
from app.providers.base import Parcel, SyncResult
from app.storage import Store

EARLY = "2026-05-03 08:00:00"
LATE = "2026-05-03 12:00:00"
TRACK = "SYNTHETIC_AUTO_WAYBILL"

@pytest.fixture
def hub(tmp_path):
    value = Store(tmp_path)
    yield value
    value.db.close()

def seed(hub, provider="pdd", text="合成：快件已暂存合成驿站，待取件。", when=EARLY):
    aid = hub.add_account(provider, "合成来源")["id"]
    hub.save_credentials(aid, {"synthetic": True})
    value = Parcel("SYNTHETIC_AUTO_SOURCE", tracking_number=TRACK, order_id="SYNTHETIC_AUTO_ORDER", carrier="中通",
                   status="pending", pickup_code="SYNTHETIC_CODE", status_raw=text, updated_at=when,
                   location="合成柜机", events=[{"time": when, "text": text}])
    hub.success(aid, SyncResult([value]))
    return aid, hub.parcels()[0]

def supplement(hub, aid, before, events):
    cn = hub.add_account("cainiao", "合成补充来源")["id"]
    hub.save_credentials(cn, {"synthetic": True})
    assert hub.save_supplemental_trace(parcel_id=before["id"], tracking_number=TRACK, carrier=before["carrier"],
        anchor_account_id=aid, anchor_source_id="SYNTHETIC_AUTO_SOURCE", query_account_id=cn,
        events=events, expected_version=hub.account(cn)["credentials_version"])

@pytest.mark.parametrize("text,origin", [
    ("合成：您的快件已由【自提柜】签收。", "carrier_receipt"),
    ("合成：合成驿站签收成功。", "carrier_receipt"),
    ("合成：您的快递已经妥投。", "carrier_receipt"),
    ("合成：收件人已从合成柜取走。", "recipient_withdrawal"),
])
def test_bound_supplement_finishes_the_entity_without_manual_marking(hub, text, origin):
    aid, before = seed(hub)
    source_rows = hub.query("SELECT payload FROM source_parcels")
    supplement(hub, aid, before, [{"time": LATE, "text": text}])
    after = hub.parcels()[0]
    assert after["status"] == "collected" and not after["manual_collected"]
    assert not after["pickup_code"] and not after["pickup_verification"]
    assert after["completion_origin"] == origin and after["collected_at"] == LATE
    assert after["status_raw"] == text and len(after["events"]) == 2
    assert all(not s["eligible"] and not s["fallback_eligible"] for s in after["pickup_code_sources"])
    assert not after["pickup_code_needs_review"] and not after["pickup_code_message"]
    assert hub.query("SELECT * FROM overrides") == []
    assert hub.query("SELECT payload FROM source_parcels") == source_rows

@pytest.mark.parametrize("text", ["合成：由合成驿站代收签收。", "合成：已投递至代收点，请凭取件码领取。",
                                 "合成：快递员已从柜机取出，继续派送。", "合成：尚未签收。"])
def test_waiting_proxy_courier_and_negative_nodes_do_not_finish_the_entity(hub, text):
    aid, before = seed(hub)
    supplement(hub, aid, before, [{"time": LATE, "text": text}])
    assert hub.parcels()[0]["status"] != "collected"

def test_old_receipt_cannot_override_a_newer_waiting_node(hub):
    aid, before = seed(hub, when=LATE)
    supplement(hub, aid, before, [{"time": EARLY, "text": "合成：包裹已签收。"}])
    assert hub.parcels()[0]["status"] == "pending"

@pytest.mark.parametrize("when", ["", "今天 12:00:00"])
def test_unknown_relative_transport_time_does_not_borrow_query_time(hub, when):
    aid, before = seed(hub)
    if not when:
        from app.storage import _reconcile_transport_completion
        record = {**before, "events": [{"time": when, "text": "合成：包裹已签收。"}]}
        _reconcile_transport_completion(record, [])
        assert record["status"] == "pending"
    else:
        supplement(hub, aid, before, [{"time": when, "text": "合成：包裹已签收。"}])
        assert hub.parcels()[0]["status"] == "pending"

def test_current_locker_inventory_beats_a_generic_carrier_signature(hub):
    aid, before = seed(hub, "fengchao", "合成：已入柜，待取件。")
    supplement(hub, aid, before, [{"time": LATE, "text": "合成：您的快件已由【自提柜】签收。"}])
    after = hub.parcels()[0]
    assert after["status"] == "pending" and after["pickup_code"] == "SYNTHETIC_CODE"
    assert after["status_conflict"] and "丰巢本轮仍返回柜内待取" in after["status_conflict_message"]

def test_newer_explicit_withdrawal_can_complete_a_locker_record(hub):
    aid, before = seed(hub, "fengchao", "合成：已入柜，待取件。")
    supplement(hub, aid, before, [{"time": LATE, "text": "合成：收件人已从合成柜取走。"}])
    assert hub.parcels()[0]["status"] == "collected"

def test_absent_locker_record_does_not_block_new_actual_signature(hub):
    aid, before = seed(hub, "fengchao", "合成：已入柜，待取件。")
    hub.success(aid, SyncResult([]))
    supplement(hub, aid, before, [{"time": LATE, "text": "合成：您的快件已由【自提柜】签收。"}])
    assert hub.parcels()[0]["status"] == "collected"

def test_removing_a_manual_mark_leaves_true_platform_completion_intact(hub):
    aid, row = seed(hub, text="合成：您的快件已由【自提柜】签收。", when=LATE)
    assert row["status"] == "collected" and not row["manual_collected"]
    assert hub.set_collected(row["id"], True) and hub.parcels()[0]["manual_collected"]
    assert hub.set_collected(row["id"], False)
    after = hub.parcels()[0]
    assert after["status"] == "collected" and not after["manual_collected"] and after["collected_at"] == LATE


def test_completed_parcel_does_not_keep_a_review_warning_caused_only_by_old_codes(hub):
    aid, _ = seed(hub)
    other = hub.add_account("cainiao", "合成第二来源")["id"]
    hub.success(other, SyncResult([Parcel("SYNTHETIC_SECOND", tracking_number=TRACK, carrier="中通", status="pending",
        pickup_code="SYNTHETIC_OTHER_CODE", events=[{"time": EARLY, "text": "合成：快件暂存合成驿站待领取。"}])]))
    before = hub.parcels()[0]
    assert before["pickup_code_conflict"] and before["needs_review"]
    supplement(hub, aid, before, [{"time": LATE, "text": "合成：收件人已从合成柜取走。"}])
    after = hub.parcels()[0]
    assert after["status"] == "collected" and not after["pickup_code_conflict"] and not after["needs_review"]
    assert len(after["pickup_code_sources"]) == 2
    assert all(not s["eligible"] and not s["fallback_eligible"] for s in after["pickup_code_sources"])
