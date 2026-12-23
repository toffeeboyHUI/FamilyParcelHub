"""Synthetic native storage/retention clocks, never real accounts or requests."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import json

import pytest

import app.storage as storage
from app.locker_timing import MARKER, arrival, build_locker_timing, observe_locker_clock, public_locker_timing, validated_observation
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.providers.fengchao import FengchaoProvider, FengchaoParcel
from app.storage import Store


ARRIVAL = "2026-10-28T00:00:00+00:00"
TEN = "2026-10-28T10:00:00+00:00"
ELEVEN = "2026-10-28T11:00:00+00:00"
TWELVE = "2026-10-28T12:00:00+00:00"
NINETEEN = "2026-10-28T19:00:00+00:00"


def native(raw="待取件", *, entered=ARRIVAL, tracked="SYNTHETIC_LOCKER_WAYBILL_001", source=None, **changes):
    item = {"expressId": source or tracked, "postId": "SYNTHETIC_LOCKER_EPISODE_001", "companyName": "中通",
            "sendTm": entered, "code": "12345678", "pickStatusDesc": raw, **changes}
    # This parsing method never opens a network connection.
    p = object.__new__(FengchaoProvider)._parcel(item, collected=False, credentials={"phone": "19900000000"}, location="合成柜机")
    p.tracking_number = tracked
    return p


def marker(incoming, *, previous=None, before=TEN, now=ELEVEN, complete=True, reported=True, version=1):
    return observe_locker_clock(account_id="SYNTHETIC_ACCOUNT", version=version,
        incoming=asdict(incoming) if isinstance(incoming, Parcel) else incoming, previous=previous,
        previous_seen_at=before, observed_at=now, complete=complete, status_reported=reported)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "now", lambda: TEN)
    value = Store(tmp_path / "synthetic-clock-store")
    aid = value.add_account("fengchao", "合成柜机账号")["id"]
    assert value.save_credentials(aid, {"synthetic": "NOT_A_REAL_TOKEN"}, confirmed=True)
    yield value, aid, monkeypatch
    value.db.close()


def put(hub, at, rows, *, complete=True, expected=None):
    s, aid, monkeypatch = hub
    monkeypatch.setattr(storage, "now", lambda: at)
    return s.success(aid, SyncResult(rows, complete=complete),
                     expected_version=s.account(aid)["credentials_version"] if expected is None else expected)


def projected(hub):
    s = hub[0]
    values = s.parcels()
    feed = build_mobile_feed({"parcels": values, "phones": [], "accounts": s.accounts()})
    assert [p["locker_timing"] for p in values] == [p["locker_timing"] for p in feed["parcels"]]
    public = json.dumps((values, feed), ensure_ascii=False)
    for key in (MARKER, "_locker_clock", "_locker_status_reported", "NOT_A_REAL_TOKEN"):
        assert key not in public
    return values[0]


def test_native_blank_label_is_not_reported_status_and_does_not_change_arrival_event():
    p = native("")
    assert isinstance(p, FengchaoParcel) and isinstance(p, Parcel)
    assert p.status_raw == "待取件" and p._locker_status_reported is False
    assert p.events == [{"time": ARRIVAL, "status": "pending", "description": "丰巢入柜"}]
    assert native("待取件")._locker_status_reported is True


def test_base_estimate_has_actual_arrival_and_labelled_18h_reference(hub):
    assert put(hub, TEN, [native()])
    p = projected(hub)
    timer = p["locker_timing"]
    assert timer["kind"] == "estimated" and timer["basis"] == "stored_at_estimate"
    assert timer["stored_at"] == ARRIVAL and timer["deadline_at"] == "2026-10-28T18:00:00+00:00"
    assert timer["reference_hours"] == 18 and timer["reset_observed_at"] == "" and timer["stale"] is False
    assert "估算" in timer["message"] and "以丰巢为准" in timer["message"]
    assert p["updated_at"] == ARRIVAL and p["events"][0]["time"] == ARRIVAL


def test_passed_reference_is_not_native_retention_or_billing_claim(hub):
    assert put(hub, NINETEEN, [native()])
    p = projected(hub)
    assert p["locker_timing"]["kind"] == "awaiting_platform"
    assert p["locker_timing"]["deadline_at"] == "" and p["locker_timing"]["basis"] == "awaiting_platform"
    assert p["pickup_attention"] is None and "不代表已产生费用" in p["locker_timing"]["message"]


def test_native_retained_always_wins_over_estimated_duration(hub):
    assert put(hub, TEN, [native("滞留中")])
    p = projected(hub)
    assert p["locker_timing"]["kind"] == "retained" and p["locker_timing"]["basis"] == "platform_retained"
    assert p["pickup_attention"]["kind"] == "retained" and p["locker_timing"]["deadline_at"] == ""


def test_reset_is_observed_separately_preserves_arrival_and_does_not_slide_each_refresh(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native("待取件")])
    first = projected(hub)
    timer = first["locker_timing"]
    assert timer["kind"] == "estimated" and timer["basis"] == "reset_observed_estimate"
    assert timer["stored_at"] == ARRIVAL and timer["reset_observed_at"] == ELEVEN
    assert timer["deadline_at"] == "2026-10-29T05:00:00+00:00"
    assert "不是实际重置时刻" in timer["message"] and first["pickup_attention"] is None
    assert first["updated_at"] == ARRIVAL and first["events"][0]["time"] == ARRIVAL
    assert put(hub, TWELVE, [native("待取件")])
    assert projected(hub)["locker_timing"]["deadline_at"] == timer["deadline_at"]
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ELEVEN


@pytest.mark.parametrize("raw", ["", " ", "取件状态待同步", "未滞留"])
def test_unknown_or_fallback_labels_never_manufacture_reset(hub, raw):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native(raw)])
    timer = projected(hub)["locker_timing"]
    assert timer["reset_observed_at"] == "" and timer["basis"] != "reset_observed_estimate"


def test_incomplete_success_does_not_reset_but_later_full_normal_can(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()], complete=False)
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ""
    assert put(hub, TWELVE, [native()])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == TWELVE


def test_failure_cannot_reset_and_later_fresh_success_can(hub):
    assert put(hub, TEN, [native("滞留中")])
    before = hub[0].query("SELECT payload FROM source_parcels")[0]["payload"]
    assert hub[0].failure(hub[1], "network_error", "合成网络失败")
    timer = projected(hub)["locker_timing"]
    assert timer["kind"] == "unavailable" and timer["stale"] is True
    assert hub[0].query("SELECT payload FROM source_parcels")[0]["payload"] == before
    assert put(hub, TWELVE, [native()])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == TWELVE


def test_credential_change_and_old_cas_response_cannot_create_reset(hub):
    assert put(hub, TEN, [native("滞留中")])
    s, aid, _ = hub
    old = s.account(aid)["credentials_version"]
    assert s.save_credentials(aid, {"synthetic": "SYNTHETIC_REAUTH"}, confirmed=True)
    assert put(hub, ELEVEN, [native()], expected=old) is False
    assert put(hub, TWELVE, [native()])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ""


def test_proven_prior_reset_anchor_is_history_after_reauth_never_a_new_reset(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    s, aid, _ = hub
    assert s.save_credentials(aid, {"synthetic": "SYNTHETIC_REAUTH"}, confirmed=True)
    assert put(hub, TWELVE, [native()])
    timer = projected(hub)["locker_timing"]
    assert timer["reset_observed_at"] == ELEVEN and timer["deadline_at"] == "2026-10-29T05:00:00+00:00"


@pytest.mark.parametrize("normal", ["待取件", "正常", "已恢复正常", "滞留已解除", "已解除滞留"])
def test_only_explicit_native_normal_or_clear_labels_can_record_observed_recovery(hub, normal):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native(normal)])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ELEVEN


def test_explicit_actual_later_entry_starts_new_clock_not_observed_reset(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, TWELVE, [native(entered=ELEVEN)])
    timer = projected(hub)["locker_timing"]
    assert timer["stored_at"] == ELEVEN and timer["reset_observed_at"] == ""
    assert timer["deadline_at"] == "2026-10-29T05:00:00+00:00"


def test_late_older_arrival_does_not_restart_countdown(hub):
    assert put(hub, TWELVE, [native("滞留中", entered=ELEVEN)])
    assert put(hub, NINETEEN, [native(entered=ARRIVAL)])
    timer = projected(hub)["locker_timing"]
    assert timer["kind"] == "unavailable" and timer["deadline_at"] == "" and timer["reset_observed_at"] == ""


def test_regressed_native_arrival_guard_persists_across_repeats_partial_and_cold(hub):
    assert put(hub, TWELVE, [native("滞留中", entered=ELEVEN)])
    for at, full in [(NINETEEN, True), ("2026-10-28T20:00:00+00:00", True),
                     ("2026-10-28T21:00:00+00:00", False), ("2026-10-28T22:00:00+00:00", True)]:
        assert put(hub, at, [native(entered=ARRIVAL)], complete=full)
        timer = projected(hub)["locker_timing"]
        assert timer["kind"] == "unavailable" and timer["deadline_at"] == "" and timer["reset_observed_at"] == ""
    s, aid, monkeypatch = hub
    root = s.root
    s.db.close()
    cold = Store(root)
    try:
        new = (cold, aid, monkeypatch)
        assert put(new, "2026-10-28T23:00:00+00:00", [native(entered=ARRIVAL)])
        assert projected(new)["locker_timing"]["kind"] == "unavailable"
        # Reinstating the latest proven actual sendTm clears the guard; it
        # does not manufacture a retention-clear/reset event.
        assert put(new, "2026-10-29T00:00:00+00:00", [native(entered=ELEVEN)])
        timer = projected(new)["locker_timing"]
        assert timer["kind"] == "estimated" and timer["reset_observed_at"] == "" and timer["stored_at"] == ELEVEN
    finally:
        cold.db.close()


def test_collected_absent_and_manual_collection_never_keep_running_timer(hub):
    assert put(hub, TEN, [native()])
    s = hub[0]
    assert s.set_collected(s.parcels()[0]["id"], True)
    assert projected(hub)["locker_timing"] is None
    assert s.set_collected(s.parcels()[0]["id"], False)
    assert put(hub, TWELVE, [])
    assert projected(hub)["locker_timing"] is None


def test_legacy_payload_status_proof_injection_cannot_bootstrap_reset(hub):
    s, aid, _ = hub
    old = native("滞留中")
    assert put(hub, TEN, [old])
    row = s.query("SELECT payload FROM source_parcels")[0]
    payload = s.decode(row["payload"])
    payload.pop(MARKER)
    payload["_locker_status_reported"] = True
    s.write("UPDATE source_parcels SET payload=?", (s.encode(payload),))
    assert put(hub, ELEVEN, [native()])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ""


def test_cross_account_old_warning_clears_only_after_fenced_reset(hub):
    s, aid, monkeypatch = hub
    other = s.add_account("fengchao", "合成亲友账号")["id"]
    assert s.save_credentials(other, {"synthetic": "NOT_REAL"}, confirmed=True)
    assert put(hub, TEN, [native("滞留中")])
    assert s.success(other, SyncResult([native("滞留中")]), expected_version=s.account(other)["credentials_version"])
    assert put(hub, ELEVEN, [native()])
    p = projected(hub)
    assert p["locker_timing"]["basis"] == "reset_observed_estimate" and p["pickup_attention"] is None
    assert any(x["status_raw"] == "滞留中" for x in p["sources"])


def test_two_plain_accounts_without_reset_proof_do_not_clear_retention(hub):
    s, _, monkeypatch = hub
    assert put(hub, TEN, [native("滞留中")])
    other = s.add_account("fengchao", "合成第二账号")["id"]
    assert s.save_credentials(other, {"synthetic": "NOT_REAL"}, confirmed=True)
    monkeypatch.setattr(storage, "now", lambda: ELEVEN)
    assert s.success(other, SyncResult([native()]), expected_version=s.account(other)["credentials_version"])
    assert projected(hub)["locker_timing"]["kind"] == "retained"


@pytest.mark.parametrize("change", [{"kind": "fake"}, {"basis": "official_deadline"}, {"reference_hours": 18.0},
                                  {"stale": 1}, {"stored_at": "10:00"}, {"deadline_at": "tomorrow"},
                                  {"label": "x" * 81}, {"message": "x" * 301}])
def test_mobile_public_clock_whitelist_rejects_malformed_values(hub, change):
    assert put(hub, TEN, [native()])
    timer = projected(hub)["locker_timing"]
    assert public_locker_timing({**timer, **change}) is None


def test_mobile_clock_whitelist_never_copies_extra_source_private_fields(hub):
    assert put(hub, TEN, [native()])
    timer = projected(hub)["locker_timing"]
    out = public_locker_timing({**timer, "credentials": "SECRET", MARKER: {"secret": "SYNTHETIC"}, "account_id": "PRIVATE"})
    assert out == timer and len(out) == 10


def test_reset_anchor_survives_cold_reopen_without_advancing(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    s, aid, monkeypatch = hub
    root = s.root
    s.db.close()
    cold = Store(root)
    try:
        new = (cold, aid, monkeypatch)
        assert put(new, TWELVE, [native()])
        assert projected(new)["locker_timing"]["reset_observed_at"] == ELEVEN
        assert projected(new)["locker_timing"]["deadline_at"] == "2026-10-29T05:00:00+00:00"
    finally:
        cold.db.close()


def test_retired_warm_cache_revalidates_locker_marker_after_credential_version_changes(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    s, aid, _ = hub
    (s.root / "query-source-plan.json").write_text(json.dumps({"schema_version": 1,
        "primary_account_ids": [], "retired_account_ids": [aid]}), encoding="utf8")
    s.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ELEVEN
    assert s._retired_source_cache
    assert s.save_credentials(aid, {"synthetic": "SYNTHETIC_REAUTH_RETIRED"}, confirmed=True)
    warm = projected(hub)["locker_timing"]
    other = Store(s.root)
    try:
        cold = other.parcels()[0]["locker_timing"]
        assert warm == cold and warm["stored_at"] == ARRIVAL
        assert warm["reset_observed_at"] == "" and warm["kind"] == "unavailable" and warm["stale"] is True
    finally:
        other.db.close()


def test_missing_complete_list_membership_is_not_reset_evidence(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [])
    assert put(hub, TWELVE, [native()])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ""


def test_disabled_account_success_does_not_create_reset_permission(hub):
    assert put(hub, TEN, [native("滞留中")])
    s, aid, _ = hub
    s.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
    assert put(hub, ELEVEN, [native()])
    raw = s.decode(s.query("SELECT payload FROM source_parcels")[0]["payload"])
    assert raw[MARKER]["reset_observed_at"] == ""


def test_ordinary_base_parcel_cannot_fake_native_reported_status(hub):
    assert put(hub, TEN, [native("滞留中")])
    fake = Parcel(**{k: v for k, v in asdict(native()).items() if not k.startswith("_")})
    assert put(hub, ELEVEN, [fake])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ""


def test_expired_reset_reference_is_awaiting_platform_without_red_or_new_anchor(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    assert put(hub, "2026-10-29T07:00:00+00:00", [native()])
    p = projected(hub)
    assert p["locker_timing"]["kind"] == "awaiting_platform" and p["locker_timing"]["basis"] == "awaiting_platform"
    assert p["locker_timing"]["reset_observed_at"] == ELEVEN and p["locker_timing"]["deadline_at"] == ""
    assert p["pickup_attention"] is None


@pytest.mark.parametrize("field,value", [("status_conflict", True), ("pickup_code_conflict", True),
                                        ("owner_conflict", True), ("carrier_conflict", True),
                                        ("manual_override_needs_review", True), ("status", "collected"),
                                        ("status", "in_transit"), ("absent", True)])
def test_conflicts_and_noncurrent_physical_state_cannot_get_a_running_clock(hub, field, value):
    assert put(hub, TEN, [native()])
    p = projected(hub)
    assert build_locker_timing({**p, field: value}, [], as_of=TEN) is None


@pytest.mark.parametrize("change", [{"basis": "platform_retained"}, {"basis": "awaiting_platform"},
                                  {"stale": True}, {"deadline_at": "2026-10-28T19:00:00+00:00"},
                                  {"reset_observed_at": ELEVEN}, {"observed_at": "2026-10-27T10:00:00+00:00"}])
def test_mobile_estimate_does_not_accept_conflicting_basis_or_unsupported_clock(hub, change):
    assert put(hub, TEN, [native()])
    assert public_locker_timing({**projected(hub)["locker_timing"], **change}) is None


@pytest.mark.parametrize("change", [{"credentials_version": True}, {"schema_version": True},
                                  {"clock_regressed": "false"}, {"clock_regressed": True},
                                  {"arrival_high_water_at": "2026-10-28T01:00:00+00:00"}])
def test_private_marker_requires_typed_version_and_consistent_high_water(hub, change):
    assert put(hub, TEN, [native()])
    s, aid, _ = hub
    row = s.query("SELECT payload,seen_at FROM source_parcels")[0]
    payload = s.decode(row["payload"])
    assert validated_observation({**payload[MARKER], **change}, account_id=aid,
        version=s.account(aid)["credentials_version"], parcel=payload, seen_at=row["seen_at"]) is None


def test_wall_clock_rollback_keeps_reset_anchor_through_repeat_partial_and_cold(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    s, aid, monkeypatch = hub
    for at, full in [("2026-10-28T10:30:00+00:00", True), ("2026-10-28T10:40:00+00:00", True),
                     ("2026-10-28T10:50:00+00:00", False)]:
        assert put(hub, at, [native()], complete=full)
        row = s.query("SELECT payload,seen_at FROM source_parcels")[0]
        assert row["seen_at"] == ELEVEN and s.account(aid)["last_success"] == at
        assert s.decode(row["payload"])[MARKER]["reset_observed_at"] == ELEVEN
        timer = projected(hub)["locker_timing"]
        assert timer["kind"] == "unavailable" and timer["stale"] is True and timer["deadline_at"] == ""
    root = s.root
    s.db.close()
    cold = Store(root)
    try:
        new = (cold, aid, monkeypatch)
        assert projected(new)["locker_timing"]["kind"] == "unavailable"
        assert put(new, TWELVE, [native()])
        p = projected(new)
        assert p["locker_timing"]["reset_observed_at"] == ELEVEN
        assert p["locker_timing"]["deadline_at"] == "2026-10-29T05:00:00+00:00"
        assert p["updated_at"] == ARRIVAL and p["events"][0]["time"] == ARRIVAL
    finally:
        cold.db.close()


def test_wall_clock_rollback_and_reauth_preserve_old_anchor_without_binding_future_time(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    s, aid, _ = hub
    assert put(hub, "2026-10-28T10:30:00+00:00", [native()], complete=False)
    assert s.save_credentials(aid, {"synthetic": "SYNTHETIC_CLOCK_REAUTH"}, confirmed=True)
    assert put(hub, "2026-10-28T10:45:00+00:00", [native()])
    row = s.query("SELECT payload,seen_at FROM source_parcels")[0]
    history = s.decode(row["payload"])[MARKER]
    assert history["reset_observed_at"] == ELEVEN and history["observed_at"] == ELEVEN
    assert history["credentials_version"] < s.account(aid)["credentials_version"]
    assert projected(hub)["locker_timing"]["kind"] == "unavailable"
    assert put(hub, TWELVE, [native()])
    timer = projected(hub)["locker_timing"]
    assert timer["kind"] == "estimated" and timer["reset_observed_at"] == ELEVEN
    assert timer["deadline_at"] == "2026-10-29T05:00:00+00:00"


def test_idle_wall_clock_rollback_quarantines_clock_without_mutating_payload(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    s, _, monkeypatch = hub
    before = s.query("SELECT payload,seen_at FROM source_parcels")
    monkeypatch.setattr(storage, "now", lambda: "2026-10-28T10:30:00+00:00")
    assert projected(hub)["locker_timing"]["kind"] == "unavailable"
    assert projected(hub)["locker_timing"]["stale"] is True
    assert s.query("SELECT payload,seen_at FROM source_parcels") == before
    monkeypatch.setattr(storage, "now", lambda: TWELVE)
    # A projection first built during the clock fault conservatively waits
    # for the next actual successful query; no broad TTL/decryption is added.
    assert put(hub, TWELVE, [native()])
    assert projected(hub)["locker_timing"]["reset_observed_at"] == ELEVEN
    assert projected(hub)["locker_timing"]["deadline_at"] == "2026-10-29T05:00:00+00:00"


@pytest.mark.parametrize("entered", ["2026-10-29T00:00:00+00:00", "not-an-actual-date", "2026-02-30T00:00:00+00:00"])
def test_future_or_invalid_other_account_arrival_cannot_clear_proven_retention(hub, entered):
    s, _, monkeypatch = hub
    assert put(hub, TEN, [native("滞留中")])
    other = s.add_account("fengchao", "合成未来日期账号")["id"]
    assert s.save_credentials(other, {"synthetic": "SYNTHETIC_FUTURE_CLOCK"}, confirmed=True)
    monkeypatch.setattr(storage, "now", lambda: ELEVEN)
    assert s.success(other, SyncResult([native(entered=entered)]), expected_version=s.account(other)["credentials_version"])
    p = projected(hub)
    assert p["pickup_attention"]["kind"] == "retained"
    assert p["locker_timing"]["kind"] == "retained" and p["locker_timing"]["basis"] == "platform_retained"
    assert p["locker_timing"]["stored_at"] == ARRIVAL


def test_recovered_clock_can_observe_a_later_new_reset_normally(hub):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    assert put(hub, "2026-10-28T10:30:00+00:00", [native()])
    assert put(hub, TWELVE, [native()])
    assert put(hub, "2026-10-28T13:00:00+00:00", [native("滞留中")])
    assert put(hub, "2026-10-28T14:00:00+00:00", [native()])
    timer = projected(hub)["locker_timing"]
    assert timer["reset_observed_at"] == "2026-10-28T14:00:00+00:00"
    assert timer["deadline_at"] == "2026-10-29T08:00:00+00:00"


def test_warm_projection_clock_guard_changes_only_public_copy_without_sql_or_decryption(hub, monkeypatch):
    assert put(hub, TEN, [native("滞留中")])
    assert put(hub, ELEVEN, [native()])
    s, _, _ = hub
    original = s.parcels()[0]
    original_blob = s._projection_cache["parcel"]
    statements = []
    s.db.set_trace_callback(statements.append)
    monkeypatch.setattr(s, "_records", lambda *a, **kw: pytest.fail("Clock guard must not rebuild/decrypt projection"))
    monkeypatch.setattr(s, "decode", lambda *a, **kw: pytest.fail("Clock guard must not decrypt"))
    monkeypatch.setattr(storage, "now", lambda: "2026-10-28T10:30:00+00:00")
    guarded = s.parcels()[0]
    assert guarded["locker_timing"]["kind"] == "unavailable" and guarded["locker_timing"]["stale"] is True
    assert guarded["locker_timing"]["reset_observed_at"] == ELEVEN
    assert {k: v for k, v in guarded.items() if k != "locker_timing"} == {k: v for k, v in original.items() if k != "locker_timing"}
    monkeypatch.setattr(storage, "now", lambda: TWELVE)
    restored = s.parcels()[0]
    assert restored["locker_timing"]["kind"] == "estimated" and restored["locker_timing"]["deadline_at"] == "2026-10-29T05:00:00+00:00"
    assert restored["locker_timing"]["reset_observed_at"] == ELEVEN and s._projection_cache["parcel"] == original_blob
    assert statements == ["PRAGMA data_version", "PRAGMA data_version"]
    s.db.set_trace_callback(None)


def test_warm_estimate_expiry_is_reference_only_and_does_not_change_cached_bytes(hub, monkeypatch):
    assert put(hub, TEN, [native()])
    s, _, _ = hub
    original = s.parcels()[0]
    before = s._projection_cache["parcel"]
    monkeypatch.setattr(s, "_records", lambda *a, **kw: pytest.fail("Expiry must not rebuild projection"))
    monkeypatch.setattr(storage, "now", lambda: NINETEEN)
    expired = s.parcels()[0]
    assert expired["locker_timing"]["kind"] == "awaiting_platform" and expired["locker_timing"]["deadline_at"] == ""
    assert expired["pickup_attention"] is None and expired["status"] == original["status"] == "pending"
    assert expired["pickup_action"] == original["pickup_action"]
    assert s._projection_cache["parcel"] == before

