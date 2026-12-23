"""Display-only receipt uncertainty. All evidence and identifiers are synthetic."""
import copy

import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store, pickup_verification


WHEN = "2026-10-20 12:00:00"
OLDER = "2026-10-19 12:00:00"
NEWER = "2026-10-21 12:00:00"
DELIVERED = "合成：【代收点】快件已投递，收件人凭取件码在【合成驿站】领取。"
PROXY = "合成：您的快件已签收（合成驿站代收）。"


def record(**changes):
    value = {"record_kind": "parcel", "status": "pending", "pickup_code": "SYNTHETIC_CODE",
             "location": "合成驿站", "events": [{"time": WHEN, "text": DELIVERED}],
             "seen_at": "2026-10-22T12:00:00Z", "updated_at": "2026-10-22T12:00:00Z",
             "sources": [{"provider": "pdd", "status": "pending", "absent": False}]}
    value.update(changes)
    return value


@pytest.mark.parametrize("text,label", [
    (DELIVERED, "已投递 · 取走待核实"),
    ("合成：已投递至合成驿站，收件人凭提货码领取。", "已投递 · 取走待核实"),
    (PROXY, "代收签收 · 取走待核实"),
    ("合成：合成服务站代收签收成功。", "代收签收 · 取走待核实"),
    ("合成：已签收，签收人：门卫代收。", "代收签收 · 取走待核实"),
    ("合成：快递柜已代收签收。", "柜机代收 · 取走待核实"),
])
def test_latest_explicit_proxy_receipt_is_a_question_not_a_pickup_assertion(text, label):
    value = record(events=[{"time": WHEN, "text": text}])
    before = copy.deepcopy(value)
    hint = pickup_verification(value)
    assert hint == {"kind": "receipt_uncertain", "label": label,
                    "message": "平台已记录代收或投递，尚无明确本人取走记录；请核对，确认后可标记已取。", "event_time": WHEN}
    assert value == before
    assert value["status"] == "pending" and value["pickup_code"] == "SYNTHETIC_CODE"


@pytest.mark.parametrize("changes", [
    {"status": "unknown"}, {"status": "collected"}, {"status": "in_transit"}, {"status": "exception"},
    {"record_kind": "order"}, {"manual_collected": True}, {"absent": True},
    {"status_conflict": True}, {"carrier_conflict": True}, {"owner_conflict": True},
    {"pickup_code_conflict": True}, {"manual_override_needs_review": True},
])
def test_other_states_local_collection_absence_and_conflicting_sources_never_get_hint(changes):
    assert pickup_verification(record(**changes)) is None


@pytest.mark.parametrize("text", [
    "合成：快件已经到达合成驿站，待取件。",
    "合成：已签收，驿站代收，请领取。",
    "合成：已签收，驿站代收，等待取件。",
    "合成：您的快件已离开合成网点，正发往合成转运中心。",
    "合成：正在派送，请准备签收。",
    "合成：您的快件已由本人签收。",
    "合成：收件人已从合成驿站取走。",
    "合成：快递员已取件，离开合成驿站。",
    "合成：快递员已取出合成驿站包裹，继续派送。",
    "合成：驿站尚未签收。",
    "合成：驿站签收失败。",
    "合成：非本人签收，合成驿站代收。",
    "合成：已签收，并非驿站代收。",
    "合成：已签收。",
    "合成：交易成功，订单已完成。",
    "合成：已投递至合成转运中心。",
    "合成：取件码已生成。",
    "合成：您的快件已由【自提柜】签收。",
    "合成：【自提柜】包裹已签收，您的快递已经妥投。",
    "合成：快递柜签收成功。",
    "合成：合成服务站签收成功。",
    "合成：您的快件未由【自提柜】签收。",
    "合成：自提柜签收失败。",
    "合成：快递员已取出快递柜包裹，继续派送。",
])
def test_ordinary_waiting_movement_collection_negative_or_business_text_is_not_uncertain_receipt(text):
    assert pickup_verification(record(events=[{"time": WHEN, "text": text}])) is None


@pytest.mark.parametrize("when", ["", "今天 12:00:00", "昨天 12:00:00", "10-20 12:00:00", "2026-10-20", "2026-02-30 12:00:00", "平台未提供", None, True])
def test_missing_invalid_relative_or_date_only_node_never_borrows_query_time(when):
    assert pickup_verification(record(events=[{"time": when, "text": DELIVERED}])) is None


def test_latest_real_event_wins_independent_of_array_order_and_old_receipt_does_not_trigger():
    older = {"time": OLDER, "text": DELIVERED}
    ordinary = {"time": NEWER, "text": "合成：快件已在合成驿站等待领取。"}
    assert pickup_verification(record(events=[older, ordinary])) is None
    assert pickup_verification(record(events=[ordinary, older])) is None
    hint = pickup_verification(record(events=[{"time": OLDER, "text": "合成：正在运输中"}, {"time": WHEN, "text": DELIVERED}]))
    assert hint["event_time"] == WHEN


