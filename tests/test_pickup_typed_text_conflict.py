"""Same-row recipient-terminal conflict is visible but has no stock authority."""
from dataclasses import replace
import json
import pytest
from app.mobile_feed import build_mobile_feed
from app.providers.base import SyncResult
from app.source_scopes import INVENTORY_MARKER, TEXT_CONFLICT_BASIS, pickup_text_terminal
from test_source_scope_foundation import hub, account, config, parcel, save, protected, PICKUP, RECEIVE, WITHDRAWN


TEXTS = [WITHDRAWN["text"], "您的快件已派送至本人，如有疑问请联系网点", "本人已签收"]


def raw(hub, source):
    return hub.decode(hub.query("SELECT payload FROM source_parcels WHERE source_id=?", (source,))[0]["payload"])


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("prior_taken", [False, True])
def test_partial_same_row_terminal_keeps_new_code_and_explicit_mobile_warning(hub, text, prior_taken):
    aid, version = account(hub)
    rev = config(hub, aid, version, [PICKUP])
    row = parcel(PICKUP, status_raw=text, updated_at="", collected_at="", events=[], pickup_code="NEW-CONFLICT-CODE")
    if prior_taken:
        old = replace(row, status="collected", pickup_code="", status_raw=WITHDRAWN["text"],
            updated_at=WITHDRAWN["time"], collected_at=WITHDRAWN["time"], events=[WITHDRAWN])
        assert save(hub, aid, version, rev, PICKUP, [old])
    assert save(hub, aid, version, rev, PICKUP, [row], complete=False)
    original = raw(hub, row.source_id)
    marker = original[INVENTORY_MARKER]
    assert marker["basis"] == TEXT_CONFLICT_BASIS and marker["pending"]["status_raw"] == text
    if prior_taken:
        assert original["status"] == "collected" and original["collected_at"] == WITHDRAWN["time"]
    view = hub.parcels()[0]
    assert view["status"] == "pending" and view["pickup_code"] == row.pickup_code
    assert view["status_raw"] == text and view["updated_at"] == view["collected_at"] == ""
    assert view["status_conflict"] and view["needs_review"] and view["pickup_code_needs_review"]
    assert not view["absent"]
    assert view["pickup_verification"]["label"] == "平台待取清单与取走原文冲突，请核对"
    assert view["pickup_verification"]["event_time"] == ""
    assert INVENTORY_MARKER not in json.dumps(view)
    mobile = build_mobile_feed({"parcels": [view], "phones": [], "accounts": hub.accounts()})["parcels"][0]
    assert mobile["pickup_verification"] == view["pickup_verification"]
    assert mobile["pickup_code"] == row.pickup_code and mobile["status_raw"] == text
    assert mobile["updated_at"] == mobile["collected_at"] == ""
    assert raw(hub, row.source_id) == original  # Read/feed never rewrites physical facts.


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("explicit_ids", [False, True])
def test_complete_stock_cannot_grant_same_row_typed_terminal_even_without_ids(hub, text, explicit_ids):
    aid, version = account(hub)
    rev = config(hub, aid, version, [PICKUP])
    row = parcel(PICKUP, status_raw=text, events=[], updated_at="")
    before = protected(hub)
    result = SyncResult([row], source_scope=PICKUP,
        current_inventory_source_ids=(row.source_id,) if explicit_ids else ())
    with pytest.raises(ValueError, match="terminal text"):
        hub.success(aid, result, expected_version=version, expected_scope_revision=rev)
    assert protected(hub) == before


@pytest.mark.parametrize("text", ["您的快件已投递", "已签收", "自提柜已签收", "500", "2",
    "本人尚未领取", "派送至本人失败", "快递员已揽件", "合成：包裹到站，联系电话网点处理"])
def test_generic_or_negative_status_never_becomes_recipient_terminal_conflict(text):
    assert not pickup_text_terminal(text)


def test_later_coherent_native_snapshot_clears_conflict_without_touching_raw_time(hub):
    aid, version = account(hub)
    rev = config(hub, aid, version, [PICKUP])
    row = parcel(PICKUP, status_raw=TEXTS[0], events=[], updated_at="", pickup_code="CONFLICT-CODE")
    assert save(hub, aid, version, rev, PICKUP, [row], complete=False)
    assert hub.parcels()[0]["pickup_verification"]
    coherent = replace(row, status_raw="合成：包裹在柜，请凭码领取", pickup_code="COHERENT-CODE")
    result = SyncResult([coherent], source_scope=PICKUP, current_inventory_source_ids=(row.source_id,))
    assert hub.success(aid, result, expected_version=version, expected_scope_revision=rev)
    view = hub.parcels()[0]
    assert view["status"] == "pending" and view["pickup_code"] == coherent.pickup_code
    assert not view["status_conflict"] and not view["pickup_code_needs_review"] and view["pickup_verification"] is None
    assert view["updated_at"] == view["collected_at"] == "" and view["events"] == []


def test_text_conflict_marker_does_not_borrow_other_scope_success_or_reauth(hub):
    aid, version = account(hub)
    rev = config(hub, aid, version, [PICKUP, RECEIVE])
    row = parcel(PICKUP, status_raw=TEXTS[0], events=[], updated_at="", pickup_code="CONFLICT-CODE")
    old = replace(row, status="collected", pickup_code="", updated_at=WITHDRAWN["time"],
        collected_at=WITHDRAWN["time"], events=[WITHDRAWN])
    assert save(hub, aid, version, rev, PICKUP, [old])
    assert save(hub, aid, version, rev, PICKUP, [row], complete=False)
    assert save(hub, aid, version, rev, RECEIVE, [])
    assert hub.parcels()[0]["pickup_verification"]
    assert hub.save_credentials(aid, {"synthetic": "new auth"}, expected_version=version, confirmed=True)
    view = hub.parcels()[0]
    assert view["status"] == "collected" and view["pickup_verification"] is None and not view["pickup_code"]


@pytest.mark.parametrize("text", TEXTS)
def test_actual_assistant_parser_through_store_and_mobile_retains_visible_conflict(hub, text):
    from test_pdd_assistant import bundle, CREDENTIALS
    from app.providers.pdd_assistant import parse_assistant_bundle
    value = bundle()
    value["entries"][-1]["data"]["combine_list"][0]["track_desc"] = text
    parsed = parse_assistant_bundle(value, CREDENTIALS, scopes=(PICKUP,))
    assert not parsed.errors
    result = parsed.results[PICKUP]
    assert not result.complete and result.current_inventory_source_ids == ()
    assert result.parcels[0].status == "pending" and result.parcels[0].pickup_code
    aid, version = account(hub)
    rev = config(hub, aid, version, [PICKUP])
    assert hub.success(aid, result, expected_version=version, expected_scope_revision=rev)
    row = hub.parcels()[0]
    mobile = build_mobile_feed({"parcels": [row], "phones": [], "accounts": hub.accounts()})["parcels"][0]
    assert mobile["status"] == "pending" and mobile["pickup_code"] == result.parcels[0].pickup_code
    assert mobile["pickup_verification"]["kind"] == "receipt_uncertain"
    assert "取走原文冲突" in mobile["pickup_verification"]["label"]
    assert mobile["updated_at"] == mobile["collected_at"] == "" and mobile["events"] == []
    assert mobile["status_raw"] == result.parcels[0].status_raw
