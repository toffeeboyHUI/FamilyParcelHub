"""Synthetic locker history has native clocks; receipt query times are not stock."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

import app.storage as storage
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.providers.fengchao import FengchaoProvider
from app.source_scopes import INVENTORY_MARKER, TEXT_CONFLICT_BASIS
from test_removed_inventory_projection import setup, remove, projected, RECEIVE, PICKUP


PICKED = "2026-02-02 12:00:00"
ARRIVAL = "2026-02-02 11:59:00"
QUERY = "2026-02-03T09:00:00+00:00"


def native(context, *, picked=PICKED, arrival=ARRIVAL, description="已完成"):
    provider = object.__new__(FengchaoProvider)
    result = provider._parcel({
        "expressId": context["item"].tracking_number,
        "postId": "FC_SYNTHETIC_INTERNAL",
        "companyName": "中通", "sendTm": arrival, "pickTm": picked,
        "pickStatusDesc": description, "address": "合成丰巢柜"},
        collected=True, credentials={"phone": "19900000001"})
    assert result.status == "collected" and result.collected_at == picked
    return result


def prepare(context, monkeypatch, **changes):
    store = context["store"]
    remove(context)
    # The receive list is polled after pickup and still repeats an undated
    # carrier-storage hint. Its observation is not a new physical stock event.
    monkeypatch.setattr(storage, "now", lambda: QUERY)
    context["receive"] = replace(context["receive"], pickup_code="", events=[], updated_at="",
        status_raw="合成：快件已送达丰巢暂存，请及时取件")
    assert store.success(context["aid"], SyncResult([context["receive"]], complete=False, source_scope=RECEIVE),
        expected_version=context["version"], expected_scope_revision=context["revision"])
    aid = store.add_account("fengchao", "合成丰巢原生取件历史")["id"]
    store.save_credentials(aid, {"synthetic": True})
    value = native(context, **changes)
    assert store.success(aid, SyncResult([value]), expected_version=store.account(aid)["credentials_version"])
    context.update(fc=aid, fc_parcel=value)
    return context


def test_fc_typed_picktm_finishes_newly_polled_undated_receipt_without_reading_completed_text(setup, monkeypatch):
    ctx = prepare(setup, monkeypatch)
    before = deepcopy(ctx["store"].query("SELECT * FROM source_parcels"))
    row = projected(ctx)
    assert row["status"] == "collected" and row["collected_at"] == PICKED
    assert row["completion_basis"] == "native_pickup" and not row["status_conflict"]
    assert not row["pickup_code"] and not row["manual_collected"]
    assert any(e["text"] == "已完成" and e["time"] == PICKED for e in row["events"])
    assert ctx["store"].query("SELECT * FROM source_parcels") == before
    feed = build_mobile_feed({"parcels": [row], "phones": [], "accounts": []})["parcels"][0]
    assert feed["status"] == "collected" and feed["collected_at"] == PICKED
    assert feed["completion_basis"] == "native_pickup"


@pytest.mark.parametrize("description", ["已完成", "原生柜机取件记录", "SYNTHETIC_DESCRIPTION"])
def test_native_status_and_clock_not_display_words_supply_completion(setup, monkeypatch, description):
    assert projected(prepare(setup, monkeypatch, description=description))["status"] == "collected"


@pytest.mark.parametrize("mode", ["missing_picktm", "missing_arrival", "arrival_equal", "arrival_later", "non_native_event"])
def test_missing_or_invalid_native_typed_clocks_do_not_close(setup, monkeypatch, mode):
    changes = {"picked": ""} if mode == "missing_picktm" else {"arrival": ""} if mode == "missing_arrival" else {
        "arrival": PICKED if mode == "arrival_equal" else "2026-02-02 12:00:01"} if mode.startswith("arrival_") else {}
    ctx = prepare(setup, monkeypatch, **changes)
    if mode == "non_native_event":
        raw = ctx["store"].query("SELECT * FROM source_parcels WHERE account_id=?", (ctx["fc"],))[0]
        value = ctx["store"].decode(raw["payload"])
        for event in value["events"]:
            event.pop("status", None)
        ctx["store"].write("UPDATE source_parcels SET payload=? WHERE account_id=?",
                           (ctx["store"].encode(value), ctx["fc"]))
    assert projected(ctx)["status"] != "collected"


@pytest.mark.parametrize("provider", ["cainiao", "fengchao", "jd"])
@pytest.mark.parametrize("complete", [False, True])
def test_current_other_platform_pickup_even_partial_still_wins(setup, monkeypatch, provider, complete):
    ctx = prepare(setup, monkeypatch)
    other = ctx["store"].add_account(provider, "合成仍有待取")["id"]
    ctx["store"].save_credentials(other, {"synthetic": True})
    p = replace(ctx["item"], source_id="SYNTHETIC_NEW_POSITIVE", status="pending", events=[], updated_at="")
    ctx["store"].success(other, SyncResult([p], complete=complete))
    assert projected(ctx)["status"] == "pending"


def test_current_native_assistant_pickup_prevents_closing(setup, monkeypatch):
    ctx = prepare(setup, monkeypatch)
    ctx["store"].success(ctx["aid"], SyncResult([ctx["pickup"]], source_scope=PICKUP,
        current_inventory_source_ids=(ctx["pickup"].source_id,)), expected_version=ctx["version"],
        expected_scope_revision=ctx["revision"])
    assert projected(ctx)["status"] == "pending"


@pytest.mark.parametrize("mode", ["marker_missing", "not_absent", "wrong_account", "wrong_source", "wrong_scope", "wrong_seen", "partial_basis"])
def test_only_proven_same_physical_historical_complete_removal_can_corroborate(setup, monkeypatch, mode):
    ctx = prepare(setup, monkeypatch);store = ctx["store"]
    raw = store.query("SELECT * FROM source_parcels WHERE source_scope=?", (PICKUP,))[0]
    payload = store.decode(raw["payload"])
    if mode == "marker_missing": payload.pop(INVENTORY_MARKER)
    elif mode == "not_absent":
        store.write("UPDATE source_parcels SET absent=0 WHERE account_id=? AND source_id=?",
                    (ctx["aid"], payload["source_id"]))
    elif mode == "wrong_seen":
        store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=? AND source_id=?",
                    (QUERY, ctx["aid"], payload["source_id"]))
    else:
        key,value = {"wrong_account":("account_id","SYNTHETIC_OTHER"),"wrong_source":("source_id",PICKUP+":OTHER"),
                     "wrong_scope":("source_scope",RECEIVE),"partial_basis":("basis",TEXT_CONFLICT_BASIS)}[mode]
        payload[INVENTORY_MARKER][key] = value
    store.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
                (store.encode(payload), ctx["aid"], payload["source_id"]))
    assert projected(ctx)["status"] != "collected"


@pytest.mark.parametrize("mode", ["code", "other_location_type", "dated_equal", "dated_later", "different_order"])
def test_new_receipt_positive_or_other_episode_cannot_be_ignored(setup, monkeypatch, mode):
    ctx = prepare(setup, monkeypatch)
    raw = ctx["store"].query("SELECT * FROM source_parcels WHERE source_scope=?", (RECEIVE,))[0]
    payload = ctx["store"].decode(raw["payload"])
    if mode == "code": payload["pickup_code"] = "SYNTHETIC_NEW_CODE"
    elif mode == "other_location_type": payload["status_raw"] = "合成：已送达驿站，请及时取件"
    elif mode.startswith("dated_"):
        stamp = PICKED if mode == "dated_equal" else "2026-02-02 12:00:01"
        payload["events"] = [{"time": "", "text": "合成未注明时点的柜机摘要"},
            {"time": stamp, "text": "合成包裹已暂存丰巢柜，请领取"}]
    else:
        payload["order_id"] = "SYNTHETIC_OTHER_ORDER"
        picked = ctx["store"].query("SELECT * FROM source_parcels WHERE source_scope=?", (PICKUP,))[0]
        old = ctx["store"].decode(picked["payload"]); old["order_id"] = "SYNTHETIC_REMOVED_ORDER"
        ctx["store"].write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
            (ctx["store"].encode(old), ctx["aid"], old["source_id"]))
    ctx["store"].write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
        (ctx["store"].encode(payload), ctx["aid"], payload["source_id"]))
    assert projected(ctx)["status"] != "collected"


@pytest.mark.parametrize("mode", ["scope_failure", "fc_failure", "global_failure", "reauthorize", "scope_change", "cold_partial"])
def test_real_native_pickup_does_not_revive_after_later_query_or_auth_changes(setup, monkeypatch, mode):
    ctx = prepare(setup, monkeypatch); store = ctx["store"]
    assert projected(ctx)["status"] == "collected"
    if mode == "scope_failure":
        store.scope_failure(ctx["aid"], PICKUP, "schema", "合成失败", expected_version=ctx["version"], expected_scope_revision=ctx["revision"])
    elif mode == "fc_failure": store.failure(ctx["fc"], "auth_expired", "合成过期")
    elif mode == "global_failure": store.failure(ctx["aid"], "auth_expired", "合成过期")
    elif mode == "reauthorize": store.save_credentials(ctx["aid"], {"synthetic": "NEW"})
    elif mode == "scope_change":
        store.configure_source_scopes(ctx["aid"], [PICKUP], expected_version=ctx["version"], expected_scope_revision=ctx["revision"])
    else:
        other = replace(ctx["pickup"], source_id=PICKUP + ":OTHER", tracking_number="SYNTHETIC_OTHER_WAYBILL")
        store.success(ctx["aid"], SyncResult([other], complete=False, source_scope=PICKUP),
            expected_version=ctx["version"], expected_scope_revision=ctx["revision"])
        root = store.root; store.db.close(); ctx["store"] = storage.Store(root)
    row = next(p for p in ctx["store"].parcels() if p["tracking_number"] == ctx["item"].tracking_number)
    assert row["status"] == "collected" and row["collected_at"] == PICKED and not row["pickup_code"]


def test_generic_carrier_sign_cannot_use_the_fengchao_typed_guard(setup, monkeypatch):
    remove(setup)
    ctx = setup
    monkeypatch.setattr(storage, "now", lambda: QUERY)
    ctx["receive"] = replace(ctx["receive"], status_raw="合成：快件已送达丰巢暂存，请及时取件")
    ctx["store"].success(ctx["aid"], SyncResult([ctx["receive"]], complete=False, source_scope=RECEIVE),
        expected_version=ctx["version"], expected_scope_revision=ctx["revision"])
    source = ctx["store"].add_account("cainiao", "合成普通代收签收")["id"]
    ctx["store"].success(source, SyncResult([replace(ctx["item"], status="collected", collected_at=PICKED,
        updated_at=PICKED, status_raw="已完成", pickup_code="", events=[{"time": PICKED, "text": "已完成"}])]))
    assert projected(ctx)["status"] != "collected"
