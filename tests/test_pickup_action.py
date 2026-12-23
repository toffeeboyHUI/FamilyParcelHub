"""Synthetic pickup actions; no account, waybill, or event from real users."""
from copy import deepcopy

import pytest

from app.pickup_action import KINDS, build_pickup_action


ROUND = "2026-02-02T01:02:03+00:00"
OLD_ROUND = "2026-02-01T01:02:03+00:00"
WAIT = {"time": "2026-02-01 18:01:02", "text": "包裹已暂存至合成测试站，请及时取件。"}
RECEIPT = {"kind": "receipt_uncertain", "label": "合成代收记录", "message": "合成记录，仅用来测试历史收件分类。"}


def parcel(**changes):
    return {"id": "SYNTHETIC_GROUP", "tracking_number": "SYNTHETIC_TRACK_1",
            "tracking_number_complete": True, "carrier": "合成承运商", "record_kind": "parcel",
            "status": "pending", "absent": False, "manual_collected": False,
            "pickup_code": "01-02-0034", "pickup_verification": None, **changes}


def part(provider="pdd", **changes):
    row = {"id": "SYNTHETIC_GROUP", "tracking_number": "SYNTHETIC_TRACK_1",
           "tracking_number_complete": True, "carrier": "合成承运商", "carrier_conflict": False,
           "account_id": "synthetic-account", "source_id": "assistant_pickup:SYNTHETIC_ONE",
           "provider": provider, "status": "pending", "absent": False, "query_suspended": False,
           "_pickup_auth_current": True, "account_status": "ready", "seen_at": ROUND,
           "last_success": ROUND, "pickup_code": "01-02-0034", "events": []}
    if provider == "pdd":
        row.update(_current_inventory=True, source_scope="assistant_pickup",
                   source_scope_enabled=True, source_scope_status="ready")
    else:
        row["source_id"] = "SYNTHETIC_SOURCE"
    return {**row, **changes}


def classify(p=None, rows=None):
    return build_pickup_action(parcel() if p is None else p, [part()] if rows is None else rows)


@pytest.mark.parametrize("provider", ["pdd", "fengchao"])
def test_native_inventory_establishes_action_without_transport_or_personal_receipt(provider):
    p, rows = parcel(pickup_verification=deepcopy(RECEIPT)), [part(provider)]
    before = deepcopy((p, rows))
    assert classify(p, rows) == {
        "kind": "ready", "label": "待取件", "reason": "平台明确显示待取，已提供当前取件码。"}
    assert (p, rows) == before


@pytest.mark.parametrize("code", ["1-2-3", "000001", "01-02-0034", "A1", " 01-2-003 "])
def test_no_minimum_length_or_numeric_conversion_changes_valid_codes(code):
    p, rows = parcel(pickup_code=code), [part(pickup_code=code)]
    before = deepcopy((p, rows))
    assert classify(p, rows)["kind"] == "ready"
    assert (p, rows) == before


@pytest.mark.parametrize("code", [None, 0, -1, True, False, "", " ", "NEEDSMS", " need_sms ",
                                      "NULL", "none", "unknown", "undefined", "--", "暂无", "无",
                                      "待获取", "0", "-1", "true", "false", "x\ny", "https://invalid.test/code"])
@pytest.mark.parametrize("provider", ["pdd", "fengchao"])
def test_native_inventory_with_placeholder_is_missing_code_not_a_fake_pickup_code(code, provider):
    assert classify(parcel(pickup_code=code), [part(provider, pickup_code=code)])["kind"] == "code_missing"


@pytest.mark.parametrize("top,source", [("01-02-0034", ""), ("", "01-02-0034"),
                                        ("OLD-CODE", "CURRENT-CODE"), ("", "CURRENT-CODE")])
def test_current_and_projected_code_mismatch_needs_review(top, source):
    assert classify(parcel(pickup_code=top), [part(pickup_code=source)])["kind"] == "review"


