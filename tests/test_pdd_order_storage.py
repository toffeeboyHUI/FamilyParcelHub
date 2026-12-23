"""Synthetic PDD order replacement; never infer a relation from source IDs."""
import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store


@pytest.fixture
def store(tmp_path):
    value = Store(tmp_path)
    yield value
    value.db.close()


def old_order(source_id="order:SYNTHETIC_ORDER", order_id="SYNTHETIC_ORDER"):
    return Parcel(source_id, record_kind="order", order_id=order_id, status="unknown",
                  order_events=[{"time": "2026-08-20 08:00", "text": "合成订单已支付"}])


def physical(source_id="parcel:SYNTHETIC_ORDER:SYNTHETIC_WAYBILL"):
    return Parcel(source_id, tracking_number="SYNTHETIC_WAYBILL", record_kind="parcel",
                  order_id="SYNTHETIC_ORDER", status="in_transit")


def test_complete_explicit_pdd_waybill_retires_only_old_order_projection(store):
    account = store.add_account("pdd", "合成拼多多账号")["id"]
    store.success(account, SyncResult([old_order()]))
    encrypted = store.query("SELECT payload FROM source_parcels")[0]["payload"]
    store.success(account, SyncResult([physical()]))
    assert len(store.parcels()) == 1 and not store.orders()
    old = store.query("SELECT payload,superseded FROM source_parcels WHERE source_id=?", (old_order().source_id,))[0]
    assert old["superseded"] == 1 and old["payload"] == encrypted
    assert store.decode(encrypted)["status"] == "unknown"


def test_partial_pdd_capture_never_retires_old_order(store):
    account = store.add_account("pdd", "合成拼多多账号")["id"]
    store.success(account, SyncResult([old_order()]))
    store.success(account, SyncResult([physical()], complete=False))
    assert len(store.orders()) == len(store.parcels()) == 1
    assert all(not row["superseded"] for row in store.query("SELECT superseded FROM source_parcels"))


def test_pdd_never_uses_jd_numeric_source_id_relation(store):
    account = store.add_account("pdd", "合成拼多多账号")["id"]
    store.success(account, SyncResult([old_order("1000001", "")]))
    new = physical()
    new.order_id = "1000001"
    store.success(account, SyncResult([new]))
    assert len(store.orders()) == 1
    assert store.query("SELECT superseded FROM source_parcels WHERE source_id='1000001'")[0]["superseded"] == 0


def test_pdd_new_order_only_does_not_retire_known_physical_shipment(store):
    account = store.add_account("pdd", "合成拼多多账号")["id"]
    store.success(account, SyncResult([physical()]))
    store.success(account, SyncResult([old_order()]))
    assert len(store.orders()) == len(store.parcels()) == 1
    assert all(not row["superseded"] for row in store.query("SELECT superseded FROM source_parcels"))


def test_pdd_replacement_is_account_scoped_and_does_not_retire_other_parcels(store):
    first = store.add_account("pdd", "合成账号甲")["id"]
    second = store.add_account("pdd", "合成账号乙")["id"]
    store.success(first, SyncResult([old_order(), physical("old-physical")]))
    store.success(second, SyncResult([old_order()]))
    store.success(first, SyncResult([physical()]))
    assert len(store.orders()) == 1 and store.orders()[0]["account_id"] == second
    assert store.query("SELECT superseded FROM source_parcels WHERE source_id='old-physical'")[0]["superseded"] == 0
