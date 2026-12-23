"""Synthetic account failures: distinguish authentication from pickup coverage."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from app.account_attention import build_account_attention
from app.mobile_feed import build_mobile_feed

CLOCK = datetime(2026, 10, 24, 9, tzinfo=timezone.utc)
SECRET = "SYNTHETIC-PRIVATE-NEVER-EXPOSE"


def account(identity="SYNTHETIC-A", status="partial", **changes):
    return {"id": identity, "provider": "pdd", "status": status, "has_credentials": True, "enabled": True,
            "credentials_version": 4, "auth_version": 4, "auth_state": "authenticated",
            "message": SECRET, "last_attempt": "2026-10-24T08:00:00Z", "last_success": "2026-10-24T07:00:00Z",
            **changes}


def parcel(identity="SYNTHETIC-P", account_id="SYNTHETIC-A", **changes):
    return {"id": identity, "status": "pending", "account_id": account_id, "pickup_code": "SYNTHETIC-CODE",
            "tracking_number_complete": True, "events": [{"time": "2026-10-24 10:00:00", "text": "合成待取事件"}],
            "sources": [{"account_id": account_id, "status": "pending", "absent": False}], **changes}


def attention(accounts, parcels=()):
    return build_account_attention(accounts, list(parcels), clock=CLOCK)


@pytest.mark.parametrize("status", ["schema", "protocol", "network", "network_error", "upstream", "error", "partial", "incomplete", "pagination"])
def test_query_failure_does_not_invent_logout_or_verification(status):
    item = attention([account(status=status)], [parcel()])["items"][0]
    assert item["kind"] in {"query", "partial"} and item["action"] == "retry"
    assert item["impact"] == "pickup" and item["pending_count"] == 1
    assert SECRET not in json.dumps(item)


@pytest.mark.parametrize("status,kind,action", [("auth", "login", "login"), ("auth_expired", "login", "login"),
                                              ("verification", "verification", "verify"),
                                              ("verification_required", "verification", "verify")])
def test_explicit_platform_authentication_failure_has_exact_action(status, kind, action):
    result = attention([account(status=status)], [parcel()])
    assert result["items"][0]["kind"] == kind and result["items"][0]["action"] == action
    assert result["action_count"] == 1 and result["pickup_count"] == 1


@pytest.mark.parametrize("state,kind", [("expired", "login"), ("verification", "verification")])
def test_current_generation_auth_metadata_is_not_hidden_by_stale_ready_query(state, kind):
    assert attention([account(status="ready", auth_state=state)])["items"][0]["kind"] == kind


def test_no_known_parcels_is_unknown_coverage_not_no_impact_or_zero_success():
    result = attention([account(status="schema", last_success=None)])
    assert result["pickup_count"] == 0 and result["coverage_count"] == 1
    item = result["items"][0]
    assert item["impact"] == "coverage" and item["pending_count"] == 0
    assert "不代表没有包裹" in item["reason"] and item["last_success"] == ""


def test_known_jd_missing_list_explains_missing_data_without_claiming_parser_or_login_cause():
    item = attention([account(provider="jd", status="schema",
                              message="京东订单响应缺少有效 orderList，不能确认本次同步完整。（阶段 pc_order_list；HTTP 200）")])["items"][0]
    assert item["title"] == "京东未返回订单列表" and item["impact"] == "coverage"
    assert "原因尚未确认" in item["reason"] and "不能当作没有订单" in item["reason"]
    assert item["action"] == "retry" and "需要修复接口适配" not in item["reason"]


@pytest.mark.parametrize("state", ["collected", "exception", "unknown"])
def test_only_current_pending_or_moving_physical_records_affect_known_pickup(state):
    result = attention([account()], [parcel(status=state)])
    assert result["items"][0]["impact"] == "coverage" and result["items"][0]["pending_count"] == 0


@pytest.mark.parametrize("change", [{"absent": True}, {"manual_collected": True}, {"record_kind": "order"},
                                   {"events": [{"time": "2026-03-10 12:00:00", "text": "合成历史待取"}]}])
def test_absent_manual_order_and_old_events_do_not_trigger_pickup_alert(change):
    assert attention([account()], [parcel(**change)])["pickup_count"] == 0


def test_query_time_never_fakes_transport_freshness_and_unknown_event_date_not_hidden():
    old = parcel(updated_at="2026-10-24T09:00:00Z", seen_at="2026-10-24T09:00:00Z",
                 events=[{"time": "2026-03-10 12:00:00", "text": "合成历史事件"}])
    assert attention([account()], [old])["pickup_count"] == 0
    old["events"][0]["time"] = "今天"
    assert attention([account()], [old])["pickup_count"] == 1


@pytest.mark.parametrize("date", ["今天", "", None, "SYNTHETIC-INVALID"])
def test_old_dated_and_undated_node_stay_current_like_web_and_app(date):
    row = parcel(events=[{"time": "2026-03-10 12:00:00", "text": "合成旧节点"},
                         {"time": date, "text": "合成未定时节点"}])
    assert attention([account()], [row])["items"][0]["pending_count"] == 1


def alternate_record(**changes):
    value = parcel(sources=[{"account_id": "SYNTHETIC-A", "status": "pending"},
                            {"account_id": "SYNTHETIC-B", "status": "pending"}], pickup_code_sources=[{
                                "account_id": "SYNTHETIC-B", "status": "pending", "eligible": True,
                                "health": "ready", "pickup_code": "SYNTHETIC-CODE"}])
    value.update(changes)
    return value


def test_healthy_same_code_alternate_reduces_known_pickup_risk_but_not_new_parcel_coverage():
    result = attention([account(), account("SYNTHETIC-B", "ready")], [alternate_record()])
    item = result["items"][0]
    assert item["pending_count"] == item["covered_count"] == 1 and item["impact"] == "coverage"
    assert result["pickup_count"] == 0 and "新包裹覆盖仍需留意" in item["reason"]


@pytest.mark.parametrize("change", [{"tracking_number_complete": False}, {"pickup_code_needs_review": True},
                                   {"pickup_code_conflict": True}, {"status_conflict": True},
                                   {"owner_conflict": True}, {"carrier_conflict": True},
                                   {"manual_override_needs_review": True}])
def test_conflict_or_unproven_waybill_never_suppresses_impact_with_alternate(change):
    item = attention([account(), account("SYNTHETIC-B", "ready")], [alternate_record(**change)])["items"][0]
    assert item["covered_count"] == 0 and item["impact"] == "pickup"


def test_general_review_from_other_partial_source_does_not_hide_proven_healthy_code():
    item = attention([account(), account("SYNTHETIC-B", "ready")], [alternate_record(needs_review=True)])["items"][0]
    assert item["covered_count"] == 1 and item["impact"] == "coverage"


@pytest.mark.parametrize("change", [{"absent": True}, {"eligible": False}, {"eligible": 1},
                                   {"pickup_code": "SYNTHETIC-OTHER"}, {"health": "partial"},
                                   {"status": "collected"}, {"account_id": "SYNTHETIC-NONEXISTENT"}])
def test_stale_or_different_code_source_never_counts_as_healthy_alternate(change):
    row = alternate_record()
    row["pickup_code_sources"][0].update(change)
    assert attention([account(), account("SYNTHETIC-B", "ready")], [row])["items"][0]["covered_count"] == 0


def test_alternate_requires_current_account_auth_and_query_not_stale_source_health():
    result = attention([account(), account("SYNTHETIC-B", "network")], [alternate_record()])
    assert all(item["covered_count"] == 0 for item in result["items"])


def test_duplicate_sources_and_physical_id_count_once_without_recipient_guessing():
    row = parcel(sources=[{"account_id": "SYNTHETIC-A"}] * 3, recipient_phone_ids=["SYNTHETIC-OTHER-PHONE"])
    result = attention([account()], [row, deepcopy(row)])
    assert result["items"][0]["pending_count"] == 1


def test_unlinked_partial_remains_quiet_unknown_coverage_and_unfinished_list_actionable():
    result = attention([account()])
    assert result["items"][0]["tone"] == "info" and result["items"][0]["action"] == "inspect"
    assert result["action_count"] == 0 and result["coverage_count"] == 1
    result = attention([account(message="拼多多订单分页尚未完整结束。")])
    assert result["items"][0]["impact"] == "coverage" and result["action_count"] == 1


@pytest.mark.parametrize("status", ["ready", "connected", "syncing", "waiting", "new"])
def test_normal_waiting_or_never_connected_accounts_do_not_become_warnings(status):
    assert attention([account(status=status)])["items"] == []


@pytest.mark.parametrize("saved", [False, 0, "true", "1", {}, None])
def test_missing_or_malformed_credential_indicator_does_not_prompt_login(saved):
    assert attention([account(status="auth", has_credentials=saved)])["items"] == []


def test_paused_account_only_shown_for_current_links_and_does_not_prompt_relogin():
    assert attention([account(enabled=False)])["items"] == []
    item = attention([account(enabled=False)], [parcel()])["items"][0]
    assert item["kind"] == "paused" and item["action"] == "inspect" and item["pending_count"] == 1


def test_current_in_transit_coverage_is_separate_from_pending():
    result = attention([account()], [parcel(status="in_transit")])
    item = result["items"][0]
    assert item["in_transit_count"] == 1 and item["pending_count"] == 0 and item["impact"] == "coverage"


def test_strict_whitelist_ignores_injected_attention_health_and_secrets_without_mutating():
    values = [account(status="schema", query_health={"kind": "auth", "token": SECRET},
                      login_state={"kind": "expired"}, credentials={"cookie": SECRET},
                      last_attempt={"raw": SECRET}, last_success=SECRET)]
    records = [parcel()]
    original = deepcopy((values, records))
    result = attention(values, records)
    assert (values, records) == original and SECRET not in json.dumps(result)
    assert result["items"][0]["action"] == "retry" and result["items"][0]["last_attempt"] == ""
    assert set(result["items"][0]) == {"account_id", "kind", "tone", "title", "reason", "impact", "action",
                                         "pending_count", "in_transit_count", "covered_count", "last_attempt", "last_success"}


def test_mobile_feed_recomputes_attention_instead_of_copying_caller_object():
    result = build_mobile_feed({"phones": [], "accounts": [account(status="auth")], "parcels": [],
                                "attention": {"raw": SECRET, "items": [{"action": "arbitrary"}]}})
    assert result["attention"]["items"][0]["action"] == "login"
    assert SECRET not in json.dumps(result["attention"])


def test_malformed_nested_values_do_not_break_whitelisted_attention_projection():
    assert attention([account(provider={"raw": SECRET})])["items"] == []
    assert attention([account()], [parcel(status={"raw": SECRET})])["pickup_count"] == 0
    row = alternate_record()
    row["pickup_code_sources"][0]["health"] = {"raw": SECRET}
    result = attention([account(), account("SYNTHETIC-B", "ready")], [row])
    assert result["items"][0]["covered_count"] == 0 and SECRET not in json.dumps(result)


def test_pickup_items_first_and_summary_counts_are_accounts_not_parcel_counts():
    result = attention([account("SYNTHETIC-C", "network"), account("SYNTHETIC-B", "auth"), account("SYNTHETIC-A")],
                       [parcel(), parcel("SYNTHETIC-P2")])
    assert result["items"][0]["account_id"] == "SYNTHETIC-A"
    assert result["pickup_count"] == 1 and result["items"][0]["pending_count"] == 2
    assert result["coverage_count"] == 2 and result["action_count"] == 3


def test_naive_clock_rejected_instead_of_timezone_guess():
    with pytest.raises(ValueError):
        build_account_attention([], [], clock=datetime(2026, 10, 24))
