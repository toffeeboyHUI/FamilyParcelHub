"""Synthetic two-pass PDD captures; no account sessions or network access."""
import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store

TRACK = "SYNTHETIC_PDD_WAYBILL"
ORDER = "SYNTHETIC_PDD_ORDER"
SOURCE = "parcel:SYNTHETIC_PDD_ORDER:SYNTHETIC_PDD_WAYBILL"


@pytest.fixture
def store(tmp_path):
    value = Store(tmp_path)
    yield value
    value.db.close()


def parcel(**fields):
    values = dict(source_id=SOURCE, tracking_number=TRACK, carrier="中通", order_id=ORDER,
                  status="unknown", record_kind="parcel")
    values.update(fields)
    return Parcel(**values)


def payload(store, aid, source=SOURCE):
    row = store.query("SELECT payload FROM source_parcels WHERE account_id=? AND source_id=?", (aid, source))[0]
    return store.decode(row["payload"])


def account(store, provider="pdd"):
    return store.add_account(provider, "合成测试账号")["id"]


def test_two_partial_list_captures_keep_details_events_status_and_mark_code_stale(store):
    aid = account(store)
    old = parcel(status="pending", pickup_code="SYNTHETIC-005", location="合成当前取件柜", title="合成商品",
                 updated_at="2026-08-21 09:00:00", status_raw="合成已入柜，待取件",
                 events=[{"time": "2026-08-20 08:00:00", "text": "合成揽收"},
                         {"time": "2026-08-21 09:00:00", "text": "合成已入柜"}],
                 order_events=[{"time": "2026-08-19 10:00:00", "text": "合成支付成功"}])
    store.success(aid, SyncResult([old]))
    for incoming in [parcel(status_raw="合成交易成功", order_events=[{"time": "2026-08-22 12:00:00", "text": "合成交易成功"}]), parcel()]:
        assert store.success(aid, SyncResult([incoming], complete=False))
    result = store.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-005"
    assert result["location"] == "合成当前取件柜" and result["title"] == "合成商品"
    assert result["updated_at"] == "2026-08-21 09:00:00"
    assert result["pickup_code_needs_review"] and result["needs_review"]
    assert result["pickup_code_sources"][0]["fallback_eligible"]
    assert not result["pickup_code_sources"][0]["eligible"]
    assert [event["text"] for event in result["events"]] == ["合成已入柜", "合成揽收"]
    assert [event["text"] for event in result["order_events"]] == ["合成交易成功", "合成支付成功"]
    assert len(result["sources"]) == 1 and result["sources"][0]["account_id"] == aid
    assert store.account(aid)["status"] == "partial"


def test_partial_merges_real_nodes_and_equivalent_times_without_query_timestamp(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="in_transit", updated_at="2026-08-20 08:00:00",
                                         events=[{"time": "2026-08-20 08:00:00", "text": "合成揽收"}])]))
    store.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-NEW", status_raw="合成待取件",
                                         updated_at="2026-08-21T01:00:00Z",
                                         events=[{"time": "2026-08-20T00:00:00Z", "description": "合成揽收"},
                                                 {"time": "2026-08-21T01:00:00Z", "text": "合成入柜"},
                                                 {"text": "合成平台未提供节点时间"}])], complete=False))
    result = store.parcels()[0]
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-NEW"
    assert [event["text"] for event in result["events"]] == ["合成入柜", "合成揽收", "合成平台未提供节点时间"]
    assert result["events"][-1]["time"] == ""
    assert all(event["time"] != result["seen_at"] for event in result["events"])


def test_older_transport_node_never_rolls_back_status_code_time_or_location(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="in_transit", location="合成较新转运中心", updated_at="2026-08-22 09:00:00",
                                         status_raw="合成转运中", events=[{"time": "2026-08-22 09:00:00", "text": "合成较新转运"}])]))
    store.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-OBSOLETE", location="合成较旧地点",
                                         updated_at="2026-08-20 09:00:00", status_raw="合成旧待取件",
                                         events=[{"time": "2026-08-20 09:00:00", "text": "合成旧节点"}])], complete=False))
    result = store.parcels()[0]
    assert result["status"] == "in_transit" and result["pickup_code"] == ""
    assert result["updated_at"] == "2026-08-22 09:00:00" and result["location"] == "合成较新转运中心"
    assert len(result["events"]) == 2


