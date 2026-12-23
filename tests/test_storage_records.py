"""Synthetic records only; no real accounts, phones, parcels, or network IO."""

from dataclasses import asdict

import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store


@pytest.fixture
def store(tmp_path):
    value = Store(tmp_path)
    yield value
    value.db.close()


def account(store, provider="jd", label="合成账号"):
    return store.add_account(provider, label)["id"]


def save(store, account_id, parcels, *, complete=True, expected_version=None):
    return store.success(account_id, SyncResult(parcels, complete=complete), expected_version)


def parcel(source_id, *, track="SYNTHETIC-WAYBILL", carrier="中通", **values):
    return Parcel(source_id, tracking_number=track, carrier=carrier, **values)


def test_legacy_jd_without_waybill_is_order_projection_without_rewriting_payload(store):
    aid = account(store)
    original = asdict(parcel("100001", track="", status="collected",
                            collected_at="2026-10-21 12:00:00", pickup_code="SYNTHETIC-CODE",
                            events=[{"time": "2026-10-21 10:00:00", "text": "合成订单完成"}]))
    for field in ("record_kind", "order_id", "order_events"):
        original.pop(field)
    encrypted = store.encode(original)
    store.write("INSERT INTO source_parcels(account_id,source_id,payload,seen_at) VALUES(?,?,?,?)",
                (aid, "100001", encrypted, "2026-10-21T01:00:00Z"))
    order = store.orders()[0]
    store.write("INSERT INTO overrides(parcel_id,collected,changed_at) VALUES(?,1,?)",
                (order["id"], "2026-10-22T01:00:00Z"))
    order = store.orders()[0]
    assert store.parcels() == []
    assert order["record_kind"] == "order" and order["order_id"] == "100001"
    assert order["status"] == "unknown" and not order["manual_collected"]
    assert order["events"] == [] and order["order_events"][0]["text"] == "合成订单完成"
    assert order["collected_at"] == order["pickup_code"] == ""
    assert store.query("SELECT payload FROM source_parcels")[0]["payload"] == encrypted


def test_cainiao_fengchao_without_tracking_remain_distinct_parcels(store):
    for provider in ("cainiao", "fengchao"):
        save(store, account(store, provider), [parcel("SYNTHETIC", track="", status="pending",
                                                    pickup_code="SYNTHETIC-SAME-CODE")])
    assert len(store.parcels()) == 2 and store.orders() == []


def test_jd_waybill_without_events_stays_parcel_even_if_kind_is_incorrect(store):
    save(store, account(store), [parcel("100002", record_kind="order", order_id="100002")])
    assert len(store.parcels()) == 1 and store.orders() == []
    assert store.parcels()[0]["events"] == []


def test_order_lifecycle_is_separate_from_transport_events(store):
    save(store, account(store), [parcel("100003", order_id="100003",
         events=[{"time": "2026-10-21 12:00:00", "text": "合成运输事件"}],
         order_events=[{"time": "2026-10-21 10:00:00", "text": "合成下单事件"}])])
    item = store.parcels()[0]
    assert [e["text"] for e in item["events"]] == ["合成运输事件"]
    assert [e["text"] for e in item["order_events"]] == ["合成下单事件"]


def test_full_single_to_multiple_packages_supersedes_old_source_without_erasing_history(store):
    aid = account(store)
    save(store, aid, [parcel("100004", order_id="100004", status="collected")])
    old_payload = store.query("SELECT payload FROM source_parcels")[0]["payload"]
    save(store, aid, [parcel("100004:package:A", track="SYNTHETIC-A", order_id="100004"),
                      parcel("100004:package:B", track="SYNTHETIC-B", order_id="100004")])
    assert len(store.parcels()) == 2
    old = store.query("SELECT payload,superseded FROM source_parcels WHERE source_id=?", ("100004",))[0]
    assert old["superseded"] == 1 and old["payload"] == old_payload
    assert store.decode(old["payload"])["status"] == "collected"
    save(store, aid, [parcel("100004", order_id="100004")])
    assert [p["source_id"] for p in store.parcels()] == ["100004"]
    assert store.query("SELECT superseded FROM source_parcels WHERE source_id=?", ("100004",))[0]["superseded"] == 0


def test_legacy_numeric_source_id_can_be_replaced_by_explicit_order(store):
    aid = account(store)
    save(store, aid, [parcel("100005")])
    save(store, aid, [parcel("100005:package:A", track="SYNTHETIC-A", order_id="100005")])
    assert [p["source_id"] for p in store.parcels()] == ["100005:package:A"]


