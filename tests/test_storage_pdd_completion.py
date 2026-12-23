"""Synthetic PDD legacy signed-node projection; no live data or network."""
import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store

SOURCE = "parcel:SYNTHETIC_ORDER:SYNTHETIC_WAYBILL"
TRACK = "SYNTHETIC_WAYBILL"
SIGN_TIME = "2026-03-10 15:08:00"


@pytest.fixture
def hub(tmp_path):
    store = Store(tmp_path)
    yield store
    store.db.close()


def parcel(**changes):
    values = dict(source_id=SOURCE, order_id="SYNTHETIC_ORDER", record_kind="parcel", tracking_number=TRACK,
                  carrier="极兔", status="pending", pickup_code="SYNTHETIC-OLD", status_raw="合成：包裹已签收！（凭取件码）",
                  updated_at=SIGN_TIME, events=[{"text": "合成：包裹已签收！（凭取件码）", "time": SIGN_TIME}])
    values.update(changes)
    return Parcel(**values)


def seed(hub, value=None, provider="pdd"):
    aid = hub.add_account(provider, "合成账号")["id"]
    hub.save_credentials(aid, {"account_id": aid, "generation": 1})
    hub.success(aid, SyncResult([value or parcel()]))
    return aid


def test_legacy_signed_plus_old_code_repairs_immediately_without_requery_or_cipher_rewrite(hub):
    aid = seed(hub)
    before = dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0])
    credentials = dict(hub.query("SELECT credentials,credentials_version FROM accounts WHERE id=?", (aid,))[0])
    result = hub.parcels()[0]
    assert result["status"] == "collected" and result["pickup_code"] == "" and result["pickup_code_source"] is None
    assert result["updated_at"] == result["collected_at"] == SIGN_TIME
    assert result["events"][0]["text"] == "合成：包裹已签收！（凭取件码）"
    assert result["sources"][0]["status"] == "collected"
    assert dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0]) == before
    assert dict(hub.query("SELECT credentials,credentials_version FROM accounts WHERE id=?", (aid,))[0]) == credentials
    assert hub.decode(before["payload"])["status"] == "pending"  # Original source remains untouched.


@pytest.mark.parametrize("text", [
    "合成：已签收（驿站代收）", "合成：签收人：前台", "合成：服务站已签收，请领取",
    "合成：包裹已签收，暂存代收点", "合成：尚未签收", "合成：非本人签收",
    "合成：等待本人签收", "合成：快递员已取出包裹，继续派送", "合成：配送员已领取快件",
    "合成：签收成功（驿站代收）", "合成：签收成功（自提柜暂存）",
])
def test_legacy_proxy_negative_and_courier_nodes_do_not_become_recipient_completion(hub, text):
    seed(hub, parcel(status_raw=text, events=[{"text": text, "time": SIGN_TIME}]))
    result = hub.parcels()[0]
    courier = text in {"合成：快递员已取出包裹，继续派送", "合成：配送员已领取快件"}
    assert result["status"] == ("in_transit" if courier else "pending") and not result["collected_at"]
    assert result["pickup_code"] == ("" if courier else "SYNTHETIC-OLD")


@pytest.mark.parametrize("changes", [
    {"events": []},
    {"events": [{"text": "合成：交易成功", "time": SIGN_TIME}], "status_raw": "合成：交易成功"},
    {"events": [], "order_events": [{"text": "合成：包裹已签收", "time": SIGN_TIME}]},
    {"events": [{"text": "合成：当前状态未提供", "time": "2020-01-01 00:00:00"}]},
])
def test_order_summary_or_old_code_without_real_completion_does_not_reclassify(hub, changes):
    seed(hub, parcel(**changes))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-OLD" and not result["collected_at"]


@pytest.mark.parametrize("provider,expected", [("cainiao","collected"),("fengchao","pending"),("jd","collected")])
def test_real_final_receipt_is_automatic_unless_current_locker_inventory_is_explicit(hub, provider, expected):
    seed(hub, provider=provider)
    result = hub.parcels()[0]
    assert result["status"] == expected and not result["manual_collected"]
    assert result["pickup_code"] == ("SYNTHETIC-OLD" if expected == "pending" else "")
    if expected == "collected":
        assert result["collected_at"] == SIGN_TIME


