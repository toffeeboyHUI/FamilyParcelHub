"""Synthetic station evidence; no live parcels or upstream requests."""
from copy import deepcopy

import pytest

from app.pickup_places import location_groups


def source(place, code="SYNTHETIC-CODE", **extra):
    return {"provider": "fengchao", "status": "pending", "eligible": True,
            "pickup_code": code, "location": place, **extra}


def parcel(identity, place, sources=(), **extra):
    return {"id": identity, "status": "pending", "location": place,
            "pickup_code_sources": list(sources), **extra}


def test_same_physical_parcel_same_active_code_proves_alias_without_mutation():
    original = [parcel("SYNTHETIC-P1", "合成东门丰巢柜", [source("合成东门丰巢柜"), source("合成花园东门智能柜")])]
    before = deepcopy(original)
    result = location_groups(original)
    assert original == before and result[0] is not original[0]
    assert set(result[0]["location_aliases"]) == {"合成东门丰巢柜", "合成花园东门智能柜"}
    assert result[0]["location"] == "合成东门丰巢柜"
    assert result[0]["location_merge_reason"] == "same_parcel_same_code"


def test_same_code_across_unrelated_parcels_is_not_alias_evidence():
    a, b = location_groups([parcel("SYNTHETIC-A", "合成东门丰巢柜", [source("合成东门丰巢柜")]),
                            parcel("SYNTHETIC-B", "合成西门智能柜", [source("合成西门智能柜")])])
    assert a["location_group_id"] != b["location_group_id"]
    assert a["location_aliases"] == ["合成东门丰巢柜"]
    assert b["location_aliases"] == ["合成西门智能柜"]


def test_same_code_different_full_waybill_and_recipient_stays_in_own_place():
    rows = [parcel("SYNTHETIC-A", "合成甲驿站", [source("合成甲驿站", "SYNTHETIC-SHARED")],
                   tracking_number="SYNTHETIC_WAYBILL_A", phone="19900000001"),
            parcel("SYNTHETIC-B", "合成乙驿站", [source("合成乙驿站", "SYNTHETIC-SHARED")],
                   tracking_number="SYNTHETIC_WAYBILL_B", phone="19900000002")]
    original = deepcopy(rows)
    result = location_groups(rows)
    assert [item["location_display"] for item in result] == ["合成甲驿站", "合成乙驿站"]
    assert result[0]["location_group_id"] != result[1]["location_group_id"]
    assert rows == original


@pytest.mark.parametrize("old_state", [{"status": "collected"}, {"manual_collected": True}, {"absent": True}])
def test_old_inactive_parcel_cannot_extend_current_station_alias(old_state):
    current, old = "合成当前甲驿站", "合成旧乙驿站"
    rows = [parcel("SYNTHETIC-CURRENT", current, [source(current)]),
            parcel("SYNTHETIC-OLD", old, [source(current), source(old)], **old_state)]
    result = location_groups(rows)
    assert result[0]["location_display"] == current
    assert result[0]["location_aliases"] == [current]
    assert result[1]["location_display"] == old
    assert result[1]["location_merge_reason"] == "original"


@pytest.mark.parametrize("source_state", [{"status": "collected"}, {"absent": True},
                                         {"eligible": False, "fallback_eligible": False}])
def test_old_inactive_source_cannot_extend_current_parcel_alias(source_state):
    current, old = "合成当前甲驿站", "合成旧乙驿站"
    record = parcel("SYNTHETIC-CURRENT", current, [source(current), source(old, **source_state)])
    result = location_groups([record])[0]
    assert result["location_display"] == current
    assert result["location_aliases"] == [current]
    # Original evidence remains available without changing current grouping.
    assert old in result["location_original_names"]


@pytest.mark.parametrize("change", [
    {"status": "collected"}, {"status": "in_transit"}, {"manual_collected": True},
    {"absent": True}, {"pickup_code_conflict": True},
])
def test_non_current_or_conflicted_parcel_does_not_create_alias(change):
    a, b = "合成东门丰巢柜", "合成东入口智能柜"
    result = location_groups([parcel("SYNTHETIC-P", a, [source(a), source(b)], **change)])[0]
    assert result["location_aliases"] == [a]


@pytest.mark.parametrize("change", [
    {"status": "collected"}, {"status": "unknown"}, {"absent": True},
    {"eligible": False}, {"eligible": 1}, {"pickup_code": "SYNTHETIC-OTHER"}, {"pickup_code": ""},
])
def test_non_active_or_different_code_source_cannot_prove_alias(change):
    a, b = "合成东门丰巢柜", "合成东入口智能柜"
    result = location_groups([parcel("SYNTHETIC-P", a, [source(a), source(b, **change)])])[0]
    assert result["location_aliases"] == [a]


def test_explicit_fallback_eligible_source_is_valid_evidence():
    a, b = "合成东门丰巢柜", "合成东入口智能柜"
    result = location_groups([parcel("SYNTHETIC-P", a, [source(a), source(b, eligible=False, fallback_eligible=True)])])[0]
    assert set(result["location_aliases"]) == {a, b}


@pytest.mark.parametrize("other", ["合成东门菜鸟驿站", "合成东门便利店"])
def test_incompatible_explicit_place_types_stay_separate(other):
    a = "合成东门丰巢柜"
    result = location_groups([parcel("SYNTHETIC-P", a, [source(a), source(other)])])[0]
    assert result["location_aliases"] == [a]


def test_compatible_alias_chain_is_deterministic_and_does_not_merge_parcel_records():
    a, b, c = "合成东门丰巢柜", "合成东门智能柜", "合成花园东门快递柜"
    original = [parcel("SYNTHETIC-A", a, [source(a), source(b)]),
                parcel("SYNTHETIC-B", b, [source(b, "SYNTHETIC-2"), source(c, "SYNTHETIC-2")])]
    forward, backward = location_groups(original), location_groups(list(reversed(original)))
    assert len(forward) == 2
    assert forward[0]["location_group_id"] == forward[1]["location_group_id"]
    assert {p["id"]: (p["location_group_id"], p["location_display"]) for p in forward} == {
        p["id"]: (p["location_group_id"], p["location_display"]) for p in backward}
    assert set(forward[0]["location_aliases"]) == {a, b, c}


def test_alias_chain_must_not_bridge_incompatible_cabinet_and_station_components():
    cabinet, ambiguous, station = "合成丰巢智能柜", "合成小区东门自提处", "合成小区东门菜鸟驿站"
    rows = [parcel("SYNTHETIC-A", cabinet, [source(cabinet), source(ambiguous)]),
            parcel("SYNTHETIC-B", station, [source(ambiguous, "SYNTHETIC-2"), source(station, "SYNTHETIC-2")])]
    for ordering in (rows, list(reversed(rows))):
        result = location_groups(ordering)
        assert all(not ({cabinet, station} <= set(p["location_aliases"])) for p in result)


def test_unicode_same_spelling_normalizes_but_empty_invalid_locations_are_not_invented():
    a, b = location_groups([parcel("SYNTHETIC-A", "合成 Ａ 区丰巢柜"), parcel("SYNTHETIC-B", "合成A区丰巢柜")])
    assert a["location_group_id"] == b["location_group_id"]
    assert location_groups([parcel("SYNTHETIC-EMPTY", None)])[0]["location_display"] == ""

