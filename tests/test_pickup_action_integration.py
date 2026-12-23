"""Synthetic Store-to-mobile pickup actions; no real users or upstream calls."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest

import app.storage as storage
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.storage import Store


OLD = "2026-02-01T01:02:03+00:00"
NEW = "2026-02-02T01:02:03+00:00"
PICKUP, RECEIVE = "assistant_pickup", "assistant_receive"
RECEIPT = {"time": "2026-01-01 09:00:00",
           "text": "【代收点】合成包裹已投递，收件人凭取件码在【合成站】领取。"}
WAITING = {"time": "2026-01-01 09:00:00", "text": "合成包裹已暂存至合成站，请及时取件。"}
WITHDRAWN = {"time": "2026-01-01 10:00:00", "text": "合成：收件人已从柜机取走快件。"}
SECRET = "SYNTHETIC_PRIVATE_TEST_ONLY"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "now", lambda: OLD)
    value = Store(tmp_path / "synthetic-pickup-action-integration")
    yield value
    value.db.close()


def account(hub, provider="fengchao"):
    aid = hub.add_account(provider, "合成行动测试账号")["id"]
    assert hub.save_credentials(aid, {"synthetic_token": SECRET}, confirmed=True)
    return aid, hub.account(aid)["credentials_version"]


def item(key="ONE", **changes):
    value = Parcel(source_id="SYNTHETIC_SOURCE_" + key, tracking_number="SYNTHETIC_WAYBILL_" + key,
                   carrier="中通", status="pending", pickup_code="01-02-0034", title="合成商品",
                   location="合成测试柜", status_raw="待取件", updated_at="", events=[])
    return replace(value, **changes)


def sync(hub, aid, rows, *, complete=True):
    assert hub.success(aid, SyncResult(rows, complete=complete),
                       expected_version=hub.account(aid)["credentials_version"])


def scoped_account(hub):
    aid, version = account(hub, "pdd")
    revision = hub.configure_source_scopes(aid, [PICKUP, RECEIVE], expected_version=version)["revision"]
    return aid, version, revision


def scoped_sync(hub, aid, version, revision, rows, *, complete=True, scope=PICKUP):
    return hub.success(aid, SyncResult(rows, complete=complete, source_scope=scope,
                       current_inventory_source_ids=tuple(row.source_id for row in rows)
                       if complete and scope == PICKUP else ()),
                       expected_version=version, expected_scope_revision=revision)


def projections(hub):
    parcels = hub.parcels()
    feed = build_mobile_feed({"parcels": parcels, "phones": [], "accounts": hub.accounts()})
    web = {row["tracking_number"]: row for row in parcels}
    mobile = {row["tracking_number"]: row for row in feed["parcels"]}
    assert set(web) == set(mobile)
    for key, row in web.items():
        assert row["pickup_action"] == mobile[key]["pickup_action"]
        assert row["status"] == mobile[key]["status"]
        assert row["manual_collected"] == mobile[key]["manual_collected"]
    # Includes nested sources as well as selected best parcel fields.
    assert "_pickup_auth_current" not in json.dumps((parcels, feed), ensure_ascii=False)
    assert SECRET not in json.dumps((parcels, feed), ensure_ascii=False)
    return web, mobile


def only(hub):
    web, mobile = projections(hub)
    assert len(web) == 1
    return next(iter(web.values())), next(iter(mobile.values()))


def test_five_action_states_reach_web_and_android_without_rewriting_physical_history(hub):
    native, _ = account(hub)
    ready, missing = item("READY"), item("MISSING", pickup_code="")
    taken = item("NONE", status="collected", pickup_code="", status_raw=WITHDRAWN["text"],
                 events=[WITHDRAWN], updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"])
    sync(hub, native, [ready, missing, taken])
    failed, _ = account(hub)
    sync(hub, failed, [item("REVIEW")])
    assert hub.failure(failed, "network_error", "合成查询失败，保留原记录")
    history, _ = account(hub, "cainiao")
    sync(hub, history, [item("RECORDS", pickup_code="", status_raw="AGENT_SIGN",
                            events=[RECEIPT], updated_at=RECEIPT["time"])])
    raw_before = deepcopy(hub.query("SELECT * FROM source_parcels ORDER BY account_id,source_id"))
    web, mobile = projections(hub)
    expected = {"READY": "ready", "MISSING": "code_missing", "REVIEW": "review",
                "RECORDS": "records_only", "NONE": "none"}
    assert {key.rsplit("_", 1)[-1]: row["pickup_action"]["kind"] for key, row in web.items()} == expected
    record = web["SYNTHETIC_WAYBILL_RECORDS"]
    assert record["status"] == "pending" and not record["manual_collected"] and record["collected_at"] == ""
    assert record["events"][0]["time"] == RECEIPT["time"]
    assert mobile[record["tracking_number"]]["pickup_action"]["label"] == "收件记录"
    assert hub.query("SELECT * FROM source_parcels ORDER BY account_id,source_id") == raw_before


@pytest.mark.parametrize("change", ["auth_version=auth_version-1", "auth_state='unknown'",
                                     "credentials_version=credentials_version+1"])
def test_current_auth_version_and_enabled_flag_are_required_even_when_old_health_says_ready(hub, change):
    aid, _ = account(hub)
    sync(hub, aid, [item()])
    assert only(hub)[0]["pickup_action"]["kind"] == "ready"
    hub.write("UPDATE accounts SET " + change + " WHERE id=?", (aid,))
    row, mobile = only(hub)
    assert row["pickup_action"]["kind"] == "review" and row["status"] == "pending"
    assert mobile["pickup_code"] == "01-02-0034" and not row["manual_collected"]


def test_disabled_account_cannot_gain_current_auth_even_in_explicit_history_projection(hub):
    aid, _ = account(hub)
    sync(hub, aid, [item()])
    hub.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    # Default dashboard policy excludes a manually disabled account. Exercise
    # its explicit history projection to test the independent auth fence.
    assert hub.parcels() == []
    rows = hub._records("parcel", include_disabled=True, account_id=aid)
    assert len(rows) == 1 and rows[0]["pickup_action"]["kind"] == "review"
    feed = build_mobile_feed({"parcels": rows, "accounts": hub.accounts(), "phones": []})
    assert feed["parcels"][0]["pickup_action"] == rows[0]["pickup_action"]
    assert "_pickup_auth_current" not in json.dumps((rows, feed))


def test_cached_private_auth_marker_cannot_override_current_sql_authentication(hub):
    aid, _ = account(hub)
    sync(hub, aid, [item()])
    saved = hub.query("SELECT * FROM source_parcels")[0]
    payload = hub.decode(saved["payload"])
    payload["_pickup_auth_current"] = True
    hub.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
              (hub.encode(payload), aid, saved["source_id"]))
    hub.write("UPDATE accounts SET auth_state='unknown' WHERE id=?", (aid,))
    row, _ = only(hub)
    assert row["pickup_action"]["kind"] == "review"
    assert hub.decode(hub.query("SELECT payload FROM source_parcels")[0]["payload"])["_pickup_auth_current"] is True


@pytest.mark.parametrize("kind", ["auth_expired", "verification_required", "network_error", "schema"])
def test_failed_active_native_query_keeps_code_and_physical_pending_but_cannot_confirm_pickup(hub, kind):
    aid, _ = account(hub)
    sync(hub, aid, [item()])
    before = deepcopy(hub.query("SELECT * FROM source_parcels"))
    assert hub.failure(aid, kind, "合成查询失败")
    row, _ = only(hub)
    assert row["pickup_action"]["kind"] == "review" and row["status"] == "pending"
    assert row["pickup_code"] == "01-02-0034" and not row["absent"]
    assert hub.query("SELECT * FROM source_parcels") == before


def test_incomplete_fengchao_omission_cannot_borrow_the_new_round_success_clock(hub, monkeypatch):
    aid, _ = account(hub)
    sync(hub, aid, [item()])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    sync(hub, aid, [], complete=False)
    row, _ = only(hub)
    assert row["seen_at"] == OLD and row["last_success"] == NEW and not row["absent"]
    assert row["pickup_action"]["kind"] == "review" and row["pickup_code"] == "01-02-0034"


def test_positive_fengchao_member_still_proves_current_waiting_when_another_page_is_partial(hub, monkeypatch):
    aid, _ = account(hub)
    sync(hub, aid, [item()])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    sync(hub, aid, [item()], complete=False)
    row, _ = only(hub)
    assert row["seen_at"] == row["last_success"] == NEW
    assert row["pickup_action"]["kind"] == "ready"


@pytest.mark.parametrize("when", ["", "2001-01-01 00:00:00", "2026-01-01 00:00:00"])
def test_current_native_inventory_has_no_event_age_filter(hub, when):
    aid, version, revision = scoped_account(hub)
    row = item(source_id=PICKUP + ":SYNTHETIC", updated_at=when)
    assert scoped_sync(hub, aid, version, revision, [row])
    view, _ = only(hub)
    assert view["pickup_action"]["kind"] == "ready"
    assert view["updated_at"] == when and view["collected_at"] == "" and view["events"] == []


@pytest.mark.parametrize("code,expected", [("", "code_missing"), ("NEEDSMS", "code_missing"),
                                          ("0", "code_missing"), ("1-2-3", "ready"), ("000001", "ready")])
def test_current_scoped_inventory_keeps_code_placeholder_semantics_in_both_views(hub, code, expected):
    aid, version, revision = scoped_account(hub)
    row = item(source_id=PICKUP + ":SYNTHETIC", pickup_code=code)
    assert scoped_sync(hub, aid, version, revision, [row])
    view, _ = only(hub)
    assert view["pickup_action"]["kind"] == expected


def test_partial_pdd_scope_cannot_grant_current_inventory_authority(hub):
    aid, version, revision = scoped_account(hub)
    row = item(source_id=PICKUP + ":SYNTHETIC")
    assert scoped_sync(hub, aid, version, revision, [row], complete=False)
    view, _ = only(hub)
    assert view["status"] == "pending" and view["pickup_action"]["kind"] == "review"


def test_paused_native_scope_stays_review_without_inventing_absence(hub):
    aid, version, revision = scoped_account(hub)
    row = item(source_id=PICKUP + ":SYNTHETIC")
    assert scoped_sync(hub, aid, version, revision, [row])
    assert hub.configure_source_scopes(aid, [RECEIVE], expected_version=version,
                                     expected_scope_revision=revision)
    view, _ = only(hub)
    assert view["query_suspended"] and not view["absent"]
    assert view["pickup_action"]["kind"] == "review" and view["pickup_code"] == row.pickup_code


def test_cainiao_explicit_current_waiting_is_actionable_but_generic_receipt_is_only_a_record(hub):
    aid, _ = account(hub, "cainiao")
    sync(hub, aid, [item("WAIT", events=[WAITING], updated_at=WAITING["time"]),
                    item("RECEIPT", pickup_code="", events=[RECEIPT], updated_at=RECEIPT["time"])])
    web, _ = projections(hub)
    assert web["SYNTHETIC_WAYBILL_WAIT"]["pickup_action"]["kind"] == "ready"
    assert web["SYNTHETIC_WAYBILL_RECEIPT"]["pickup_action"]["kind"] == "records_only"
    assert all(row["status"] == "pending" and not row["manual_collected"] for row in web.values())


@pytest.mark.parametrize("suffix", ["已取消取件。", "取件信息已取消。", "取件信息作废。", "请勿取件。", "请勿领取。"])
def test_cancelled_cainiao_pickup_reaches_both_views_as_review_not_personal_collection(hub, suffix):
    aid, _ = account(hub, "cainiao")
    event = {"time": WAITING["time"], "text": "合成包裹已暂存至合成站，" + suffix}
    sync(hub, aid, [item(events=[event], updated_at=event["time"])])
    original = deepcopy(hub.query("SELECT * FROM source_parcels"))
    row, _ = only(hub)
    assert row["pickup_action"]["kind"] == "review" and row["status"] == "pending"
    assert not row["manual_collected"] and row["collected_at"] == ""
    assert hub.query("SELECT * FROM source_parcels") == original


def test_retired_shopping_receipt_with_old_code_is_history_not_current_pickup(hub):
    aid, version = account(hub, "pdd")
    row = item(events=[RECEIPT], updated_at=RECEIPT["time"])
    sync(hub, aid, [row])
    assert hub.configure_source_scopes(aid, [RECEIVE, PICKUP], expected_version=version)
    original = deepcopy(hub.query("SELECT * FROM source_parcels"))
    view, mobile = only(hub)
    assert view["query_suspended"] and view["pickup_code"] == row.pickup_code
    assert view["pickup_action"]["kind"] == "records_only"
    assert view["status"] == mobile["status"] == "pending" and not view["manual_collected"]
    assert hub.query("SELECT * FROM source_parcels") == original


@pytest.mark.parametrize("provider", ["fengchao", "cainiao", "pdd"])
def test_complete_clear_list_keeps_absent_history_as_records_in_web_and_mobile(hub, monkeypatch, provider):
    aid, _ = account(hub, provider)
    row = item(events=[WAITING], updated_at=WAITING["time"])
    sync(hub, aid, [row])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    sync(hub, aid, [])
    original = deepcopy(hub.query("SELECT * FROM source_parcels"))
    view, mobile = only(hub)
    assert view["absent"] and mobile["absent"]
    assert view["pickup_action"]["kind"] == "records_only"
    assert view["status"] == "pending" and not view["manual_collected"] and view["collected_at"] == ""
    assert view["events"][0]["time"] == WAITING["time"]
    raw = hub.decode(original[0]["payload"])
    assert raw["pickup_code"] == row.pickup_code and raw["status"] == "pending"
    assert hub.query("SELECT * FROM source_parcels") == original


@pytest.mark.parametrize("status,tracking,complete", [
    ("in_transit", "SYNTHETIC***MASKED", False),
    ("exception", "SYNTHETIC_WAYBILL_EXCEPTION", True),
])
def test_clear_list_of_nonpending_logistics_does_not_create_a_pickup_action(hub, monkeypatch, status, tracking, complete):
    aid, _ = account(hub, "cainiao")
    source = item(status=status, tracking_number=tracking, pickup_code="", status_raw="合成物流记录")
    sync(hub, aid, [source])
    monkeypatch.setattr(storage, "now", lambda: NEW)
    sync(hub, aid, [])
    original = deepcopy(hub.query("SELECT * FROM source_parcels"))
    row, mobile = only(hub)
    assert row["absent"] and mobile["absent"]
    assert row["tracking_number_complete"] is complete
    assert row["status"] == mobile["status"] == status and not row["manual_collected"]
    assert row["pickup_code"] == "" and row["pickup_action"]["kind"] == "none"
    assert hub.query("SELECT * FROM source_parcels") == original


def test_mobile_allowlist_excludes_private_auth_even_when_injected_at_every_public_level(hub):
    aid, _ = account(hub)
    sync(hub, aid, [item()])
    rows = hub.parcels()
    rows[0]["_pickup_auth_current"] = True
    rows[0]["pickup_action"]["_pickup_auth_current"] = True
    for name in ("sources", "pickup_code_sources"):
        for source in rows[0][name]:
            source["_pickup_auth_current"] = True
    feed = build_mobile_feed({"parcels": rows, "phones": [], "accounts": hub.accounts()})
    assert "_pickup_auth_current" not in json.dumps(feed)
    action = feed["parcels"][0]["pickup_action"]
    assert set(action) == {"kind", "label", "reason"} and action["kind"] == "ready"


def test_cainiao_family_station_delivery_without_code_reaches_review_then_stays_collected(hub, monkeypatch):
    from app.providers.cainiao import parse_parcel

    aid, _ = account(hub, "cainiao")
    raw = {
        "packageId": "SYNTH_FAMILY_STATION",
        "mailNo": "SYNTH_FAMILY_WAYBILL",
        "partnerName": "韵达",
        "receiverTel": "199****0001",
        "logisticsStatus": "AGENT_SIGN",
        "lastLogisticDetail": "【代收点】合成快件已投递，收件人凭取件码在【合成驿站】领取。",
        "lastLogisticTime": "2026-01-29 17:00:00",
        "packageStation": {"stationId": "synthetic-station", "authCode": "NEEDSMS"},
    }
    row, _ = parse_parcel(raw)
    sync(hub, aid, [row])
    web, mobile = only(hub)
    assert web["pickup_action"]["kind"] == mobile["pickup_action"]["kind"] == "review"
    assert web["pickup_action"]["label"] == "菜鸟近期到站 · 待核对"
    assert not web["pickup_code"] and web["status"] == "pending"
    assert not web["recipient_phone_ids"]
    assert web["collected_at"] == "" and not web["manual_collected"]

    monkeypatch.setattr(storage, "now", lambda: NEW)
    raw.update(logisticsStatus="SIGN", lastLogisticDetail="合成：您的快件已领取。",
               lastLogisticTime="2026-02-01 17:00:00")
    done, _ = parse_parcel(raw)
    sync(hub, aid, [done])
    web, mobile = only(hub)
    assert web["status"] == mobile["status"] == "collected"
    assert web["pickup_action"]["kind"] == "none" and not web["manual_collected"]


def test_cainiao_dated_explicit_station_waiting_without_code_is_visible_in_both_clients(hub):
    aid, _ = account(hub, "cainiao")
    event = {"time": "2026-02-01 08:00:00", "text": WAITING["text"]}
    sync(hub, aid, [item(pickup_code="", events=[event], updated_at=event["time"])])
    web, mobile = only(hub)
    assert web["pickup_action"]["kind"] == mobile["pickup_action"]["kind"] == "code_missing"
    assert not web["pickup_code"] and web["status"] == "pending"