def test_latest_dated_real_node_controls_completion_not_any_historical_signature(hub):
    signed = {"text": "合成：包裹已签收！（凭取件码）", "time": SIGN_TIME}
    later = {"text": "合成：驿站重新入库，待取件", "time": "2026-03-11 08:00:00"}
    seed(hub, parcel(events=[signed, later], status_raw=later["text"], updated_at=later["time"]))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-OLD"


def test_undated_competing_node_cannot_prove_stored_signature_is_latest(hub):
    seed(hub, parcel(events=[{"text": "合成：包裹已签收", "time": SIGN_TIME}, {"text": "合成：待取件"}]))
    assert hub.parcels()[0]["status"] == "pending"


def test_equal_latest_times_with_conflicting_transport_states_do_not_promote_completion(hub):
    seed(hub, parcel(events=[{"text": "合成：包裹已签收", "time": SIGN_TIME},
                             {"text": "合成：驿站代收，待取件", "time": SIGN_TIME}]))
    assert hub.parcels()[0]["status"] == "pending"


def test_partial_unknown_or_older_pending_does_not_resurrect_code_dominated_legacy_status(hub):
    aid = seed(hub)
    incoming = parcel(status="unknown", status_raw="合成：交易成功", pickup_code="", updated_at="", events=[])
    hub.success(aid, SyncResult([incoming], complete=False))
    result = hub.parcels()[0]
    assert result["status"] == "collected" and result["pickup_code"] == "" and result["collected_at"] == SIGN_TIME
    hub.success(aid, SyncResult([parcel(status_raw="合成：待取件", updated_at="2026-03-09 08:00:00",
        events=[{"text": "合成：待取件", "time": "2026-03-09 08:00:00"}])], complete=False))
    result = hub.parcels()[0]
    assert result["status"] == "collected" and result["pickup_code"] == "" and result["collected_at"] == SIGN_TIME


def test_partial_newer_actual_station_node_prevents_legacy_pending_promotion(hub):
    aid = seed(hub)
    latest = {"text": "合成：驿站重新入库，待取件", "time": "2026-03-11 08:00:00"}
    hub.success(aid, SyncResult([parcel(status_raw=latest["text"], updated_at=latest["time"], events=[latest])], complete=False))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-OLD"


def test_manual_ledger_survives_legacy_status_projection_and_undo(hub):
    seed(hub)
    identity = hub.parcels()[0]["id"]
    assert hub.set_collected(identity, True)
    marked = dict(hub.query("SELECT * FROM overrides WHERE parcel_id=?", (identity,))[0])
    assert hub.parcels()[0]["manual_collected"]
    assert dict(hub.query("SELECT * FROM overrides WHERE parcel_id=?", (identity,))[0]) == marked
    assert hub.set_collected(identity, False)
    result = hub.parcels()[0]
    assert not result["manual_collected"] and result["status"] == "collected" and result["pickup_code"] == ""
    assert hub.query("SELECT collected FROM overrides WHERE parcel_id=?", (identity,))[0]["collected"] == 0


def test_partial_account_alone_does_not_flag_proven_completed_pdd_parcel_for_review(hub):
    aid = seed(hub)
    hub.write("UPDATE accounts SET status='partial' WHERE id=?", (aid,))
    result = hub.parcels()[0]
    assert result["status"] == "collected" and result["account_status"] == "partial"
    assert not result["needs_review"] and result["pickup_code"] == ""


def test_partial_pending_unknown_or_unproven_manual_completion_still_needs_review(hub):
    aid = seed(hub)
    for change in [
        {"status_raw": "合成：驿站待取件", "events": [{"text": "合成：驿站待取件", "time": SIGN_TIME}]},
        {"status": "unknown", "status_raw": "合成：当前状态不明", "events": []},
        {"status": "collected", "status_raw": "合成：本人签收", "collected_at": SIGN_TIME, "events": []},
    ]:
        hub.success(aid, SyncResult([parcel(**change)]))
        hub.write("UPDATE accounts SET status='partial' WHERE id=?", (aid,))
        assert hub.parcels()[0]["needs_review"]


def test_other_account_errors_and_nonpdd_partial_are_not_exempted(hub):
    aid = seed(hub)
    for status in ("upstream_error", "auth_expired", "verification_required", "rate_limited"):
        hub.write("UPDATE accounts SET status=? WHERE id=?", (status, aid))
        assert hub.parcels()[0]["needs_review"]
    hub.write("UPDATE accounts SET provider='cainiao',status='partial' WHERE id=?", (aid,))
    assert hub.parcels()[0]["needs_review"]


