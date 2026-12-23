"""Synthetic source-label and short-response regressions; no household data."""
from copy import deepcopy

import pytest

from app.providers.base import Parcel, SyncResult
from app.providers.cainiao import CainiaoProvider
from app.providers.pinduoduo import transport_event_status, transport_state_event
from app.mobile_feed import build_mobile_feed
from app.storage import Store

T1, T2, T3 = "2026-10-01 08:00:00", "2026-10-01 12:00:00", "2026-10-02 08:00:00"
TRACK = "SYNTHETIC_FULL_TRACE_WAYBILL"


def parsed(text, *, label="已签收", code="SIGN", when=T2):
    return CainiaoProvider._trace_events({"result": [{"mailNo": TRACK, "detailList": [{
        "ocurrTimeStr": when, "standerdDesc": text, "statusDesc": label,
        "status": code, "privateUnrelated": "SYNTHETIC_PRIVATE_FIELD",
    }]}]}, TRACK)


def test_station_signature_label_and_pickup_instruction_are_both_retained():
    text = "合成：【代收点】您的快件已投递，收件人凭取件码在【合成驿站】领取"
    event, = parsed(text)
    assert event["text"] == text and event["time"] == T2
    assert event["stage"] == "已签收" and event["stage_origin"] == "source"
    assert transport_event_status(event) == "pending"
    assert "privateUnrelated" not in event


def test_explicit_source_withdrawal_is_not_lost_when_body_has_no_state_words():
    event, = parsed("合成：柜机记录已更新", label="已领取")
    assert event["stage"] == "已领取" and event["stage_origin"] == "source"
    assert transport_event_status(event) == "collected"


def test_courier_transport_label_does_not_turn_bare_pickup_into_recipient_collection():
    event, = parsed("合成：快件已取件", label="运输中", code="TRANSPORT")
    assert event["stage"] == "运输中" and event["state_scope"] == "courier_collection"
    assert transport_event_status(event) == "in_transit"


def test_courier_transport_bare_pickup_source_label_is_not_personal_withdrawal():
    event, = parsed("合成：包裹信息已更新", label="已取件", code="TRANSPORT")
    assert event["stage"] == "已取件" and event["state_scope"] == "courier_collection"
    assert transport_event_status(event) == "in_transit"


@pytest.fixture
def source(tmp_path):
    store = Store(tmp_path)
    account = store.add_account("cainiao", "合成轨迹账号")["id"]
    parcel = Parcel("SYNTHETIC_SOURCE", tracking_number=TRACK, carrier="合成快递", status="pending",
                    status_raw="AGENT_SIGN", updated_at=T1, location="合成驿站",
                    events=[{"time": T1, "text": "合成：驿站待取件"}])
    store.success(account, SyncResult([parcel]))
    yield store, account, parcel
    store.db.close()


def test_shorter_trace_cannot_revive_a_real_withdrawal_but_later_reopen_can(source):
    store, account, parcel = source
    waiting = {"time": T1, "text": "合成：驿站待取件"}
    withdrawal = {"time": T2, "text": "合成：您的快件已取走"}
    assert store.save_trace(account, parcel.source_id, [waiting, withdrawal], 0)
    assert store.parcels()[0]["status"] == "collected"
    assert store.save_trace(account, parcel.source_id, [waiting], 0)
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == T2
    assert not row["pickup_code"] and not row["manual_collected"]
    assert len(store.trace_cache(account, parcel.source_id)["events"]) == 2
    reopen = {"time": T3, "text": "合成：已撤销签收，重新派送，驿站待取件"}
    assert store.save_trace(account, parcel.source_id, [reopen], 0)
    row = store.parcels()[0]
    assert row["status"] == "pending" and not row["collected_at"]
    assert len(row["events"]) == 3


def test_new_source_label_coalesces_old_label_less_copy_and_survives_mobile_export(source):
    store, account, parcel = source
    text = "合成：柜机记录已更新"
    assert store.save_trace(account, parcel.source_id, [{"time": T2, "text": text}], 0)
    assert store.save_trace(account, parcel.source_id, parsed(text, label="已领取"), 0)
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == T2
    assert sum(e["time"] == T2 and e["text"] == text for e in row["events"]) == 1
    feed = build_mobile_feed({"parcels": [row], "accounts": [], "phones": []})
    assert feed["parcels"][0]["status"] == "collected"
    event = next(e for e in feed["parcels"][0]["events"] if e["time"] == T2)
    assert any(s["stage"] == "已领取" and s["origin"] == "source" for s in event["stages"])


