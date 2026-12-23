"""Synthetic sending-side pickup guesses cannot veto later native stock."""
from copy import deepcopy
from dataclasses import replace
from dataclasses import fields
import json

import pytest

import app.storage as storage
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.providers.fengchao import FengchaoProvider
from app.storage import Store


LEGACY_SEEN = "2026-03-01T14:00:00+00:00"
SCOPED_SEEN = "2026-03-02T06:00:00+00:00"
FC_SEEN = "2026-03-03T06:00:00+00:00"
TAKEN = "2026-03-01 10:00:00"
MOVING = "2026-03-01 12:00:00"
ARRIVAL = "2026-03-02 12:00:00"
TRACK = "SYNTHETIC_RETIRED_COURIER_001"
ORDER = "SYNTHETIC_PARENT_ORDER_001"
CODE = "SYNTHETIC_CURRENT_CODE"
PICKUP, RECEIVE = "assistant_pickup", "assistant_receive"
BARE = "合成：快件已取件，开始转运。"


def restore_current_pickup(case, monkeypatch, change=None):
    """A real successful full pickup sweep after earlier failed scoped reads."""
    hub = case["hub"]
    stored = hub.query("SELECT payload FROM source_parcels WHERE account_id=? AND source_scope=?",
                       (case["pdd"], PICKUP))[0]
    raw = hub.decode(stored["payload"])
    if change:
        change(raw)
    allowed = {field.name for field in fields(Parcel)}
    current = Parcel(**{key: value for key, value in raw.items() if key in allowed})
    monkeypatch.setattr(storage, "now", lambda: FC_SEEN)
    assert hub.success(case["pdd"], SyncResult([current], source_scope=PICKUP,
        current_inventory_source_ids=(current.source_id,)), expected_version=case["version"],
        expected_scope_revision=case["revision"])


def test_full_current_pickup_success_cannot_reintroduce_the_same_old_courier_conflict(case, monkeypatch):
    restore_current_pickup(case, monkeypatch)
    row = project(case)
    assert row["pickup_action"]["kind"] == "ready"
    assert row["pickup_code"] == CODE
    assert row["status_conflict"] is False
    assert row["pickup_code_needs_review"] is False
    assert row["manual_collected"] is False


@pytest.mark.parametrize("text", ["合成：收件人已从丰巢柜取走包裹。", "合成：本人已领取包裹。"])
def test_full_pickup_does_not_suppress_a_real_recipient_withdrawal(case, monkeypatch, text):
    def terminal(raw):
        raw.update(status_raw=text, collected_at=TAKEN)
        raw["events"] = [{"time": TAKEN, "text": text}, {"time": MOVING, "text": "合成：包裹运输中。"}]
    alter(case, case["pdd"], terminal, source_id="SYNTHETIC_LEGACY")
    restore_current_pickup(case, monkeypatch)
    assert project(case)["pickup_action"]["kind"] != "ready"


def test_full_pickup_refuses_contradictory_terminal_text(case, monkeypatch):
    def terminal(raw):
        raw.update(status_raw="合成：收件人已从快递柜取走包裹。", collected_at=TAKEN)
        raw["events"] = [{"time": TAKEN, "text": raw["status_raw"]}]
    with pytest.raises(ValueError, match="contradicts explicit recipient terminal text"):
        restore_current_pickup(case, monkeypatch, terminal)


def test_full_pickup_different_order_cannot_resolve_history(case, monkeypatch):
    with pytest.raises(ValueError, match="Inventory source identity changed"):
        restore_current_pickup(case, monkeypatch, lambda raw: raw.update(order_id="SYNTHETIC_DIFFERENT_ORDER"))