@pytest.mark.parametrize("change", [
    {"_current_inventory": False}, {"_current_inventory": 1}, {"_current_inventory": "true"},
    {"source_scope": "assistant_receive"}, {"source_scope": None}, {"source_scope_enabled": False},
    {"source_scope_enabled": 1}, {"source_scope_status": "partial"}, {"source_scope_status": "paused"},
    {"source_id": "shopping:SYNTHETIC_ONE"}, {"account_status": "partial"},
    {"account_status": "syncing"}, {"account_status": "network_error"}, {"account_status": {}},
    {"_pickup_auth_current": False}, {"_pickup_auth_current": 1}, {"query_suspended": True},
    {"query_suspended": None}, {"absent": True}, {"absent": None}, {"status": "collected"},
    {"seen_at": OLD_ROUND}, {"seen_at": None}, {"seen_at": "今天 12:00"},
    {"seen_at": "2026-02-02T01:02:03"}, {"last_success": ""},
])
def test_pdd_requires_full_current_scope_authentication_and_own_success_clock(change):
    assert classify(rows=[part(**change)])["kind"] == "review"


@pytest.mark.parametrize("change", [
    {"id": "OTHER_GROUP"}, {"tracking_number": "OTHER_TRACKING"},
    {"tracking_number_complete": False}, {"tracking_number_complete": 1},
    {"tracking_number": "UNKNOWN"}, {"tracking_number": "SYNTH***TRACK"},
    {"carrier": "其他合成承运商"}, {"carrier": None}, {"carrier_conflict": True},
    {"source_id": ""}, {"source_id": " "}, {"account_id": ""}, {"account_id": []},
])
def test_other_or_incomplete_entity_never_lends_its_inventory(change):
    assert classify(rows=[part(**change)])["kind"] == "review"


@pytest.mark.parametrize("change", [
    {"id": None}, {"tracking_number": "UNKNOWN"}, {"tracking_number_complete": False},
    {"tracking_number_complete": 1}, {"carrier": None}, {"absent": True},
])
def test_bad_aggregate_identity_or_absence_cannot_gain_ready(change):
    assert classify(parcel(**change))["kind"] == "review"


@pytest.mark.parametrize("rows", [[], (), None, {}, "invalid", [None], ["invalid"]])
def test_invalid_private_parts_cannot_confirm_waiting(rows):
    assert build_pickup_action(parcel(), rows)["kind"] == "review"


def test_fengchao_partial_positive_row_is_allowed_but_omitted_cached_row_is_not():
    assert classify(rows=[part("fengchao", account_status="partial")])["kind"] == "ready"
    old = part("fengchao", account_status="partial", seen_at=OLD_ROUND)
    assert classify(rows=[old])["kind"] == "review"


@pytest.mark.parametrize("health", ["auth_expired", "network_error", "verification_required", "syncing", "connected", "paused"])
@pytest.mark.parametrize("code", ["01-02-0034", ""])
def test_failed_fengchao_or_native_pickup_is_not_demoted_to_historical_records(health, code):
    p = parcel(pickup_code=code, pickup_verification=deepcopy(RECEIPT))
    for provider in ("fengchao", "pdd"):
        row = part(provider, pickup_code=code, account_status=health)
        assert classify(p, [row])["kind"] == "review"


def test_cainiao_requires_current_code_latest_explicit_waiting_and_unambiguous_projection():
    row = part("cainiao", events=[deepcopy(WAIT)])
    assert classify(rows=[row])["kind"] == "ready"
    assert classify(parcel(pickup_verification=deepcopy(RECEIPT)), [row])["kind"] == "review"
    assert classify(parcel(pickup_code=""), [{**row, "pickup_code": ""}])["kind"] == "review"


@pytest.mark.parametrize("changes", [
    {"seen_at": OLD_ROUND}, {"_pickup_auth_current": False}, {"query_suspended": True},
    {"account_status": "auth_expired"}, {"events": []}, {"events": [None]},
    {"events": [{"time": "今天 12:00", "text": WAIT["text"]}]},
    {"events": [{"time": "2026-02-01", "text": WAIT["text"]}]},
    {"events": [{"time": "2026-02-01 18:01:02", "text": "即将入柜，尚未入柜。"}]},
    {"events": [{"time": "2026-02-01 18:01:02", "text": "代收点已投递，凭取件码领取。"}]},
    {"events": [deepcopy(WAIT), {"text": "其他节点无日期。"}]},
    {"events": [deepcopy(WAIT), {"time": "2026-02-01 19:01:02", "text": "包裹已由本人取走。"}]},
])
def test_cainiao_unverified_or_ambiguous_current_code_is_review_not_ready(changes):
    assert classify(rows=[part("cainiao", **{"events": [deepcopy(WAIT)], **changes})])["kind"] == "review"