@pytest.mark.parametrize("undated_first", [True, False])
def test_mixed_undated_and_dated_transport_cannot_establish_latest_receipt(undated_first):
    unknown = {"time": "", "text": "合成：驿站新的取件状态未提供时间"}
    receipt = {"time": WHEN, "text": DELIVERED}
    assert pickup_verification(record(events=[unknown, receipt] if undated_first else [receipt, unknown])) is None


def test_tied_different_stage_or_different_proxy_receipt_kind_is_left_unannotated():
    assert pickup_verification(record(events=[{"time": WHEN, "text": DELIVERED},
                                              {"time": WHEN, "text": "合成：快件正在派送"}])) is None
    assert pickup_verification(record(events=[{"time": WHEN, "text": DELIVERED}, {"time": WHEN, "text": PROXY}])) is None


@pytest.mark.parametrize("stage", ["待取件", "已取件", "本人签收", "运输中", "派件中"])
def test_conflicting_explicit_source_stage_blocks_receipt_hint(stage):
    assert pickup_verification(record(events=[{"time": WHEN, "text": DELIVERED, "stage": stage, "stage_origin": "source"}])) is None
    assert pickup_verification(record(events=[{"time": WHEN, "text": DELIVERED,
                                               "stages": [{"stage": stage, "origin": "source", "provider": "pdd"}]}])) is None


@pytest.mark.parametrize("health", ["ready", "syncing", "partial", "network_error"])
@pytest.mark.parametrize("status_text", ["待取件", "滞留中"])
def test_present_fc_pending_is_kept_as_explicit_current_pickup_instruction(health, status_text):
    sources = [{"provider": "pdd", "status": "pending", "absent": False},
               {"provider": "fengchao", "status": "pending", "absent": False, "health": health, "status_raw": status_text}]
    assert pickup_verification(record(sources=sources)) is None


def test_absent_fc_does_not_veto_current_receipt_and_partial_alone_does_not_invent_conflict():
    value = record(needs_review=True, sources=[{"provider": "pdd", "status": "pending", "absent": False, "health": "partial"},
                                              {"provider": "fengchao", "status": "pending", "absent": True}])
    assert pickup_verification(value)["kind"] == "receipt_uncertain"


@pytest.fixture
def hub(tmp_path):
    store = Store(tmp_path)
    yield store
    store.db.close()


def seed(hub):
    aid = hub.add_account("pdd", "合成平台账号")["id"]
    hub.save_credentials(aid, {"synthetic": True})
    value = Parcel("SYNTHETIC_SOURCE", tracking_number="SYNTHETIC_WAYBILL", carrier="韵达", status="pending",
                   pickup_code="SYNTHETIC_CODE", location="合成驿站", events=[{"time": WHEN, "text": DELIVERED}])
    hub.success(aid, SyncResult([value], complete=False))
    return aid, value


def test_store_adds_only_projection_metadata_without_writing_original_payload_or_changing_status(hub):
    aid, value = seed(hub)
    original = dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0])
    row = hub.parcels()[0]
    assert row["pickup_verification"]["label"] == "已投递 · 取走待核实"
    assert row["status"] == "pending" and row["pickup_code"] == value.pickup_code and row["location"] == value.location
    assert row["events"][0]["text"] == DELIVERED and row["events"][0]["time"] == WHEN
    assert row["sources"][0]["status"] == "pending"
    assert dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0]) == original
    assert "pickup_verification" not in hub.decode(original["payload"])


def test_local_confirmed_collection_removes_hint_and_undo_restores_only_the_original_question(hub):
    seed(hub)
    identity = hub.parcels()[0]["id"]
    assert hub.set_collected(identity, True)
    row = hub.parcels()[0]
    assert row["manual_collected"] and row["status"] == "collected" and row["pickup_verification"] is None
    assert hub.set_collected(identity, False)
    row = hub.parcels()[0]
    assert row["status"] == "pending" and row["pickup_verification"]["kind"] == "receipt_uncertain"


def test_later_actual_personal_collection_removes_hint_through_existing_state_rules(hub):
    aid, value = seed(hub)
    value.status, value.pickup_code = "collected", ""
    value.collected_at = NEWER
    value.events.append({"time": NEWER, "text": "合成：收件人已在合成驿站取走包裹。"})
    hub.success(aid, SyncResult([value]))
    row = hub.parcels()[0]
    assert row["status"] == "collected" and row["pickup_verification"] is None


def test_final_merged_timeline_suppresses_old_receipt_when_another_source_has_later_waiting(hub):
    seed(hub)
    aid = hub.add_account("cainiao", "合成第二来源")["id"]
    hub.success(aid, SyncResult([Parcel("SYNTHETIC_NEW_WAIT", tracking_number="SYNTHETIC_WAYBILL", carrier="韵达", status="pending",
                                      events=[{"time": NEWER, "text": "合成：快件在合成驿站等待领取。"}])]))
    row = hub.parcels()[0]
    assert len(row["sources"]) == 2 and row["status"] == "pending" and row["pickup_verification"] is None