def test_new_explicit_collection_clears_code_and_later_partial_never_resurrects_it(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-OLD", updated_at="2026-08-20 08:00:00", status_raw="合成待取件")]))
    store.success(aid, SyncResult([parcel(status="collected", pickup_code="SYNTHETIC-OLD", collected_at="2026-08-21 09:00:00",
                                         updated_at="2026-08-21 09:00:00", status_raw="合成本人已领取",
                                         events=[{"time": "2026-08-21 09:00:00", "text": "合成本人已领取"}])], complete=False))
    assert payload(store, aid)["pickup_code"] == ""
    for incoming in [parcel(), parcel(status="pending", pickup_code="SYNTHETIC-OLD", updated_at="2026-08-20 08:00:00")]:
        store.success(aid, SyncResult([incoming], complete=False))
        result = store.parcels()[0]
        assert result["status"] == "collected" and result["pickup_code"] == ""
        assert result["collected_at"] == "2026-08-21 09:00:00"
        assert payload(store, aid)["pickup_code"] == ""


def test_absent_old_code_is_not_revived_by_partial_source_reappearance(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-ABSENT", status_raw="合成待取件")]))
    store.success(aid, SyncResult([]))
    store.success(aid, SyncResult([parcel()], complete=False))
    assert store.parcels()[0]["pickup_code"] == "" and payload(store, aid)["pickup_code"] == ""


def test_waybill_normalization_and_known_carrier_alias_retain_same_physical_evidence(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="in_transit", carrier="中通快递", events=[{"text": "合成已有运输节点"}])]))
    store.success(aid, SyncResult([parcel(tracking_number="  synthetic_pdd_waybill  ", carrier="ZTO")], complete=False))
    assert store.parcels()[0]["status"] == "in_transit"
    assert payload(store, aid)["events"][0]["text"] == "合成已有运输节点"


def test_order_completion_time_never_displaces_known_transport_state(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="in_transit", updated_at="2026-08-20 08:00:00", status_raw="合成运输中")]))
    store.success(aid, SyncResult([parcel(status="unknown", updated_at="2026-10-22 13:00:00", status_raw="合成交易成功",
                                         order_events=[{"time": "2026-10-22 13:00:00", "text": "合成订单已完成"}])], complete=False))
    result = store.parcels()[0]
    assert result["status"] == "in_transit" and result["updated_at"] == "2026-08-20 08:00:00"
    assert result["status_raw"] == "合成运输中" and result["order_events"][0]["time"] == "2026-10-22 13:00:00"


def test_explicit_undated_code_can_fill_missing_known_pending_instruction(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="pending", updated_at="2026-08-21 09:00:00", status_raw="合成待取件")]))
    store.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-EXPLICIT", location="合成明确取件柜")], complete=False))
    result = store.parcels()[0]
    assert result["pickup_code"] == "SYNTHETIC-EXPLICIT" and result["location"] == "合成明确取件柜"
    assert result["updated_at"] == "2026-08-21 09:00:00" and result["pickup_code_needs_review"]


@pytest.mark.parametrize("collected_at,raw,events,expected", [
    ("2026-08-21 09:00:00", "合成本人已取走", [], "collected"),
    ("", "合成已签收", [{"text": "合成运输已签收"}], "collected"),
    ("2026-08-21 09:00:00", "合成驿站代收已签收", [{"text": "合成驿站代收已签收"}], "unknown"),
    ("2026-08-21 09:00:00", "合成等待本人签收", [], "unknown"),
])
def test_old_collection_protection_requires_physical_recipient_evidence(store, collected_at, raw, events, expected):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="collected", collected_at=collected_at, status_raw=raw, events=events)]))
    store.success(aid, SyncResult([parcel()], complete=False))
    assert store.parcels()[0]["status"] == expected


@pytest.mark.parametrize("station", ["服务站", "驿站", "代收点", "自提点", "快递柜", "丰巢", "门卫", "保安", "前台"])
def test_explicit_proxy_storage_correction_overrides_old_misclassified_collection(store, station):
    aid = account(store)
    receipt = f"合成{station}代收已签收，暂存待领取"
    event = {"time": "2026-08-21 09:00:00", "text": receipt}
    store.success(aid, SyncResult([parcel(status="collected", collected_at=event["time"], updated_at=event["time"],
                                         status_raw=receipt, events=[event])]))
    store.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-ACTUAL-PENDING", updated_at=event["time"],
                                         status_raw=receipt, location="合成实际取件地点", events=[event])], complete=False))
    result = store.parcels()[0]
    assert result["status"] == "pending" and result["collected_at"] == ""
    assert result["pickup_code"] == "SYNTHETIC-ACTUAL-PENDING" and result["location"] == "合成实际取件地点"
    assert result["pickup_code_needs_review"] and len(result["events"]) == 1


def test_explicit_withdrawal_from_locker_is_not_downgraded_as_station_receipt(store):
    aid = account(store)
    receipt = "合成已从丰巢柜取出后签收"
    store.success(aid, SyncResult([parcel(status="collected", collected_at="2026-08-21 10:00:00", status_raw=receipt,
                                         events=[{"time": "2026-08-21 10:00:00", "text": receipt}])]))
    store.success(aid, SyncResult([parcel()], complete=False))
    result = store.parcels()[0]
    assert result["status"] == "collected" and result["pickup_code"] == ""
    assert result["collected_at"] == "2026-08-21 10:00:00"