def test_real_cainiao_source_waiting_label_can_disambiguate_generic_text():
    event = {"time": WAIT["time"], "text": "合成站点状态已更新。", "stage": "待取件", "stage_origin": "source"}
    assert classify(rows=[part("cainiao", events=[event])])["kind"] == "ready"
    event["stage_origin"] = "derived"
    assert classify(rows=[part("cainiao", events=[event])])["kind"] == "review"


def test_malformed_source_stage_or_wrong_cainiao_scope_cannot_gain_ready():
    event = {"time": WAIT["time"], "text": "合成站点状态已更新。", "stage": {}, "stage_origin": "source"}
    assert classify(rows=[part("cainiao", events=[event])])["kind"] == "review"
    assert classify(rows=[part("cainiao", events=[deepcopy(WAIT)], source_scope="assistant_pickup")])["kind"] == "review"


def test_fresh_explicit_waiting_without_a_code_is_review_even_if_receipt_projection_disagrees():
    p = parcel(pickup_code="", pickup_verification=deepcopy(RECEIPT))
    assert classify(p, [part("cainiao", pickup_code="", events=[deepcopy(WAIT)])])["kind"] == "review"


@pytest.mark.parametrize("text", [
    "合成包裹已暂存至合成站，已取消取件。",
    "合成包裹已暂存至合成站，取消本次取件。",
    "合成包裹已暂存至合成站，取件信息已取消。",
    "合成包裹已暂存至合成站，取件信息作废。",
    "合成包裹已暂存至合成站，取件码已作废。",
    "合成包裹已暂存至合成站，请勿取件。",
    "合成包裹已暂存至合成站，请勿领取。",
    "合成包裹已暂存至合成站，请不要前往取件。",
])
def test_cainiao_cancelled_pickup_is_review_without_manufacturing_collection(text):
    p, rows = parcel(), [part("cainiao", events=[{"time": WAIT["time"], "text": text}])]
    before = deepcopy((p, rows))
    assert classify(p, rows)["kind"] == "review"
    assert (p, rows) == before and p["status"] == "pending"


@pytest.mark.parametrize("text", [
    "合成包裹已暂存至合成站，客服已取消投诉，请及时取件。",
    "合成包裹已暂存至合成站，您可以取件后取消投诉。",
    "合成包裹已暂存至合成站，请勿忘记取件。",
    "合成包裹已暂存至合成站，请勿向他人泄露取件码。",
])
def test_unrelated_cancellation_or_caution_does_not_negate_waiting(text):
    assert classify(rows=[part("cainiao", events=[{"time": WAIT["time"], "text": text}])])["kind"] == "ready"


@pytest.mark.parametrize("flag", ["status_conflict", "pickup_code_conflict", "carrier_conflict", "owner_conflict",
                                  "manual_override_needs_review", "trace_lifecycle_conflict"])
def test_concrete_risks_outrank_all_current_inventory(flag):
    assert classify(parcel(**{flag: True}))["kind"] == "review"


@pytest.mark.parametrize("value", [True, "true", {}, [], "uncertain"])
def test_invalid_non_false_risk_values_fail_closed(value):
    assert classify(parcel(status_conflict=value))["kind"] == "review"


@pytest.mark.parametrize("change", [{"status": "collected"}, {"manual_collected": True}])
def test_completion_is_not_reopened_unless_current_native_inventory_conflicts(change):
    p = parcel(**change)
    assert classify(p, [part("cainiao")])["kind"] == "none"
    assert classify(p, [part()])["kind"] == "review"


@pytest.mark.parametrize("value", [None, "true", 1, "false"])
def test_invalid_manual_status_is_not_silently_coerced(value):
    assert classify(parcel(manual_collected=value))["kind"] == "review"


