"""Family-shared parcel integration fixtures; all identities and numbers synthetic.

These tests do not contact platforms or load private data. A shared Fengchao
account and the recipient's account can legitimately observe the same parcel;
neither the number of accounts nor their login phones establishes extra parcels.
"""
import copy

import httpx
import pytest

from app.providers.base import Parcel, SyncResult
from app.providers.fengchao import FengchaoProvider
from app.storage import Store


TRACK = "SYNTHETIC-FAMILY-SHARED-001"
OTHER_TRACK = "SYNTHETIC-FAMILY-OTHER-002"
SHARED_LOGIN = "19000000001"
OTHER_LOGIN = "19000000002"
RECIPIENT = "19000000003"
VIRTUAL_PHONE = "19000000999"
CODE = "SYNTHETIC-5-12-7"
STORED = "2026-10-22T08:30:00+08:00"


@pytest.fixture
def family(tmp_path):
    store = Store(tmp_path / "synthetic-family-shared")
    result = store.import_phones([
        {"phone": SHARED_LOGIN, "owner": "合成亲友共享账号本人"},
        {"phone": OTHER_LOGIN, "owner": "合成另一登录账号本人"},
        {"phone": RECIPIENT, "owner": "合成实际收件人"},
    ])
    assert result["ok"]
    ids = {row["phone"]: row["id"] for row in store.query("SELECT id,phone FROM phones")}
    shared = store.add_account("fengchao", "合成亲友共享丰巢", "合成共享主号", SHARED_LOGIN)["id"]
    direct = store.add_account("fengchao", "合成实际收件丰巢", "合成另一登录号", OTHER_LOGIN)["id"]
    cainiao = store.add_account("cainiao", "合成菜鸟来源", "合成菜鸟主号", SHARED_LOGIN)["id"]

    def deny_network(request):
        raise AssertionError("Synthetic family merge must never contact a platform")

    with httpx.Client(transport=httpx.MockTransport(deny_network)) as client:
        provider = FengchaoProvider(client)
        common = {"expressId": TRACK, "postId": "FCSYNTHETICINTERNAL00000000001",
                  "code": CODE, "sendTm": STORED, "pickStatusDesc": "待取件"}
        shared_parcel = provider._parcel(
            {**common, "companyName": "ZTO"}, collected=False,
            credentials={"phone": SHARED_LOGIN}, location="合成家庭丰巢柜")
        direct_parcel = provider._parcel(
            {**common, "companyName": "中通快递", "clientMobile": RECIPIENT}, collected=False,
            credentials={"phone": OTHER_LOGIN}, location="合成家庭丰巢柜")
    assert shared_parcel.phone_origin == "account" and direct_parcel.phone_origin == "recipient"
    store.success(shared, SyncResult([shared_parcel]))
    store.success(direct, SyncResult([direct_parcel]))
    yield {"store": store, "shared": shared, "direct": direct, "cainiao": cainiao,
           "phone_ids": ids, "shared_parcel": shared_parcel, "direct_parcel": direct_parcel}
    store.db.close()


def add_cainiao(family, *, tracking=TRACK, carrier="中通速递", phone=VIRTUAL_PHONE):
    parcel = Parcel(
        source_id="SYNTHETIC-CN-ORDER-REFERENCE", tracking_number=tracking, carrier=carrier,
        status="pending", phone=phone, status_raw="待取件", pickup_code="",
        events=[{"time": "2026-10-21 15:00:00", "text": "合成快递已揽收"},
                {"time": "2026-10-22 06:00:00", "text": "合成快递正在派件"}])
    family["store"].success(family["cainiao"], SyncResult([parcel]))
    # Query time is intentionally later than every actual transport event.
    family["store"].write("UPDATE source_parcels SET seen_at=? WHERE account_id=?",
                          ("2026-10-22T09:00:00Z", family["cainiao"]))


