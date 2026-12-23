"""Synthetic display numbers never turn login identity into recipient identity."""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import Parcel, SyncResult


@pytest.fixture
def case(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN",
                "HUB_TRUSTED_LAN_CIDRS", "HUB_TRUSTED_LAN_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    app = create_app(tmp_path / "synthetic", {}, scheduler=False)
    store = app.state.store
    client = TestClient(app)
    client.post("/api/session", json={"code": store.access_code})
    yield store, client
    store.db.close()


def source(store, provider, *, phone="19000000201", origin="", login="19000000101", tracking="SYNTHETIC-PHONE-001"):
    account = store.add_account(provider, "SYNTHETIC_ACCOUNT", phone=login)["id"]
    store.save_credentials(account, {"token": "SYNTHETIC_PRIVATE_SESSION"})
    store.success(account, SyncResult([Parcel(
        "SYNTHETIC_SOURCE", tracking, "中通", "pending", phone=phone, phone_origin=origin)]))
    return account


def add_phone(store, client, phone, owner="SYNTHETIC_FAMILY"):
    assert client.post("/api/phones", json={"phone": phone, "owner": owner}).status_code == 200
    return next(row["id"] for row in store.query("SELECT id,phone FROM phones") if row["phone"] == phone)


def test_exact_recipient_can_be_revealed_but_store_and_report_stay_masked(case):
    store, client = case
    recipient = add_phone(store, client, "19000000201")
    source(store, "cainiao")
    dashboard = client.get("/api/dashboard").json()
    parcel = dashboard["parcels"][0]
    assert parcel["phone"] == "190••••0201"
    assert parcel["phone_full"] == "19000000201" and parcel["phone_display_kind"] == "recipient"
    assert parcel["recipient_phone_ids"] == [recipient]
    assert "SYNTHETIC_PRIVATE_SESSION" not in json.dumps(dashboard)
    for original in (store.parcels()[0], store.mobile_report_snapshot()["parcels"][0]):
        assert original["phone"] == "190••••0201" and "phone_full" not in original


@pytest.mark.parametrize("provider,phone,origin", [
    ("fengchao", "19000000101", "account"), ("pdd", "", ""),
])
def test_explicit_account_fallback_is_labeled_account_not_recipient(case, provider, phone, origin):
    store, client = case
    add_phone(store, client, "19000000101")
    source(store, provider, phone=phone, origin=origin)
    parcel = client.get("/api/dashboard").json()["parcels"][0]
    assert parcel["phone_full"] == "19000000101" and parcel["phone_display_kind"] == "account"
    assert parcel["recipient_phone_ids"] == []


@pytest.mark.parametrize("phone", ["190****0101", "190••••0101", "0101", "19000000999"])
def test_mask_or_unregistered_source_is_never_recovered_from_login_or_suffix(case, phone):
    store, client = case
    add_phone(store, client, "19000000101")
    source(store, "cainiao", phone=phone)
    parcel = client.get("/api/dashboard").json()["parcels"][0]
    assert parcel["phone_full"] == "" and parcel["phone_display_kind"] == "platform"
    assert parcel["recipient_phone_ids"] == []


def test_two_distinct_recipient_numbers_with_same_owner_do_not_pick_arbitrary_full_number(case):
    store, client = case
    first = add_phone(store, client, "19000000201")
    second = add_phone(store, client, "19000000202")
    source(store, "cainiao", phone="19000000201")
    source(store, "fengchao", phone="19000000202", origin="recipient")
    parcel = client.get("/api/dashboard").json()["parcels"][0]
    assert set(parcel["recipient_phone_ids"]) == {first, second}
    assert parcel["phone_full"] == "" and parcel["phone_display_kind"] == "ambiguous"


def test_account_full_phone_has_no_credentials_and_guest_cannot_read_it(case):
    store, client = case
    account_id = source(store, "fengchao", phone="19000000101", origin="account")
    account = next(a for a in client.get("/api/dashboard").json()["accounts"] if a["id"] == account_id)
    assert account["phone"] == "190••••0101" and account["phone_full"] == "19000000101"
    assert "credentials" not in account and "phone_full" not in store.account(account_id)
    guest = TestClient(client.app, base_url="https://synthetic-outside.example")
    assert guest.get("/api/dashboard").status_code == 401
