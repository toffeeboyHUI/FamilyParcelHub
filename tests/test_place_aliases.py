"""Synthetic user preferences; no private place names or platform requests."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from app.pickup_places import location_groups
from app.place_aliases import (PlaceAliasError, current_pickup, place_catalog,
                               place_key, validate_group, validate_groups)

NOW = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
A, B, C = "合成门口驿站", "合成菜鸟驿站", "合成东门代收点"


def group(identity="a", display="合成小区驿站", aliases=None):
    return {"id": identity * 32, "display_name": display, "aliases": aliases or [A, B]}


def parcel(identity, place, **extra):
    return {"id": identity, "status": "pending", "location": place,
            "pickup_code": "SYNTHETIC-CODE", "tracking_number": "SYNTHETIC-" + identity,
            "events": [{"text": "合成待领取", "time": "2026-10-24 10:00:00"}],
            "pickup_code_sources": [{"provider": "cainiao", "location": place,
                "pickup_code": "SYNTHETIC-CODE", "status": "pending", "eligible": True}], **extra}


def test_explicit_validation_is_bounded_deterministic_and_never_mutates_body():
    body = {"display_name": " 合成统一地点 ", "aliases": [B, A, " 合成门口驿站 "]}
    before = deepcopy(body)
    validated = validate_group(body)
    assert validated["display_name"] == "合成统一地点" and set(validated["aliases"]) == {A, B}
    assert validated == validate_group({**body, "aliases": list(reversed(body["aliases"]))})
    assert body == before
    assert place_key("合成 Ａ 区") == place_key("合成A区")
    assert place_key(None) == ""


@pytest.mark.parametrize("body", [None, [], {}, {"display_name": A},
    {"display_name": A, "aliases": [A], "credentials": "SYNTHETIC-UNEXPECTED"},
    {"display_name": "", "aliases": [A]}, {"display_name": "x" * 121, "aliases": [A]},
    {"display_name": A, "aliases": []}, {"display_name": A, "aliases": [A] * 31},
    {"display_name": A, "aliases": "not-a-list"}, {"display_name": A, "aliases": [None]},
    {"display_name": A, "aliases": ["x" * 513]}, {"display_name": "合成\n地点", "aliases": [A]},
    {"display_name": A, "aliases": ["合成\x00地点"]}])
def test_invalid_preference_is_not_accepted(body):
    with pytest.raises(PlaceAliasError) as error:
        validate_group(body)
    assert error.value.kind == "invalid"


@pytest.mark.parametrize("body", [
    {"display_name": "另一合成地点", "aliases": [A]},
    {"display_name": A, "aliases": [C]},
    {"display_name": "合成小区驿站", "aliases": [C]},
    {"display_name": "另一合成地点", "aliases": ["合成 小区驿站"]},
])
def test_alias_or_display_collision_across_groups_is_an_explicit_conflict(body):
    with pytest.raises(PlaceAliasError) as error:
        validate_group(body, [group()])
    assert error.value.kind == "conflict"


def test_editing_one_group_skips_only_its_own_old_names():
    saved = [group(), group("b", "合成西门站", ["合成西门驿站"])]
    assert validate_group({"display_name": "合成统一新名", "aliases": [A, C]}, saved, "a" * 32)
    with pytest.raises(PlaceAliasError):
        validate_group({"display_name": "合成西门站", "aliases": [A]}, saved, "a" * 32)


def test_saved_group_id_and_collection_limits_are_strict():
    for groups in ([{**group(), "id": "../invalid"}], [group(), group()], "bad", [group()] * 101):
        with pytest.raises(PlaceAliasError):
            validate_groups(groups)
    existing = [{"id": f"{index:032x}", "display_name": f"合成地点{index}", "aliases": [f"合成原名{index}"]} for index in range(100)]
    with pytest.raises(PlaceAliasError):
        validate_group({"display_name": "合成新地点", "aliases": [A]}, existing)
    assert validate_group({"display_name": "合成新地点", "aliases": [A]}, existing, existing[0]["id"])


def test_manual_names_join_distinct_parcels_only_after_explicit_user_preference():
    rows = [parcel("A", A), parcel("B", B)]
    before = deepcopy(rows)
    auto = location_groups(rows, now=NOW)
    assert auto[0]["location_group_id"] != auto[1]["location_group_id"]
    result = location_groups(rows, [group()], NOW)
    assert len(result) == 2 and {item["id"] for item in result} == {"A", "B"}
    assert {item["location_display"] for item in result} == {"合成小区驿站"}
    assert all(item["location_merge_reason"] == "manual" for item in result)
    assert all(item["location_manual_group_id"] == "a" * 32 for item in result)
    assert rows == before
    for original, projected in zip(rows, result):
        for key in ("id", "tracking_number", "status", "pickup_code", "events", "pickup_code_sources", "location"):
            assert projected[key] == original[key]
        assert projected["location_original_names"] == [original["location"]]
        assert all(source["kind"] == "manual" for source in projected["location_alias_sources"])


def test_revoking_or_editing_preference_reprojects_original_records_without_history_mutation():
    rows = [parcel("A", A), parcel("B", B)]
    projected = location_groups(rows, [group()], NOW)
    revoked = location_groups(projected, [], NOW)
    assert [item["location_display"] for item in revoked] == [A, B]
    assert all("location_manual_group_id" not in item for item in revoked)
    edited = location_groups(projected, [group(display="合成重新命名")], NOW)
    assert {item["location_display"] for item in edited} == {"合成重新命名"}
    assert [item["location"] for item in projected] == [A, B]


@pytest.mark.parametrize("change", [
    {"status": "collected"}, {"manual_collected": True}, {"absent": True},
    {"status": "in_transit"}, {"record_kind": "order"},
    {"events": [{"text": "合成旧待取", "time": "2026-08-01 10:00:00"}]},
])
def test_collected_or_historical_records_keep_original_place(change):
    record = parcel("A", A, **change)
    result = location_groups([record], [group()], NOW)[0]
    assert result["location_display"] == A and result["location"] == A
    assert result["location_merge_reason"] == "original"
    assert "location_manual_group_id" not in result


@pytest.mark.parametrize("times", [[], ["昨天 10:00"], ["2026-08-01 10:00:00", ""],
                                   ["2026-02-30 10:00:00"], ["2026-10-24 10:00:00"]])
def test_undated_or_current_event_is_never_automatically_hidden_as_history(times):
    record = parcel("A", A, events=[{"text": "合成节点", "time": time} for time in times])
    assert current_pickup(record, NOW)
    assert location_groups([record], [group()], NOW)[0]["location_display"] == "合成小区驿站"


def test_auto_evidence_can_extend_one_manual_group_but_never_bridge_two_explicit_groups():
    source = lambda name: {"provider": "cainiao", "location": name, "pickup_code": "SYNTHETIC-CODE", "status": "pending", "eligible": True}
    row = parcel("A", A, pickup_code_sources=[source(A), source(B), source(C)])
    one = location_groups([row], [group(aliases=[B])], NOW)[0]
    assert one["location_display"] == "合成小区驿站" and C in one["location_aliases"]
    assert next(entry for entry in one["location_alias_sources"] if entry["name"] == C)["kind"] == "same_parcel_same_code"
    saved = [group(aliases=[B]), group("b", "合成另一站", [C])]
    unknown_primary = location_groups([row], saved, NOW)[0]
    assert unknown_primary["location_display"] == A and unknown_primary["location_alias_conflict"]
    primary = location_groups([{**row, "location": B}], saved, NOW)[0]
    assert primary["location_display"] == "合成小区驿站" and C not in primary["location_aliases"]
    assert C in primary["location_original_names"]


def test_conflicts_are_preserved_and_malformed_manual_groups_fail_closed():
    row = parcel("A", A, pickup_code_conflict=True, status_conflict=True)
    projected = location_groups([row], [group()], NOW)[0]
    assert projected["pickup_code_conflict"] is True and projected["status_conflict"] is True
    invalid = [group(), group("b", "合成另一地点", [A])]
    assert location_groups([row], invalid, NOW)[0]["location_display"] == A


def test_catalog_counts_physical_parcels_once_and_uses_only_actual_source_names():
    row = parcel("A", A)
    row["pickup_code_sources"] *= 3
    row["location_aliases"] = ["SYNTHETIC-DERIVED-NOT-A-SOURCE"]
    rows = [row, deepcopy(row), parcel("OLD", B, status="collected")]
    before = deepcopy(rows)
    entries = {entry["name"]: entry for entry in place_catalog(rows, [group()], NOW)}
    assert entries[A]["current_count"] == entries[A]["total_count"] == 1
    assert entries[A]["providers"] == ["cainiao"]
    assert entries[B]["current_count"] == 0 and entries[B]["total_count"] == 1
    assert entries[A]["group_id"] == "a" * 32
    assert "SYNTHETIC-DERIVED-NOT-A-SOURCE" not in entries and rows == before
    assert place_catalog([], [group()], NOW)[0]["total_count"] == 0


def test_source_using_the_user_canonical_spelling_is_owned_by_that_saved_group():
    canonical = group()["display_name"]
    entry = next(entry for entry in place_catalog([parcel("CANONICAL", canonical)], [group()], NOW)
                 if entry["name"] == canonical)
    assert entry["group_id"] == "a" * 32 and entry["current_count"] == 1
    assert location_groups([parcel("CANONICAL", canonical)], [group()], NOW)[0]["location_manual_group_id"] == "a" * 32