@pytest.mark.parametrize("privacy_phone", [VIRTUAL_PHONE, "190****9999"])
def test_two_shared_fengchao_accounts_and_privacy_phone_cainiao_are_one_physical_parcel(family, privacy_phone):
    store = family["store"]
    add_cainiao(family, phone=privacy_phone)
    source_rows = copy.deepcopy(store.query("SELECT * FROM source_parcels ORDER BY account_id,source_id"))
    rows = store.parcels()
    assert len(rows) == 1
    parcel = rows[0]
    assert parcel["tracking_number"] == TRACK and parcel["carrier"] == "中通"
    assert parcel["status"] == "pending" and parcel["pickup_code"] == CODE
    assert parcel["location"] == "合成家庭丰巢柜"
    assert not parcel["pickup_code_conflict"]
    assert {(source["provider"], source["account_id"]) for source in parcel["sources"]} == {
        ("fengchao", family["shared"]), ("fengchao", family["direct"]), ("cainiao", family["cainiao"])}
    assert len(parcel["sources"]) == 3

    # The same valid code from two shared accounts is two pieces of provenance,
    # not a conflict and not a reason to discard one of the accounts.
    code_sources = parcel["pickup_code_sources"]
    assert len(code_sources) == 2
    assert {source["account_id"] for source in code_sources} == {family["shared"], family["direct"]}
    assert all(source["pickup_code"] == CODE and source["eligible"] for source in code_sources)

    # Login fallback and a full or masked privacy number are not household
    # recipient evidence. The other Fengchao source explicitly names the person.
    assert parcel["recipient_phone_ids"] == [family["phone_ids"][RECIPIENT]]
    assert family["phone_ids"][SHARED_LOGIN] not in parcel["recipient_phone_ids"]
    assert family["phone_ids"][OTHER_LOGIN] not in parcel["recipient_phone_ids"]
    assert parcel["owner"] == "合成实际收件人" and not parcel["owner_conflict"]

    # All actual events survive. One shared cabinet event has two true source
    # labels; its real time is not replaced by either account's query time.
    events = parcel["events"]
    assert len(events) == 3
    assert {event["text"] for event in events} == {"丰巢入柜", "合成快递已揽收", "合成快递正在派件"}
    stored = next(event for event in events if event["text"] == "丰巢入柜")
    assert stored["time"] == STORED
    assert {source["label"] for source in stored["sources"]} == {"合成亲友共享丰巢", "合成实际收件丰巢"}
    assert all(source["provider"] == "fengchao" for source in stored["sources"])
    assert all(event["time"] != "2026-10-22T09:00:00Z" for event in events)
    assert {event["time"] for event in events if event["text"] != "丰巢入柜"} == {
        "2026-10-21 15:00:00", "2026-10-22 06:00:00"}

    # One manual action applies to the physical parcel; code display clears
    # without erasing source evidence or rewriting encrypted upstream payloads.
    assert store.set_collected(parcel["id"], True)
    completed = store.parcels()
    assert len(completed) == 1 and completed[0]["manual_collected"]
    assert completed[0]["status"] == "collected" and completed[0]["pickup_code"] == ""
    assert completed[0]["pickup_code_source"] is None
    assert len(completed[0]["sources"]) == 3 and completed[0]["events"] == events
    assert len(completed[0]["pickup_code_sources"]) == 2
    assert store.query("SELECT * FROM source_parcels ORDER BY account_id,source_id") == source_rows


def test_shared_family_accounts_do_not_merge_different_complete_waybills(family):
    add_cainiao(family, tracking=OTHER_TRACK, phone=RECIPIENT)
    rows = family["store"].parcels()
    assert len(rows) == 2
    by_tracking = {row["tracking_number"]: row for row in rows}
    assert len(by_tracking[TRACK]["sources"]) == 2
    assert len(by_tracking[OTHER_TRACK]["sources"]) == 1
    assert by_tracking[TRACK]["pickup_code"] == CODE
    assert by_tracking[OTHER_TRACK]["pickup_code"] == ""
    assert all(source["provider"] == "fengchao" for source in by_tracking[TRACK]["sources"])
    assert by_tracking[OTHER_TRACK]["sources"][0]["provider"] == "cainiao"


def test_same_complete_number_with_conflicting_known_carrier_does_not_merge(family):
    add_cainiao(family, carrier="韵达", phone=RECIPIENT)
    rows = family["store"].parcels()
    assert len(rows) == 2 and {row["carrier"] for row in rows} == {"中通", "韵达"}
    assert all(row["tracking_number"] == TRACK for row in rows)
    fengchao = next(row for row in rows if row["carrier"] == "中通")
    cainiao = next(row for row in rows if row["carrier"] == "韵达")
    assert len(fengchao["sources"]) == 2 and len(cainiao["sources"]) == 1
    assert family["store"].set_collected(fengchao["id"], True)
    current = {row["carrier"]: row for row in family["store"].parcels()}
    assert current["中通"]["manual_collected"] and current["中通"]["pickup_code"] == ""
    assert current["韵达"]["status"] == "pending" and not current["韵达"]["manual_collected"]