def test_full_pickup_preserves_independent_recipient_completion(case, monkeypatch):
    restore_current_pickup(case, monkeypatch)
    hub = case["hub"]
    account = hub.add_account("cainiao", "合成独立收件证明")["id"]
    hub.save_credentials(account, {"synthetic": True}, confirmed=True)
    event = {"time": TAKEN, "text": "合成：收件人已从丰巢柜取走包裹。"}
    other = Parcel(source_id="SYNTHETIC_INDEPENDENT_TERMINAL", tracking_number=TRACK,
        carrier="中通", status="pending", status_raw="待取件", updated_at=TAKEN, events=[event])
    assert hub.success(account, SyncResult([other]), expected_version=hub.account(account)["credentials_version"])
    assert project(case)["pickup_action"]["kind"] != "ready"


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "now", lambda: LEGACY_SEEN)
    hub = Store(tmp_path / "synthetic-current-locker")
    pdd = hub.add_account("pdd", "合成购物与物流来源")["id"]
    hub.save_credentials(pdd, {"synthetic": True}, confirmed=True)
    version = hub.account(pdd)["credentials_version"]
    old = Parcel(source_id="SYNTHETIC_LEGACY", tracking_number=TRACK, carrier="中通",
        order_id=ORDER, status="collected", status_raw=BARE, collected_at=TAKEN, updated_at=TAKEN,
        events=[{"time": TAKEN, "text": BARE}, {"time": MOVING, "text": "合成：包裹运输中。"}])
    assert hub.success(pdd, SyncResult([old]), expected_version=version)
    revision = hub.configure_source_scopes(pdd, [PICKUP, RECEIVE], expected_version=version)["revision"]
    monkeypatch.setattr(storage, "now", lambda: SCOPED_SEEN)
    for scope in (PICKUP, RECEIVE):
        row = replace(old, source_id=scope + ":SYNTHETIC_CURRENT", status="pending", status_raw="待取件",
                      pickup_code=CODE if scope == PICKUP else "", collected_at="", updated_at=MOVING,
                      events=[{"time": MOVING, "text": "合成：快件已暂存至丰巢柜，请及时取件。"}])
        assert hub.success(pdd, SyncResult([row], source_scope=scope,
            current_inventory_source_ids=(row.source_id,) if scope == PICKUP else ()),
            expected_version=version, expected_scope_revision=revision)
        assert hub.scope_failure(pdd, scope, "upstream_error", "合成查询失败，保留旧结果",
            expected_version=version, expected_scope_revision=revision)
    fc = hub.add_account("fengchao", "合成当前柜内库存")["id"]
    hub.save_credentials(fc, {"synthetic": True}, confirmed=True)
    monkeypatch.setattr(storage, "now", lambda: FC_SEEN)
    native = object.__new__(FengchaoProvider)._parcel({"expressId": TRACK,
        "postId": "FC_SYNTHETIC_CURRENT", "companyName": "中通", "sendTm": ARRIVAL,
        "code": CODE, "address": "合成丰巢柜", "pickStatusDesc": "待取件"},
        collected=False, credentials={"phone": "19900000001"})
    assert hub.success(fc, SyncResult([native]), expected_version=hub.account(fc)["credentials_version"])
    value = {"hub": hub, "pdd": pdd, "fc": fc, "native": native, "version": version, "revision": revision}
    yield value
    hub.db.close()


def project(case):
    rows = case["hub"].parcels()
    assert len(rows) == 1
    row = rows[0]
    mobile = build_mobile_feed({"parcels": rows, "accounts": case["hub"].accounts(), "phones": []})["parcels"][0]
    assert row["pickup_action"] == mobile["pickup_action"]
    assert row["status"] == mobile["status"]
    return row


def alter(case, account, function, *, source_id=None):
    hub = case["hub"]
    row = hub.query("SELECT * FROM source_parcels WHERE account_id=?" + (" AND source_id=?" if source_id else ""),
                    (account, source_id) if source_id else (account,))[0]
    raw = hub.decode(row["payload"])
    function(raw)
    hub.write("UPDATE source_parcels SET payload=? WHERE account_id=? AND source_id=?",
              (hub.encode(raw), account, row["source_id"]))


def legacy(case, function):
    alter(case, case["pdd"], function, source_id="SYNTHETIC_LEGACY")


def test_later_native_current_arrival_resolves_only_retired_bare_pickup_guess(case):
    hub = case["hub"]
    before = deepcopy(hub.query("SELECT * FROM source_parcels ORDER BY account_id,source_id"))
    row = project(case)
    assert row["status"] == "pending" and row["pickup_code"] == CODE
    assert row["pickup_action"]["kind"] == "ready" and not row["status_conflict"]
    assert not row["manual_collected"] and not row["collected_at"]
    assert any(s["status"] == "collected" and s["query_suspended"] for s in row["sources"])
    assert any(e.get("text") == BARE and e["time"] == TAKEN for e in row["events"])
    assert hub.query("SELECT * FROM source_parcels ORDER BY account_id,source_id") == before


@pytest.mark.parametrize("text", ["合成：本人已取件。", "合成：收件人已取件。", "合成：客户已取件。",
    "合成：快件已取出签收。", "合成：收件人已从丰巢柜取走。", "合成：快件已领取。", "合成：快件已取走。",
    "合成：您已取件。", "合成：你已经取件。"])
def test_explicit_recipient_or_cabinet_completion_is_never_silenced(case, text):
    def change(raw):
        raw["status_raw"] = text
        raw["events"][0]["text"] = text
    legacy(case, change)
    assert project(case)["pickup_action"]["kind"] == "review"


def test_native_pickup_basis_never_uses_bare_courier_exception(case):
    legacy(case, lambda raw: raw.update(completion_basis="native_pickup"))
    assert project(case)["pickup_action"]["kind"] == "review"


def test_malformed_event_history_cannot_grant_the_narrow_exception(case):
    legacy(case, lambda raw: raw["events"].append("SYNTHETIC_INVALID_EVENT"))
    assert project(case)["pickup_action"]["kind"] == "review"


@pytest.mark.parametrize("description", ["合成：收件人已从柜机取走包裹。", "已完成"])
def test_native_source_extra_typed_completion_keeps_conflict(case, description):
    alter(case, case["fc"], lambda raw: raw["events"].append(
        {"time": TAKEN, "status": "collected", "description": description}))
    assert project(case)["pickup_action"]["kind"] == "review"