def test_proven_pdd_completion_does_not_hide_other_status_conflict_review(hub):
    aid = seed(hub)
    hub.write("UPDATE accounts SET status='partial' WHERE id=?", (aid,))
    other = hub.add_account("cainiao", "合成另一来源")["id"]
    hub.success(other, SyncResult([parcel(source_id="SYNTHETIC_OTHER_SOURCE", status="unknown", events=[],
                                         pickup_code="", status_raw="合成：状态待核对", updated_at="")]))
    result = hub.parcels()[0]
    assert result["status"] == "collected" and result["status_conflict"] and result["needs_review"]


MOVE_TIME = "2026-09-20 14:07:00"
MOVE_TEXT = "合成：您的快件已离开【合成始发网点】，正发往【合成转运中心】"


def moving_legacy(**changes):
    values = dict(status="pending", pickup_code="SYNTHETIC-OLD", location="合成旧取件点", updated_at=MOVE_TIME,
                  status_raw="合成：旧待取状态", events=[
                      {"text": "合成：驿站待取件", "time": "2026-09-19 10:00:00"},
                      {"text": MOVE_TEXT, "time": MOVE_TIME}])
    values.update(changes)
    return parcel(**values)


def test_stored_pending_with_latest_dated_departure_projects_in_transit_without_database_rewrite(hub):
    aid = seed(hub, moving_legacy())
    original = dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0])
    result = hub.parcels()[0]
    assert result["status"] == "in_transit" and result["status_raw"] == MOVE_TEXT
    assert not result["pickup_code"] and not result["location"] and not result["collected_at"]
    assert result["updated_at"] == MOVE_TIME and len(result["events"]) == 2
    assert result["events"][0]["stage"] == "运输中" and result["events"][0]["stage_origin"] == "derived"
    assert dict(hub.query("SELECT payload,seen_at FROM source_parcels WHERE account_id=?", (aid,))[0]) == original
    assert hub.decode(original["payload"])["status"] == "pending"


def test_partial_missing_or_older_station_details_does_not_revive_old_pickup_state(hub):
    aid = seed(hub, moving_legacy())
    for incoming in [parcel(status="unknown", status_raw="合成：交易成功", pickup_code="", location="", updated_at="", events=[]),
                     parcel(status_raw="合成：驿站待取件", updated_at="2026-09-18 10:00:00", events=[
                         {"text": "合成：驿站待取件", "time": "2026-09-18 10:00:00"}])]:
        hub.success(aid, SyncResult([incoming], complete=False))
        result = hub.parcels()[0]
        assert result["status"] == "in_transit" and not result["pickup_code"] and not result["location"]
        assert result["updated_at"] == MOVE_TIME and any(event["text"] == MOVE_TEXT for event in result["events"])


def test_newer_actual_station_arrival_can_follow_and_replace_movement(hub):
    aid = seed(hub, moving_legacy())
    when, text = "2026-09-21 08:00:00", "合成：已到达合成驿站，待取件"
    hub.success(aid, SyncResult([parcel(status="pending", status_raw=text, pickup_code="SYNTHETIC-CURRENT", location="合成新取件点",
        updated_at=when, events=[{"time": when, "text": text}])], complete=False))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-CURRENT" and result["location"] == "合成新取件点"
    assert len(result["events"]) == 3


@pytest.mark.parametrize("ambiguous_time", ["", MOVE_TIME])
def test_missing_or_tied_transport_order_never_forces_movement_or_current_old_code(hub, ambiguous_time):
    seed(hub, moving_legacy(events=[{"text": MOVE_TEXT, "time": MOVE_TIME},
                                   {"text": "合成：驿站待取件", "time": ambiguous_time}]))
    result = hub.parcels()[0]
    assert result["status"] == "unknown" and not result["pickup_code"] and not result["location"]
    assert not result["updated_at"] and len(result["events"]) == 2


def test_manual_collection_ledger_survives_movement_projection_and_undo(hub):
    seed(hub, moving_legacy())
    identity = hub.parcels()[0]["id"]
    assert hub.set_collected(identity, True)
    ledger = dict(hub.query("SELECT * FROM overrides WHERE parcel_id=?", (identity,))[0])
    assert hub.parcels()[0]["manual_collected"] and hub.parcels()[0]["status"] == "collected"
    assert dict(hub.query("SELECT * FROM overrides WHERE parcel_id=?", (identity,))[0]) == ledger
    assert hub.set_collected(identity, False)
    result = hub.parcels()[0]
    assert not result["manual_collected"] and result["status"] == "in_transit" and not result["pickup_code"]