def test_partial_and_failed_sync_do_not_supersede_old_sources(store):
    aid = account(store)
    save(store, aid, [parcel("100006", order_id="100006")])
    save(store, aid, [parcel("100006:package:A", track="SYNTHETIC-A", order_id="100006")], complete=False)
    store.failure(aid, "upstream_error", "合成失败")
    assert len(store.parcels()) == 2
    assert all(row["superseded"] == 0 for row in store.query("SELECT superseded FROM source_parcels"))


def test_stale_generation_cannot_retire_or_add_records(store):
    aid = account(store)
    save(store, aid, [parcel("100007", order_id="100007")])
    store.save_credentials(aid, {"synthetic": "new-session"})
    assert not save(store, aid, [parcel("100007:package:A", order_id="100007")], expected_version=0)
    assert [p["source_id"] for p in store.parcels()] == ["100007"]
    assert store.query("SELECT superseded FROM source_parcels")[0]["superseded"] == 0


def test_outside_window_orders_and_other_accounts_are_never_superseded(store):
    aid, other = account(store), account(store)
    save(store, aid, [parcel("100008", order_id="100008"),
                      parcel("100009", track="SYNTHETIC-OLDER", order_id="100009")])
    save(store, other, [parcel("100008", track="SYNTHETIC-OTHER", order_id="100008")])
    save(store, aid, [parcel("100008:package:A", track="SYNTHETIC-A", order_id="100008")])
    active = {p["tracking_number"] for p in store.parcels()}
    assert active == {"SYNTHETIC-OLDER", "SYNTHETIC-OTHER", "SYNTHETIC-A"}
    assert next(p for p in store.parcels() if p["source_id"] == "100009")["absent"]


def test_new_record_without_explicit_order_id_does_not_authorize_retirement(store):
    aid = account(store)
    save(store, aid, [parcel("100010")])
    save(store, aid, [parcel("100010:package:A", track="SYNTHETIC-A")])
    assert len(store.parcels()) == 2


def test_invalid_new_source_rolls_back_absence_and_retirement(store):
    aid = account(store)
    save(store, aid, [parcel("100013", order_id="100013")])
    with pytest.raises(ValueError):
        save(store, aid, [parcel("", order_id="100013")])
    row = store.query("SELECT absent,superseded FROM source_parcels")[0]
    assert row == {"absent": 0, "superseded": 0}


def test_account_parcel_count_excludes_order_only_records(store):
    aid = account(store)
    save(store, aid, [parcel("100014", order_id="100014"),
                      parcel("100015", track="", order_id="100015", record_kind="order")])
    assert store.account(aid)["parcel_count"] == 1


def test_non_jd_records_are_not_superseded_by_order_id(store):
    aid = account(store, "fengchao")
    save(store, aid, [parcel("SYNTHETIC-OLD", order_id="100011")])
    save(store, aid, [parcel("SYNTHETIC-NEW", track="SYNTHETIC-NEW", order_id="100011")])
    assert len(store.parcels()) == 2


def test_old_database_superseded_column_migrates_without_losing_records(tmp_path):
    original = Store(tmp_path)
    aid = account(original)
    save(original, aid, [parcel("100012")])
    original.db.execute("ALTER TABLE source_parcels DROP COLUMN superseded")
    original.db.commit()
    original.db.close()
    migrated = Store(tmp_path)
    try:
        assert migrated.query("SELECT superseded FROM source_parcels")[0]["superseded"] == 0
        assert len(migrated.parcels()) == 1
    finally:
        migrated.db.close()


def test_batch_phone_normalization_and_deduplication(store):
    result = store.import_phones([{"phone": "+8619900000001", "owner": "合成家人"},
                                 {"phone": "19900000001", "owner": "合成家人"}])
    assert result == {"ok": True, "created": 1, "updated": 0, "unchanged": 0,
                      "duplicates": 1, "row_errors": []}
    assert store.query("SELECT phone FROM phones") == [{"phone": "19900000001"}]


def test_batch_existing_owner_conflict_is_atomic_and_errors_contain_no_phone(store):
    store.import_phones([{"phone": "19900000001", "owner": "合成原家人"}])
    result = store.import_phones([{"phone": "19900000002", "owner": "合成新家人"},
                                 {"phone": "19900000001", "owner": "合成冲突家人"}])
    assert not result["ok"] and result["created"] == result["updated"] == 0
    assert result["row_errors"][0]["row"] == 2
    assert "19900000001" not in str(result)
    assert store.query("SELECT owner FROM phones") == [{"owner": "合成原家人"}]


def test_batch_internal_owner_conflict_is_atomic(store):
    result = store.import_phones([{"phone": "19900000001", "owner": "合成甲"},
                                 {"phone": "+8619900000001", "owner": "合成乙"}])
    assert not result["ok"] and store.query("SELECT id FROM phones") == []