def test_failed_generation_and_empty_trace_preserve_original_cache(source):
    store, account, parcel = source
    assert store.save_trace(account, parcel.source_id, parsed("合成：已签收"), 0)
    before = store.trace_cache(account, parcel.source_id)
    assert not store.save_trace(account, parcel.source_id, [{"time": T3, "text": "合成：等待领取"}], 99)
    with pytest.raises(ValueError):
        store.save_trace(account, parcel.source_id, [], 0)
    assert store.trace_cache(account, parcel.source_id) == before


@pytest.mark.parametrize("changed", [{"tracking_number": "SYNTHETIC_NEW_WAYBILL"}, {"carrier": "合成另一快递"}])
def test_source_id_reuse_cannot_carry_previous_shipments_withdrawal(source, changed):
    from dataclasses import replace
    store, account, parcel = source
    assert store.save_trace(account, parcel.source_id, [{"time": T2, "text": "合成：您的快件已取走"}], 0)
    assert store.parcels()[0]["status"] == "collected"
    new_parcel = replace(parcel, **changed)
    assert store.success(account, SyncResult([new_parcel]))
    assert store.trace_cache(account, parcel.source_id) is None
    assert store.save_trace(account, parcel.source_id, [{"time": T1, "text": "合成：驿站待取件"}], 0)
    row = store.parcels()[0]
    assert row["status"] == "pending" and not row["collected_at"]
    assert all("已取走" not in e["text"] for e in row["events"])


def test_known_carrier_alias_change_preserves_same_shipment_history(source):
    from dataclasses import replace
    store, account, parcel = source
    parcel = replace(parcel, carrier="中通快递")
    store.success(account, SyncResult([parcel]))
    store.save_trace(account, parcel.source_id, [{"time": T2, "text": "合成：您的快件已取走"}], 0)
    before = store.trace_cache(account, parcel.source_id)
    store.success(account, SyncResult([replace(parcel, carrier="zto")]))
    assert store.trace_cache(account, parcel.source_id) == before
    assert store.parcels()[0]["status"] == "collected"


def test_duplicate_same_waybill_envelopes_require_identical_nonempty_trace_evidence():
    nodes = [{"time": T1, "desc": "合成：驿站待取件", "statusDesc": "待取件"},
             {"time": T2, "desc": "合成：您的快件已取走", "statusDesc": "已领取"}]
    first = {"mailNo": TRACK, "detailList": nodes}
    second = {"mailNo": TRACK.lower(), "detailList": list(reversed(nodes))}
    expected = CainiaoProvider._trace_events({"result": [first]}, TRACK)
    assert CainiaoProvider._trace_events({"result": [first, second]}, TRACK) == expected
    assert transport_state_event(expected)["status"] == "collected"
    changed = deepcopy(second)
    changed["detailList"] = nodes[:1]
    from app.providers.base import ProviderError
    for incompatible in (changed, {"mailNo": "SYNTHETIC_OTHER_WAYBILL", "detailList": nodes},
                         {"detailList": nodes}, {"mailNo": TRACK, "detailList": []}):
        with pytest.raises(ProviderError) as caught:
            CainiaoProvider._trace_events({"result": [first, incompatible]}, TRACK)
        assert caught.value.kind == "schema"


@pytest.mark.parametrize("bad_number", ["SYNTHETIC_OTHER_WAYBILL", False, {"unsafe": TRACK}])
def test_node_number_cannot_override_correct_outer_waybill(bad_number):
    from app.providers.base import ProviderError
    with pytest.raises(ProviderError) as caught:
        CainiaoProvider._trace_events({"mailNo": TRACK, "detailList": [{
            "time": T2, "desc": "合成：已领取", "mailNo": bad_number,
        }]}, TRACK)
    assert caught.value.kind == "schema"


@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_source_labels_never_choose_collection_by_response_order(source, reverse):
    store, account, parcel = source
    nodes = [{"time": T2, "desc": "合成：柜机记录已更新", "statusDesc": label}
             for label in ("已领取", "待领取")]
    if reverse:
        nodes.reverse()
    events = CainiaoProvider._trace_events({"mailNo": TRACK, "detailList": nodes}, TRACK)
    assert len(events) == 2
    assert transport_state_event(events) is None
    assert store.save_trace(account, parcel.source_id, events, 0)
    row = store.parcels()[0]
    assert row["status"] == "pending" and not row["collected_at"]
    latest = next(e for e in row["events"] if e["time"] == T2)
    assert {s["stage"] for s in latest["stages"]} == {"已领取", "待领取"}