@pytest.mark.parametrize("pdd_polled_last", [True, False])
def test_old_pdd_departure_cannot_override_other_sources_newer_actual_pending(hub, pdd_polled_last):
    pdd = seed(hub, moving_legacy())
    other = hub.add_account("fengchao", "合成丰巢来源")["id"]
    hub.success(other, SyncResult([parcel(source_id="SYNTHETIC_FC", status="pending", status_raw="合成：丰巢柜待取件",
        pickup_code="SYNTHETIC-CURRENT", location="合成当前柜机", updated_at="2026-09-21 10:00:00",
        events=[{"text": "合成：丰巢柜待取件", "time": "2026-09-21 10:00:00"}])]))
    for aid, seen in [(pdd, "2026-10-22T10:00:00Z" if pdd_polled_last else "2026-10-21T10:00:00Z"),
                      (other, "2026-10-21T10:00:00Z" if pdd_polled_last else "2026-10-22T10:00:00Z")]:
        hub.write("UPDATE source_parcels SET seen_at=? WHERE account_id=?", (seen, aid))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-CURRENT"
    assert result["location"] == "合成当前柜机" and result["status_conflict"] and result["needs_review"]
    assert {source["status"] for source in result["sources"]} == {"pending", "in_transit"}


def test_conflicting_current_other_stage_without_actual_time_is_unknown_review(hub):
    seed(hub, moving_legacy())
    other = hub.add_account("fengchao", "合成无时间来源")["id"]
    hub.success(other, SyncResult([parcel(source_id="SYNTHETIC_FC", status_raw="合成：柜机待取件",
        updated_at="2026-10-22T10:00:00Z", events=[{"text": "合成：柜机待取件", "time": ""}])]))
    result = hub.parcels()[0]
    assert result["status"] == "unknown" and result["status_conflict"] and result["needs_review"]
    assert not result["collected_at"]


@pytest.mark.parametrize("provider", ["cainiao", "fengchao", "jd"])
def test_cached_transport_repair_preserves_native_locker_inventory_only(hub, provider):
    seed(hub, moving_legacy(), provider=provider)
    result = hub.parcels()[0]
    assert result["status"] == ("pending" if provider == "fengchao" else "in_transit")
    assert result["pickup_code"] == ("SYNTHETIC-OLD" if provider == "fengchao" else "")


def test_source_node_stage_survives_partial_capture_and_real_status_remains_pending(hub):
    aid = seed(hub, parcel(status_raw="合成：已签收，驿站代收，请领取", events=[
        {"text": "合成：已签收，驿站代收，请领取", "time": SIGN_TIME, "stage": "已签收", "stage_origin": "source"}]))
    hub.success(aid, SyncResult([parcel(status="unknown", status_raw="合成：交易成功", events=[], updated_at="", pickup_code="")], complete=False))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and result["events"][0]["stage"] == "已签收"
    assert result["events"][0]["stage_origin"] == "source" and result["events"][0]["stages"][0]["provider"] == "pdd"


def test_same_event_different_source_labels_preserves_both_stage_provenances(hub):
    text = "合成：已签收，驿站代收，请领取"
    seed(hub, parcel(status_raw=text, events=[{"text": text, "time": SIGN_TIME, "stage": "已签收", "stage_origin": "source"}]))
    other = hub.add_account("cainiao", "合成菜鸟来源")["id"]
    hub.success(other, SyncResult([parcel(source_id="SYNTHETIC_CN", status_raw=text,
        events=[{"text": text, "time": SIGN_TIME, "stage": "待取件", "stage_origin": "source"}])]))
    result = hub.parcels()[0]
    assert result["status"] == "pending" and len(result["events"]) == 1
    assert {(stage["stage"], stage["origin"], stage["provider"]) for stage in result["events"][0]["stages"]} == {
        ("已签收", "source", "pdd"), ("待取件", "source", "cainiao")}


def test_partial_real_absolute_node_resolves_only_the_same_text_and_second_clock(hub):
    text = "合成：快件已离开合成网点，正发往合成转运中心"
    aid = seed(hub, moving_legacy(events=[{"text": text, "time": "今天 14:07:00"}], updated_at="今天 14:07:00"))
    hub.success(aid, SyncResult([moving_legacy(events=[{"text": text, "time": MOVE_TIME}])], complete=False))
    result = hub.parcels()[0]
    assert result["status"] == "in_transit" and len(result["events"]) == 1
    assert result["events"][0]["time"] == MOVE_TIME and not result["pickup_code"]


