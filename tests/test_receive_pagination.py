"""Only synthetic native assistant pages; no platform/network/account fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import pytest
from test_pdd_assistant import bundle, parse, RECEIVE, PICKUP
from test_scoped_health_wording import assistant
from app.account_health import account_query_health


def page(offset, numbers, *, count=2, status=0):
    return {"kind": "list", "source": "network", "query_type": 0, "status_type": status,
        "offset": offset, "count": count, "data": {"track_info_list": [
            {"tracking_number": "SYNTHETIC_TRACK_" + str(n), "shipping_name": "合成快递"} for n in numbers]}}


def paged():
    value = bundle()
    first = page(0, [1, 2])
    first.update(source="ssr", page="search")
    value["entries"][1] = first
    value["entries"].insert(2, page(2, [3]))
    value["scoped_coverage"]["receive"] = {"complete": False, "status": "partial", "reason": "bounded_pagination", "rows_observed": 3,
        "pagination": {"pages_observed": 2, "rows_unique": 3, "terminal": True, "stop_reason": "terminal"}}
    return value


def test_native_contiguous_short_terminal_reads_more_but_never_grants_pickup_negative_inventory():
    value = paged()
    before = deepcopy(value)
    result = parse(value)
    receive = result.results[RECEIVE]
    assert not result.errors and len(receive.parcels) == 3
    assert receive.complete is False and receive.current_inventory_source_ids == ()
    assert receive.warnings[0] == "收件清单本轮3条（分页观察，非全量）。"
    assert result.results[PICKUP].complete is True and value == before


def test_duplicate_matching_ssr_network_page_is_counted_once_and_does_not_duplicate_parcels():
    value = paged()
    repeated = deepcopy(value["entries"][1]);repeated["source"] = "network";repeated.pop("page")
    value["entries"].insert(2, repeated)
    value["scoped_coverage"]["receive"]["rows_observed"] = 5
    result = parse(value)
    assert not result.errors and len(result.results[RECEIVE].parcels) == 3


@pytest.mark.parametrize("field,bad", [("terminal", False), ("pages_observed", True), ("pages_observed", 3),
    ("rows_unique", 4), ("rows_unique", 301), ("stop_reason", "page_limit"), ("stop_reason", "success"), ("secret", "SYNTHETIC_SECRET")])
def test_forged_pagination_metadata_cannot_be_accepted_or_damage_pickup(field, bad):
    value = paged();value["scoped_coverage"]["receive"]["pagination"][field] = bad
    result = parse(value)
    assert RECEIVE in result.errors and result.results[PICKUP].complete is True
    assert "SYNTHETIC_SECRET" not in str(result.errors[RECEIVE])


@pytest.mark.parametrize("case", ["gap", "mixed_tab", "mixed_size", "repeated_row", "after_terminal", "missing_baseline", "untyped_baseline"])
def test_broken_offset_chains_never_accept_a_claimed_terminal(case):
    value = paged();second = value["entries"][2]
    if case == "gap": second["offset"] = 4
    elif case == "mixed_tab": second["status_type"] = 500
    elif case == "mixed_size": second["count"] = 1
    elif case == "repeated_row": second["data"]["track_info_list"] = deepcopy(value["entries"][1]["data"]["track_info_list"][:1]);value["scoped_coverage"]["receive"]["pagination"]["rows_unique"] = 2
    elif case == "after_terminal":
        value["entries"].insert(3, page(4, []));value["scoped_coverage"]["receive"]["pagination"]["pages_observed"] = 3
    elif case == "missing_baseline": value["entries"][1]["offset"] = 6
    else:
        for key in ("offset", "count", "status_type"):value["entries"][1].pop(key)
        value["scoped_coverage"]["receive"]["pagination"]["pages_observed"] = 1
    result = parse(value)
    assert RECEIVE in result.errors and result.results[PICKUP].complete


def test_unconfirmed_sequence_preserves_observed_rows_and_does_not_claim_an_end():
    value = paged()
    for key in ("offset", "count", "status_type"):value["entries"][1].pop(key)
    value["scoped_coverage"]["receive"]["pagination"].update(pages_observed=1, terminal=False, stop_reason="sequence_unconfirmed")
    result = parse(value)
    assert not result.errors and len(result.results[RECEIVE].parcels) == 3
    assert not result.results[RECEIVE].complete


def test_partial_after_failed_later_page_keeps_valid_receive_and_complete_pickup():
    value = paged()
    value["scoped_coverage"]["receive"]["pagination"].update(terminal=False, stop_reason="query_failed")
    result = parse(value)
    assert not result.errors and result.results[PICKUP].complete
    assert "后页请求未完成" in result.results[RECEIVE].warnings[1]


def test_receive_complete_cannot_be_granted_even_for_a_real_terminal_sequence():
    value = paged();value["scoped_coverage"]["receive"]["complete"] = True
    result = parse(value)
    assert RECEIVE in result.errors and result.results[PICKUP].complete


def test_same_parcel_conflicting_code_across_pages_rejects_receive_without_losing_pickup():
    value = paged();duplicate = deepcopy(value["entries"][1]["data"]["track_info_list"][0]);duplicate["pick_code"] = "SYNTHETIC_CONFLICT"
    value["entries"][2]["data"]["track_info_list"] = [duplicate]
    result = parse(value)
    assert RECEIVE in result.errors and result.results[PICKUP].complete


def test_python_revalidates_actual_node_pagination_contract():
    value = paged()
    source = "import {assistantCoverage} from './assistant-preview.mjs';import {safeReceivePagination} from './assistant-pagination.mjs';const b=" + json.dumps(value, ensure_ascii=False) + ";b.scoped_coverage=assistantCoverage(b.entries,b.ssr,safeReceivePagination(b.entries));console.log(JSON.stringify(b));"
    result = subprocess.run(["node", "--input-type=module", "-e", source], cwd=Path(__file__).resolve().parents[1]/"browser-worker", check=True, capture_output=True, text=True, encoding="utf-8")
    result = parse(json.loads(result.stdout))
    assert not result.errors and len(result.results[RECEIVE].parcels) == 3 and result.results[PICKUP].complete


def test_controlled_paginated_health_wording_is_same_round_only_and_does_not_change_account():
    value = assistant(40)
    value["source_scopes"][-1]["message"] = "收件清单本轮40条（分页观察，非全量）。；本轮观察4页；达到本轮分页上限；不据此判定包裹已取走。"
    before = deepcopy(value)
    health = account_query_health(value)
    assert health["label"] == "待取已更新" and "分页观察，非全量" in health["reason"]
    assert value == before
    value["source_scopes"][-1]["last_success"] = "2026-10-22T04:05:06+00:00"
    assert account_query_health(value)["label"] != "待取已更新"