def test_transit_is_not_a_pickup_but_current_stock_contradiction_is_review():
    assert classify(parcel(status="in_transit", pickup_code=""), [part("cainiao", status="in_transit")])["kind"] == "none"
    assert classify(parcel(status="in_transit", pickup_code=""))["kind"] == "review"
    assert classify(parcel(status="in_transit"), [part("cainiao", status="in_transit")])["kind"] == "review"


@pytest.mark.parametrize("status", ["in_transit", "exception", "unknown"])
@pytest.mark.parametrize("matching", [False, True])
def test_nonpending_absent_history_without_current_pickup_is_none(status, matching):
    p = parcel(status=status, absent=True, pickup_code="")
    rows = [part("cainiao", absent=True, status=status, pickup_code="")] if matching else []
    before = deepcopy((p, rows))
    assert classify(p, rows)["kind"] == "none"
    assert (p, rows) == before


@pytest.mark.parametrize("status", ["in_transit", "exception", "unknown"])
@pytest.mark.parametrize("proof", ["native", "code"])
def test_nonpending_absence_does_not_override_current_native_or_code_conflict(status, proof):
    p = parcel(status=status, absent=True, pickup_code="" if proof == "native" else "OLD-CODE")
    rows = [part("fengchao")] if proof == "native" else [part("cainiao", absent=True, status=status)]
    assert classify(p, rows)["kind"] == "review"


def test_generic_receipt_records_are_retained_without_asserting_collection_or_current_pickup():
    p = parcel(pickup_code="", pickup_verification=deepcopy(RECEIPT))
    rows = [part("cainiao", pickup_code="", events=[
        {"time": WAIT["time"], "text": "代收点已投递，凭取件码领取。"}])]
    before = deepcopy((p, rows))
    assert classify(p, rows) == {"kind": "records_only", "label": "收件记录",
                                "reason": "只有代收、投递或历史清单记录，不计入当前待取。"}
    assert (p, rows) == before
    assert p["status"] == "pending" and p["manual_collected"] is False


@pytest.mark.parametrize("code", ["", "OLD-CODE"])
def test_all_matching_explicitly_absent_sources_are_records_without_asserting_collection(code):
    p = parcel(absent=True, pickup_code=code)
    rows = [part(absent=True, pickup_code=code),
            part("fengchao", absent=True, pickup_code=code, account_id="SYNTHETIC_SECOND_ACCOUNT")]
    before = deepcopy((p, rows))
    assert classify(p, rows) == {
        "kind": "records_only", "label": "收件记录",
        "reason": "已从清单移除的收件记录，原取件码与物流记录已保留。"}
    assert (p, rows) == before and p["status"] == "pending" and not p["manual_collected"]


@pytest.mark.parametrize("absent", [False, None, 0, 1, "true"])
def test_absent_aggregate_with_any_unproven_or_present_matching_source_stays_review(absent):
    rows = [part(absent=True), part("fengchao", absent=absent)]
    assert classify(parcel(absent=True), rows)["kind"] == "review"


@pytest.mark.parametrize("rows", [[], None, [None], [part(absent=True, id="OTHER_GROUP")]])
def test_absent_aggregate_needs_a_same_entity_explicit_removal(rows):
    assert build_pickup_action(parcel(absent=True), rows)["kind"] == "review"


@pytest.mark.parametrize("flag", ["status_conflict", "pickup_code_conflict", "carrier_conflict", "owner_conflict",
                                  "manual_override_needs_review", "trace_lifecycle_conflict"])
def test_real_conflicts_still_outrank_complete_list_removal(flag):
    assert classify(parcel(absent=True, **{flag: True}), [part(absent=True)])["kind"] == "review"


