"""Deep allowlists and number provenance on wholly synthetic Android snapshots."""
from copy import deepcopy
import json

import pytest

from app.mobile_feed import build_mobile_feed, link_account_phones, present_phone, write_mobile_feed


SECRET = "SYNTHETIC_PRIVATE_MUST_NOT_LEAK"
NUMBER = "19000000101"


def test_family_notes_are_optional_bounded_and_redact_embedded_phone_numbers():
    data = snapshot()
    assert "note" not in build_mobile_feed(data)["phones"][0]
    data["phones"][0]["note"] = "备用收件 " + NUMBER + " " + "长" * 220
    row = build_mobile_feed(data)["phones"][0]
    assert row["note"].startswith("备用收件 190****0101")
    assert NUMBER not in row["note"]
    assert len(row["note"]) == 200


def snapshot():
    source = {"provider": "fengchao", "label": "SYNTHETIC_ACCOUNT", "account_id": "SYNTHETIC-A",
              "status": "pending", "pickup_code": "TEST-ONLY-123", "location": "合成丰巢柜", "eligible": True,
              "event_at": "2026-10-22 10:00", "seen_at": "2026-10-22 12:00", "credentials": {"token": SECRET}}
    return {"credentials": SECRET, "phones": [{"id": "SYNTHETIC-PHONE", "phone": NUMBER, "owner": "合成家人", "cookies": SECRET}],
            "accounts": [{"id": "SYNTHETIC-A", "provider": "fengchao", "label": "SYNTHETIC_ACCOUNT", "status": "partial", "phone_full": NUMBER, "credentials": SECRET},
                         {"id": "SYNTHETIC-B", "provider": "pdd", "label": "SYNTHETIC_SECOND_ACCOUNT", "status": "ready", "authorization": SECRET}],
            "parcels": [{"id": "SYNTHETIC-PARCEL", "provider": "fengchao", "account_id": "SYNTHETIC-A", "status": "pending",
                         "phone": "190••••0101", "recipient_phone_ids": ["SYNTHETIC-PHONE"], "pickup_code": "TEST-ONLY-123", "location": "合成丰巢柜",
                         "credentials": {"cookie_jar": SECRET}, "raw": {"arbitrary": SECRET}, "sources": [source], "pickup_code_sources": [source],
                         "pickup_attention": {"kind": "retained", "label": "丰巢滞留中", "token": SECRET},
                         "events": [{"time": "2026-10-22 10:00", "text": "合成真实入柜记录", "stage": "入柜", "stage_origin": "source", "raw": SECRET,
                                     "sources": [{"provider": "fengchao", "label": "SYNTHETIC_ACCOUNT", "cookies": SECRET}],
                                     "stages": [{"stage": "入柜", "origin": "source", "provider": "fengchao", "label": "SYNTHETIC_ACCOUNT", "raw": SECRET}]}]}]}


def test_deep_allowlist_keeps_codes_accounts_event_provenance_and_no_secrets():
    value = snapshot()
    original = deepcopy(value)
    result = build_mobile_feed(value, generated_at="SYNTHETIC-GENERATED")
    assert value == original
    assert SECRET not in json.dumps(result, ensure_ascii=False)
    assert set(result) == {"schema_version", "generated_at", "interval", "accounts", "phones", "parcels", "attention"}
    assert len(result["accounts"]) == 2 and result["accounts"][0]["status"] == "partial"
    parcel = result["parcels"][0]
    assert parcel["pickup_code"] == "TEST-ONLY-123"
    assert parcel["pickup_code_sources"][0]["pickup_code"] == "TEST-ONLY-123"
    assert parcel["pickup_code_sources"][0]["account_id"] == "SYNTHETIC-A"
    assert parcel["phone_full"] == NUMBER and parcel["phone_display_kind"] == "recipient"
    assert parcel["events"][0]["time"] == "2026-10-22 10:00"
    assert parcel["events"][0]["stages"][0]["stage"] == "入柜"
    assert "raw" not in parcel and "credentials" not in parcel["sources"][0]