@pytest.mark.parametrize("changed", [
    {"tracking_number": "SYNTHETIC_DIFFERENT_WAYBILL"}, {"tracking_number": "***1234"},
    {"tracking_number": ""}, {"order_id": "SYNTHETIC_OTHER_ORDER"}, {"order_id": ""}, {"carrier": "顺丰"},
])
def test_partial_identity_mismatch_never_combines_old_details(store, changed):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="pending", pickup_code="SYNTHETIC-NOT-FOR-NEW", events=[{"text": "合成旧件专属轨迹"}])]))
    store.success(aid, SyncResult([parcel(**changed)], complete=False))
    result = payload(store, aid)
    assert result["events"] == [] and result["pickup_code"] == ""


def test_partial_merge_is_account_and_stable_source_scoped(store):
    first, second = account(store), account(store)
    store.success(first, SyncResult([parcel(status="in_transit", events=[{"text": "合成账号甲专属节点"}])]))
    store.success(second, SyncResult([parcel()], complete=False))
    store.success(first, SyncResult([parcel(source_id="different-stable-source")], complete=False))
    assert payload(store, second)["events"] == []
    assert payload(store, first, "different-stable-source")["events"] == []
    assert len(store.query("SELECT * FROM source_parcels")) == 3


@pytest.mark.parametrize("raw", ["合成交易成功", "合成已收货", "合成订单已完成"])
def test_legacy_business_only_collected_can_be_corrected_to_unknown(store, raw):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="collected", status_raw=raw)]))
    store.success(aid, SyncResult([parcel(order_events=[{"time": "", "text": raw}])], complete=False))
    result = store.parcels()[0]
    assert result["status"] == "unknown" and result["collected_at"] == "" and result["pickup_code"] == ""
    assert result["events"] == [] and any(event["text"] == raw for event in result["order_events"])


def test_legacy_business_timestamp_is_not_physical_evidence_and_manual_override_is_independent(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="collected", status_raw="合成交易成功", collected_at="2026-08-21 09:00:00",
                                         events=[{"time": "2026-08-21 09:00:00", "text": "合成订单已完成"}])]))
    identity = store.parcels()[0]["id"]
    assert store.set_collected(identity, True)
    ledger_before = [dict(row) for row in store.query("SELECT * FROM override_events")]
    store.success(aid, SyncResult([parcel(order_events=[{"text": "合成交易成功"}])], complete=False))
    result = store.parcels()[0]
    assert payload(store, aid)["status"] == "unknown" and payload(store, aid)["collected_at"] == ""
    assert result["manual_collected"] and result["status"] == "collected"
    assert result["events"] == []
    assert [dict(row) for row in store.query("SELECT * FROM override_events")] == ledger_before


def test_rotated_credentials_and_generation_guard_remain_in_same_transaction(store):
    aid = account(store)
    store.save_credentials(aid, {"account_id": aid, "generation": 1})
    version = store.account(aid)["credentials_version"]
    store.success(aid, SyncResult([parcel(status="in_transit", events=[{"text": "合成保留节点"}])]), version)
    assert store.success(aid, SyncResult([parcel()], credentials={"account_id": aid, "generation": 2}, complete=False), version)
    assert store.account(aid, secret=True)["credentials"] == {"account_id": aid, "generation": 2}
    assert store.account(aid)["credentials_version"] == version
    store.save_credentials(aid, {"account_id": aid, "generation": 3})
    encrypted_before = store.query("SELECT payload FROM source_parcels")[0]["payload"]
    assert not store.success(aid, SyncResult([parcel(status="collected")], credentials={"account_id": aid, "generation": 0}, complete=False), version)
    assert store.query("SELECT payload FROM source_parcels")[0]["payload"] == encrypted_before
    assert store.account(aid, secret=True)["credentials"]["generation"] == 3


def test_partial_does_not_mutate_trace_cache_or_other_provider_behavior(store):
    aid = account(store)
    store.success(aid, SyncResult([parcel(status="in_transit")]))
    assert store.save_trace(aid, SOURCE, [{"time": "2026-08-20 08:00:00", "text": "合成独立缓存节点"}], 0)
    cached = [dict(row) for row in store.query("SELECT * FROM source_traces")]
    store.success(aid, SyncResult([parcel()], complete=False))
    assert [dict(row) for row in store.query("SELECT * FROM source_traces")] == cached
    other = account(store, "jd")
    store.success(other, SyncResult([parcel(events=[{"text": "合成其他平台既有行为"}])]))
    store.success(other, SyncResult([parcel()], complete=False))
    assert payload(store, other)["events"] == []