def test_complete_inventory_removal_overrides_only_an_old_paused_shopping_hint():
    p = parcel(pickup_code="", pickup_verification=deepcopy(RECEIPT))
    shopping = part("pdd", source_id="shopping:SYNTHETIC_ONE", source_scope=None,
                    _current_inventory=False, query_suspended=True, account_status="paused",
                    pickup_code="OLD-CODE", events=[deepcopy(WAIT)])
    removed = part(absent=True, _current_inventory=False, pickup_code="OLD-CODE")
    before = deepcopy((p, [shopping, removed]))
    assert classify(p, [shopping, removed])["kind"] == "records_only"
    assert (p, [shopping, removed]) == before
    # Without the reconciled receipt/removal proof, that historical hint alone
    # is not permission to take the row out of review.
    assert classify({**p, "pickup_verification": None}, [shopping, removed])["kind"] == "review"


def test_record_only_does_not_swallow_new_current_native_positive():
    p = parcel(pickup_verification=deepcopy(RECEIPT))
    for provider in ("fengchao", "pdd"):
        assert classify(p, [part(provider)])["kind"] == "ready"
        assert classify({**p, "pickup_code": ""}, [part(provider, pickup_code="")])["kind"] == "code_missing"


def test_old_projected_code_without_current_inventory_stays_review():
    p = parcel(pickup_verification=deepcopy(RECEIPT))
    row = part("cainiao", account_status="auth_expired", _pickup_auth_current=False)
    assert classify(p, [row])["kind"] == "review"


def test_retired_shopping_codes_stay_searchable_history_without_new_pickup_action():
    p = parcel(pickup_verification=deepcopy(RECEIPT))
    row = part(source_scope=None, source_id="shopping:SYNTHETIC_ONE", _current_inventory=False,
               query_suspended=True, account_status="paused", events=[deepcopy(WAIT)])
    before = deepcopy((p, row))
    assert classify(p, [row])["kind"] == "records_only"
    assert (p, row) == before and p["pickup_code"] == "01-02-0034"
    assert classify({**p, "pickup_verification": None}, [row])["kind"] == "review"


@pytest.mark.parametrize("change", [{"query_suspended": False}, {"account_status": "auth_expired"},
                                     {"account_status": "network_error"}, {"account_status": "partial"}])
def test_only_explicitly_paused_code_provenance_may_be_historical(change):
    p = parcel(pickup_verification=deepcopy(RECEIPT))
    row = part(**{"source_scope": None, "source_id": "shopping:SYNTHETIC_ONE", "_current_inventory": False,
                  "query_suspended": True, "account_status": "paused", **change})
    assert classify(p, [row])["kind"] == "review"


def test_retired_code_cannot_hide_another_current_or_unverified_positive():
    p = parcel(pickup_verification=deepcopy(RECEIPT))
    retired = part(source_scope=None, source_id="shopping:SYNTHETIC_ONE", _current_inventory=False,
                   query_suspended=True, account_status="paused")
    for row in (part("fengchao", pickup_code="", account_status="auth_expired"),
                part(pickup_code="", account_status="network_error", _current_inventory=False),
                part("cainiao", pickup_code="", events=[deepcopy(WAIT)])):
        assert classify(p, [retired, row])["kind"] == "review"


@pytest.mark.parametrize("value", [None, "receipt_uncertain", {}, {"kind": "receipt_uncertain"},
                                   {"kind": "receipt_uncertain", "label": "", "message": "合成"},
                                   {"kind": "receipt_uncertain", "label": "合成", "message": 9}])
def test_untrusted_receipt_metadata_cannot_remove_a_pending_record(value):
    p = parcel(pickup_code="", pickup_verification=value)
    assert classify(p, [part("cainiao", pickup_code="")])["kind"] == "review"


@pytest.mark.parametrize("value", [None, "invalid", 1, [], {"record_kind": "order"}])
def test_non_parcel_input_has_no_pickup_action(value):
    assert build_pickup_action(value, [part()])["kind"] == "none"


def test_controlled_dto_never_leaks_source_message_and_has_exact_public_schema():
    secret_text = "SYNTHETIC_SECRET_NOT_FOR_UI https://invalid.test/private?token=SYNTHETIC"
    p = parcel(pickup_code="", pickup_verification={**RECEIPT, "message": secret_text})
    result = classify(p, [part("cainiao", pickup_code="", status_raw=secret_text)])
    assert set(result) == {"kind", "label", "reason"} and result["kind"] in KINDS
    assert secret_text not in str(result) and "SYNTHETIC" not in str(result)