def test_invalid_or_masked_phone_does_not_allow_any_valid_row_to_write(store):
    result = store.import_phones([{"phone": "19900000001", "owner": "合成家人"},
                                 {"phone": "199****0002", "owner": "合成家人"},
                                 {"phone": "0003", "owner": "合成家人"}])
    assert not result["ok"] and len(result["row_errors"]) == 2
    assert store.query("SELECT id FROM phones") == []
    assert "199****0002" not in str(result)


def test_phone_import_rejects_non_ascii_digits(store):
    result = store.import_phones([{"phone": "1９９０００００００１", "owner": "合成家人"}])
    assert not result["ok"] and store.query("SELECT id FROM phones") == []


def test_same_owner_note_upsert_and_omitted_note_preserves_existing(store):
    store.import_phones([{"phone": "19900000001", "owner": "合成家人", "note": "合成旧备注"}])
    result = store.import_phones([{"phone": "19900000001", "owner": "合成家人", "note": "合成新备注"}])
    assert result["updated"] == 1
    result = store.import_phones([{"phone": "19900000001", "owner": "合成家人"}])
    assert result["unchanged"] == 1
    assert store.query("SELECT note FROM phones") == [{"note": "合成新备注"}]


def test_batch_limit_and_input_validation_are_atomic(store):
    rows = [{"phone": f"199{i:08d}", "owner": "合成家人"} for i in range(1, 102)]
    assert not store.import_phones(rows)["ok"]
    assert store.query("SELECT id FROM phones") == []
    assert store.import_phones(rows[:100])["created"] == 100
    assert not store.import_phones([])["ok"]
    assert not store.import_phones("synthetic-invalid")["ok"]


def test_legacy_plus86_phone_is_updated_without_duplicate(store):
    store.write("INSERT INTO phones(id,owner,phone,note) VALUES(?,?,?,?)",
                ("synthetic-id", "合成家人", "+8619900000001", "合成备注"))
    result = store.import_phones([{"phone": "19900000001", "owner": "合成家人"}])
    assert result["updated"] == 1
    assert store.query("SELECT id,phone FROM phones") == [{"id": "synthetic-id", "phone": "19900000001"}]


def test_cross_source_timeline_is_merged_normalized_deduplicated_and_attributed(store):
    cn, fc = account(store, "cainiao", "合成菜鸟"), account(store, "fengchao", "合成丰巢")
    save(store, cn, [parcel("CN", events=[
        {"time": "2026-10-21 09:00:00", "description": "合成运输"},
        {"time": "2026-10-21T02:00:00Z", "context": "合成入柜"},
    ])])
    save(store, fc, [parcel("FC", events=[
        {"time": "2026-10-21 10:00:00", "desc": "合成入柜"},
        {"at": "2026-10-21 11:00:00", "text": "合成取件"},
    ])])
    item = store.parcels()[0]
    assert [e["text"] for e in item["events"]] == ["合成取件", "合成入柜", "合成运输"]
    assert item["events"][1]["sources"] == [
        {"provider": "cainiao", "label": "合成菜鸟"},
        {"provider": "fengchao", "label": "合成丰巢"},
    ]


def test_invalid_event_times_are_preserved_stably_and_never_replaced_with_seen_at(store):
    cn, fc = account(store, "cainiao"), account(store, "fengchao")
    save(store, cn, [parcel("CN", events=[{"time": "昨天", "text": "合成未知日期A"}])])
    save(store, fc, [parcel("FC", events=[{"time": "", "text": "合成未知日期B"},
                                         {"time": 0, "text": "合成零时间"}])])
    before = store.parcels()[0]["events"]
    store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=?", ("2026-10-25T00:00:00Z", cn))
    after = store.parcels()[0]["events"]
    assert before == after
    assert [e["time"] for e in after] == ["昨天", "", "0"]


@pytest.mark.parametrize("alias", ["j&t", "jt", "极兔快递", "极兔速递"])
def test_jt_aliases_merge_cross_account_same_waybill(store, alias):
    first, second = account(store, "cainiao"), account(store, "jd")
    save(store, first, [parcel("CN", track=" synthetic- abc ", carrier=alias)])
    save(store, second, [parcel("JD", track="SYNTHETIC-ABC", carrier="极兔")])
    assert len(store.parcels()) == 1 and len(store.parcels()[0]["sources"]) == 2


def test_explicit_different_carriers_same_number_do_not_merge(store):
    first, second = account(store, "cainiao"), account(store, "fengchao")
    save(store, first, [parcel("CN", carrier="中通")])
    save(store, second, [parcel("FC", carrier="顺丰")])
    assert len(store.parcels()) == 2