@pytest.mark.parametrize("when", [TAKEN, ARRIVAL, "2026-03-02 12:00:01"])
def test_bound_recipient_withdrawal_is_not_discarded_even_when_older_than_new_native_arrival(case, when):
    hub = case["hub"]
    source = hub.add_account("cainiao", "合成绑定补查")["id"]
    hub.save_credentials(source, {"synthetic": True})
    before = project(case)
    assert hub.save_supplemental_trace(parcel_id=before["id"], tracking_number=TRACK,
        carrier="中通", anchor_account_id=case["fc"], anchor_source_id=case["native"].source_id,
        query_account_id=source, expected_version=hub.account(source)["credentials_version"],
        events=[{"time": when, "text": "合成：收件人已从柜机取走包裹。"}])
    assert project(case)["pickup_action"]["kind"] != "ready"


@pytest.mark.parametrize("mode", ["missing", "equal", "after", "undated"])
def test_onward_movement_must_be_dated_between_old_claim_and_native_arrival(case, mode):
    def change(raw):
        if mode == "missing": raw["events"].pop()
        else: raw["events"][1]["time"] = {"equal": TAKEN, "after": ARRIVAL, "undated": ""}[mode]
    legacy(case, change)
    assert project(case)["pickup_action"]["kind"] == "review"


@pytest.mark.parametrize("when", [ARRIVAL, "2026-03-02 12:00:01", ""])
def test_new_or_undated_legacy_terminal_cannot_be_resolved_by_query_order(case, when):
    def change(raw):
        raw.update(collected_at=when, updated_at=when)
        raw["events"][0]["time"] = when
    legacy(case, change)
    assert project(case)["pickup_action"]["kind"] == "review"


@pytest.mark.parametrize("mode", ["missing_order", "different_order", "old_seen_after_arrival"])
def test_identity_and_old_batch_observation_fences(case, mode):
    if mode == "old_seen_after_arrival":
        case["hub"].write("UPDATE source_parcels SET seen_at=? WHERE source_id='SYNTHETIC_LEGACY'", (FC_SEEN,))
    else:
        legacy(case, lambda raw: raw.update(order_id="" if mode == "missing_order" else "SYNTHETIC_DIFFERENT_ORDER"))
    assert project(case)["pickup_action"]["kind"] == "review"


@pytest.mark.parametrize("mode", ["no_arrival", "no_typed_arrival", "future_arrival", "old_updated", "collected_clock"])
def test_fc_arrival_must_be_native_and_current_batch_consistent(case, mode):
    def change(raw):
        if mode == "no_arrival": raw["events"] = []
        elif mode == "no_typed_arrival": raw["events"][0].pop("status")
        elif mode == "future_arrival":
            raw["events"][0]["time"] = raw["updated_at"] = "2026-03-04 12:00:00"
        elif mode == "old_updated": raw["updated_at"] = MOVING
        else: raw["collected_at"] = TAKEN
    alter(case, case["fc"], change)
    assert project(case)["pickup_action"]["kind"] == "review"


@pytest.mark.parametrize("kind", ["network_error", "auth_expired", "verification_required", "schema"])
def test_fc_failure_preserves_conflict_and_last_code_but_cannot_grant_ready(case, kind):
    assert case["hub"].failure(case["fc"], kind, "合成异常")
    row = project(case)
    assert row["pickup_action"]["kind"] == "review" and row["status_conflict"]
    assert row["status"] == "pending" and row["pickup_code"] == CODE


@pytest.mark.parametrize("sql", ["auth_version=auth_version-1", "auth_state='unknown'",
    "credentials_version=credentials_version+1", "last_success='2026-03-04T06:00:00+00:00'"])
def test_current_fc_sql_auth_and_success_fences_cannot_be_borrowed(case, sql):
    case["hub"].write("UPDATE accounts SET " + sql + " WHERE id=?", (case["fc"],))
    assert project(case)["pickup_action"]["kind"] == "review"


def test_same_code_different_waybill_cannot_receive_the_exception(case):
    alter(case, case["fc"], lambda raw: raw.update(tracking_number="SYNTHETIC_OTHER_WAYBILL"))
    rows = case["hub"].parcels()
    assert len(rows) == 2
    previous = next(r for r in rows if r["tracking_number"] == TRACK)
    assert previous["pickup_action"]["kind"] != "ready"


def test_no_source_or_manual_writes_and_cold_projection_is_stable(case):
    hub = case["hub"]
    before = deepcopy(hub.query("SELECT * FROM source_parcels ORDER BY account_id,source_id"))
    root = hub.root
    first = project(case)
    hub.db.close()
    case["hub"] = Store(root)
    second = project(case)
    for key in ("status", "pickup_code", "pickup_action", "status_conflict", "collected_at", "manual_collected"):
        assert first[key] == second[key]
    assert case["hub"].query("SELECT * FROM source_parcels ORDER BY account_id,source_id") == before
    assert case["hub"].query("SELECT * FROM overrides") == []
    assert "_pickup_auth_current" not in json.dumps(second, ensure_ascii=False)