def test_repeated_clock_across_days_or_different_text_does_not_guess_relative_date(hub):
    text = "合成：驿站待取件"
    aid = seed(hub, moving_legacy(events=[{"text": text, "time": "今天 14:07:00"}], updated_at="今天 14:07:00"))
    incoming = moving_legacy(events=[{"text": text, "time": MOVE_TIME},
        {"text": text, "time": "2026-09-19 14:07:00"}, {"text": MOVE_TEXT, "time": "2026-09-21 15:00:00"}])
    hub.success(aid, SyncResult([incoming], complete=False))
    result = hub.parcels()[0]
    assert result["status"] == "unknown" and any(event["time"] == "今天 14:07:00" for event in result["events"])


@pytest.mark.parametrize("change", ["different_text", "different_clock", "different_stage", "different_status"])
def test_relative_node_match_rejects_changed_text_clock_or_explicit_stage_status(hub, change):
    old_event = {"text": "合成：驿站待取件", "time": "今天 14:07:00"}
    new_event = {"text": old_event["text"], "time": MOVE_TIME}
    if change == "different_text":
        new_event["text"] = "合成：另一个驿站待取件"
    elif change == "different_clock":
        new_event["time"] = "2026-09-20 14:07:01"
    elif change == "different_stage":
        old_event.update(stage="已签收", stage_origin="source")
        new_event.update(stage="待取件", stage_origin="source")
    else:
        old_event["status"], new_event["status"] = "SYNTHETIC-OLD", "SYNTHETIC-NEW"
    aid = seed(hub, moving_legacy(events=[old_event], updated_at="今天 14:07:00"))
    hub.success(aid, SyncResult([moving_legacy(events=[new_event])], complete=False))
    result = hub.parcels()[0]
    assert any(event["time"] == "今天 14:07:00" for event in result["events"])


def test_relative_time_match_never_reads_another_accounts_snapshot(hub):
    text = "合成：驿站待取件"
    first = seed(hub, moving_legacy(events=[{"text": text, "time": "今天 14:07:00"}], updated_at="今天 14:07:00"))
    before = dict(hub.query("SELECT payload FROM source_parcels WHERE account_id=?", (first,))[0])
    second = hub.add_account("pdd", "合成另一独立账号")["id"]
    hub.success(second, SyncResult([moving_legacy(events=[{"text": text, "time": MOVE_TIME}])], complete=False))
    after = dict(hub.query("SELECT payload FROM source_parcels WHERE account_id=?", (first,))[0])
    assert after == before and hub.decode(after["payload"])["events"][0]["time"] == "今天 14:07:00"


def test_relative_node_match_rejects_a_different_complete_waybill():
    from dataclasses import asdict
    from app.storage import _pdd_partial_payload
    old = asdict(moving_legacy(events=[{"text": "合成：驿站待取件", "time": "今天 14:07:00"}]))
    incoming = asdict(moving_legacy(tracking_number="SYNTHETIC_OTHER_WAYBILL",
        events=[{"text": "合成：驿站待取件", "time": MOVE_TIME}]))
    assert _pdd_partial_payload(old, incoming, False) is incoming
def test_display_stage_keeps_transport_signature_separate_from_station_pickup():
    from app.providers.pinduoduo import transport_stage, transport_status
    event = {"status": "SIGNED", "text": "合成代收点：您的快件已投递，收件人凭取件码在合成驿站领取"}
    assert transport_stage(event) == {"stage": "已签收", "stage_origin": "source"}
    assert transport_status(event["text"]) == "pending"
    assert transport_stage({**event, "status": "已签收"}) == {"stage": "已签收", "stage_origin": "source"}
    assert transport_stage({"status": 7, "text": "合成未明确说明的物流事件"}) == {}

def test_pickup_address_requires_actual_pending_instruction_not_transit_city():
    from app.providers.pinduoduo import pickup_location
    assert pickup_location("合成快件已送达丰巢暂存，取件地址:合成小区北门丰巢柜,请及时取件。") == "合成小区北门丰巢柜"
    assert pickup_location("合成快件已离开合成城市，正发往合成中转中心") == ""
    assert pickup_location("合成待取，取件地址:12345678901,请及时取件") == ""
    assert pickup_location("合成快件已取走，取件地址:合成历史驿站") == ""