@pytest.mark.parametrize("provider,origin", [("fengchao", "account"), ("pdd", "")])
def test_exact_login_fallback_is_account_identity_not_recipient(provider, origin):
    row = {"provider": provider, "phone_origin": origin, "account_id": "SYNTHETIC-A", "phone": "190••••0101"}
    result = present_phone(row, [], {"SYNTHETIC-A": NUMBER})
    assert result["phone_full"] == NUMBER and result["phone_display_kind"] == "account"


def test_pdd_empty_recipient_can_show_exact_account_identity_without_claiming_recipient():
    row = {"provider": "pdd", "account_id": "SYNTHETIC-A", "phone": "", "recipient_phone_ids": []}
    result = present_phone(row, [], {"SYNTHETIC-A": NUMBER})
    assert result["phone_full"] == NUMBER and result["phone_display_kind"] == "account"


@pytest.mark.parametrize("provider,origin", [("cainiao", ""), ("jd", ""), ("fengchao", "recipient")])
def test_mask_never_becomes_recipient_from_login_or_suffix(provider, origin):
    result = present_phone({"provider": provider, "phone_origin": origin, "account_id": "SYNTHETIC-A", "phone": "190••••0101"}, [], {"SYNTHETIC-A": NUMBER})
    assert result["phone_full"] == "" and result["phone_display_kind"] == "platform"


def test_ambiguous_recipients_are_not_resolved_by_input_phone_full_or_login():
    row = {"provider": "pdd", "account_id": "SYNTHETIC-A", "phone_full": NUMBER,
           "recipient_phone_ids": ["SYNTHETIC-1", "SYNTHETIC-2"]}
    result = present_phone(row, [{"id": "SYNTHETIC-1", "phone": NUMBER}, {"id": "SYNTHETIC-2", "phone": "19000000202"}], {"SYNTHETIC-A": NUMBER})
    assert result["phone_full"] == "" and result["phone_display_kind"] == "ambiguous"


def test_invalid_snapshot_does_not_replace_previous_export(tmp_path):
    target = tmp_path / "synthetic-export"
    proof = write_mobile_feed(target, snapshot())
    previous = (target / "latest.json").read_bytes()
    assert proof["bytes"] == len(previous) and proof["parcel_count"] == 1
    with pytest.raises(ValueError):
        write_mobile_feed(target, {"parcels": None})
    assert (target / "latest.json").read_bytes() == previous
    assert not list(target.glob(".feed-*.tmp"))


def test_non_string_nested_fields_do_not_smuggle_json_and_limits_are_bounded():
    value = snapshot()
    value["parcels"][0]["events"] = [{"time": {"token": SECRET}, "text": "X" * 8000, "sources": [{"provider": {"token": SECRET}}]}]
    result = build_mobile_feed(value, interval=1)
    assert result["interval"] == 300
    event = result["parcels"][0]["events"][0]
    assert event["time"] == "" and len(event["text"]) == 4000
    assert event["sources"][0]["provider"] == "" and SECRET not in json.dumps(result)


def test_atomic_replacement_failure_keeps_last_valid_feed_and_cleans_temporary_file(tmp_path, monkeypatch):
    write_mobile_feed(tmp_path, snapshot())
    previous = (tmp_path / "latest.json").read_bytes()

    def fail_replace(*_):
        raise OSError("SYNTHETIC_DISK_REPLACE_FAILURE")

    monkeypatch.setattr("app.mobile_feed.os.replace", fail_replace)
    with pytest.raises(OSError):
        write_mobile_feed(tmp_path, {**snapshot(), "parcels": []})
    assert (tmp_path / "latest.json").read_bytes() == previous
    assert not list(tmp_path.glob(".feed-*.tmp"))


def test_query_progress_and_source_times_are_bounded_whitelisted_and_not_snapshot_freshness():
    value = snapshot()
    value["accounts"][0].update(last_attempt="2026-10-22T10:00:00Z", last_success="2026-10-22T09:00:00Z")
    value["refresh"] = {"id": "SYNTHETIC_JOB", "state": "running", "started_at": "2026-10-22T10:00:00Z",
                        "total": 2, "completed": 1, "succeeded": 0, "failed": 1, "skipped": True,
                        "credentials": SECRET, "raw": SECRET}
    value["query_intervals"] = {"cainiao": 300, "fengchao": 300, "pdd": 900, "jd": 900,
                                "token": SECRET, "unknown_provider": 123, "invalid": True}
    result = build_mobile_feed(value, generated_at="2026-10-22T10:10:00Z")
    assert result["generated_at"] != result["accounts"][0]["last_success"]
    assert result["accounts"][0]["last_attempt"] == "2026-10-22T10:00:00Z"
    assert result["refresh"]["failed"] == 1 and result["refresh"]["skipped"] == 0
    assert set(result["query_intervals"]) == {"cainiao", "fengchao", "pdd", "jd"}
    assert SECRET not in json.dumps(result, ensure_ascii=False)


def test_pickup_verification_is_whitelisted_display_only_and_keeps_transport_time():
    value = snapshot()
    value["parcels"][0]["pickup_verification"] = {
        "kind": "receipt_uncertain", "label": "已投递 · 取走待核实", "message": "M" * 900,
        "event_time": "2026-10-20 10:00:00", "credentials": SECRET}
    original = deepcopy(value)
    result = build_mobile_feed(value, generated_at="2026-10-22T10:00:00Z")
    item = result["parcels"][0]
    assert value == original and item["status"] == "pending" and item["pickup_code"] == "TEST-ONLY-123"
    assert item["pickup_verification"]["event_time"] == "2026-10-20 10:00:00"
    assert len(item["pickup_verification"]["message"]) == 600
    assert SECRET not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("change", [{"status": "collected"}, {"manual_collected": True}, {"absent": True},
                                   {"pickup_verification": {"kind": "unknown", "credentials": SECRET}}])
def test_pickup_verification_does_not_survive_collection_absence_or_unknown_kind(change):
    value = snapshot()
    value["parcels"][0]["pickup_verification"] = {"kind": "receipt_uncertain", "label": "合成待核实"}
    value["parcels"][0].update(change)
    assert build_mobile_feed(value)["parcels"][0]["pickup_verification"] is None


def test_family_card_metadata_preserves_only_existing_phone_identity_and_safe_flags():
    value = snapshot()
    value["accounts"][0].update(phone_id="SYNTHETIC-PHONE", owner="合成家人", has_credentials=True, enabled=1)
    value["accounts"][1].update(phone_id="SYNTHETIC-DELETED-PHONE", has_credentials="true", enabled="false")
    original = deepcopy(value)
    result = build_mobile_feed(value)
    first, second = result["accounts"]
    assert first["id"] == "SYNTHETIC-A" and first["phone_id"] == "SYNTHETIC-PHONE"
    assert first["owner"] == "合成家人" and first["has_credentials"] and first["enabled"]
    assert second["phone_id"] == "" and not second["has_credentials"] and not second["enabled"]
    assert "phone_full" not in first and "credentials" not in first and "authorization" not in second
    assert value == original and SECRET not in json.dumps(result, ensure_ascii=False)


def test_family_linking_respects_explicit_unassignment_and_never_uses_mask_or_owner():
    phones = [{"id": "SYNTHETIC-P1", "phone": "19011110101"}, {"id": "SYNTHETIC-P2", "phone": "19022220101"}]
    accounts = [{"id": str(index), "owner": "同名合成家人", "phone": "190••••0101"} for index in range(5)]
    linked = link_account_phones(accounts, phones,
                                 {"0": "19011110101", "1": "19011110101", "2": "19022220101", "3": "190****0101"},
                                 {"1": None, "2": "SYNTHETIC-P1", "4": "SYNTHETIC-DELETED"})
    assert [row["phone_id"] for row in linked] == ["SYNTHETIC-P1", None, "SYNTHETIC-P1", None, None]
    assert [row["identity_source"] for row in linked] == ["exact_phone", None, "explicit", None, None]
    assert all("phone_id" not in row for row in accounts)

