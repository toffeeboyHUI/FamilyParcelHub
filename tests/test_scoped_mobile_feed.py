"""Scoped identity/clock metadata survives LAN/FN feeds without secrets."""
from copy import deepcopy
import json
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.mobile_access import readonly_key
from app.mobile_feed import build_mobile_feed, present_phone, write_mobile_feed
from app.providers.base import Parcel, SyncResult


PICKUP, RECEIVE = "assistant_pickup", "assistant_receive"
STAMP, OLD = "2026-10-23T04:05:06+00:00", "2026-02-03T04:05:06+00:00"
SECRET, NUMBER, RECIPIENT = "SYNTHETIC_PRIVATE_NEVER_EXPORT", "19000000101", "19000000201"


def snapshot():
    source = {"provider": "pdd", "source_id": PICKUP + ":SYNTHETIC", "account_id": "SYNTHETIC_ACCOUNT",
        "label": "合成查询账号", "status": "pending", "health": "ready", "pickup_code": "CODE-ONLY",
        "absent": False, "eligible": True, "seen_at": STAMP, "source_scope": PICKUP,
        "source_scope_enabled": True, "source_scope_status": "ready", "last_success": STAMP,
        "credentials": SECRET, "_scope_inventory_observation": {"pending": {"cookie": SECRET}}}
    account = {"id": "SYNTHETIC_ACCOUNT", "provider": "pdd", "status": "partial", "enabled": True,
        "has_credentials": True, "phone_full": NUMBER, "credentials_version": 2, "auth_version": 2,
        "auth_state": "authenticated", "last_attempt": STAMP, "last_success": STAMP,
        "source_scope_revision": 3, "credentials": SECRET,
        "source_scopes": [
            {"source_scope": "", "enabled": False, "status": "ready", "last_attempt": OLD, "last_success": OLD, "message": "购物停查缓存", "credentials": SECRET},
            {"source_scope": PICKUP, "enabled": True, "status": "ready", "last_attempt": STAMP, "last_success": STAMP, "message": "待取已更新", "identity_payload": SECRET},
            {"source_scope": RECEIVE, "enabled": True, "status": "partial", "last_attempt": STAMP, "last_success": STAMP,
             "message": "收件清单本轮10条（首屏，非全量）。", "_scope_inventory_observation": SECRET}]}
    row = {"id": "SYNTHETIC_PARCEL", "provider": "pdd", "source_id": source["source_id"], "account_id": account["id"],
        "source_scope": PICKUP, "status": "pending", "pickup_code": "CODE-ONLY", "phone": "190••••0101",
        "recipient_phone_ids": [], "sources": [source], "pickup_code_sources": [source], "credentials": SECRET}
    return {"accounts": [account], "phones": [{"id": "MASTER", "phone": NUMBER}, {"id": "RECIPIENT", "phone": RECIPIENT}], "parcels": [row]}


def test_fixed_account_and_source_scope_allowlists_preserve_own_clocks_and_no_markers():
    value = snapshot()
    original = deepcopy(value)
    feed = build_mobile_feed(value)
    assert value == original and SECRET not in json.dumps(feed)
    account = feed["accounts"][0]
    assert account["source_scope_revision"] == 3
    assert set(account["source_scopes"][0]) == {"source_scope", "enabled", "status", "last_attempt", "last_success", "message"}
    assert account["source_scopes"][0]["last_success"] == OLD
    assert account["source_scopes"][1]["last_success"] == STAMP
    for name in ("sources", "pickup_code_sources"):
        source = feed["parcels"][0][name][0]
        assert source["source_scope"] == PICKUP and source["source_scope_enabled"]
        assert source["source_scope_status"] == "ready" and source["last_success"] == STAMP
        assert source["absent"] is False
        assert "credentials" not in source and "_scope_inventory_observation" not in source
    row = feed["parcels"][0]
    assert row["phone_full"] == row["phone"] == "" and row["phone_display_kind"] == "unknown"


@pytest.mark.parametrize("revision", [True, False, 0, -1, "3", 9007199254740992, None])
def test_invalid_revision_cannot_smuggle_scope_account_metadata(revision):
    value = snapshot()
    value["accounts"][0]["source_scope_revision"] = revision
    account = build_mobile_feed(value)["accounts"][0]
    assert "source_scope_revision" not in account and "source_scopes" not in account


@pytest.mark.parametrize("bad", ["provider", "duplicate", "unknown_scope", "bad_enabled", "bad_status", "too_many", "not_rows"])
def test_invalid_account_scope_structure_is_not_exported_as_healthy_metadata(bad):
    value = snapshot()
    account = value["accounts"][0]
    if bad == "provider":
        account["provider"] = "jd"
    elif bad == "duplicate":
        account["source_scopes"][1]["source_scope"] = ""
    elif bad == "unknown_scope":
        account["source_scopes"][1]["source_scope"] = SECRET
    elif bad == "bad_enabled":
        account["source_scopes"][1]["enabled"] = "true"
    elif bad == "bad_status":
        account["source_scopes"][1]["status"] = SECRET
    elif bad == "too_many":
        account["source_scopes"].append(deepcopy(account["source_scopes"][0]))
    else:
        account["source_scopes"] = {"credentials": SECRET}
    exported = build_mobile_feed(value)["accounts"][0]
    assert "source_scope_revision" not in exported and "source_scopes" not in exported
    assert SECRET not in json.dumps(exported)


@pytest.mark.parametrize("bad", ["unknown_scope", "bad_enabled", "bad_status", "other_provider"])
def test_invalid_source_scope_metadata_is_omitted_not_inherited_from_parent(bad):
    value = snapshot()
    source = value["parcels"][0]["sources"][0]
    if bad == "unknown_scope":
        source["source_scope"] = SECRET
    elif bad == "bad_enabled":
        source["source_scope_enabled"] = "1"
    elif bad == "bad_status":
        source["source_scope_status"] = SECRET
    else:
        source["provider"] = "fengchao"
    source = build_mobile_feed(value)["parcels"][0]["sources"][0]
    assert "source_scope" not in source and "last_success" not in source
    assert SECRET not in json.dumps(source)


def test_invalid_scope_clock_never_exports_arbitrary_secret_or_parent_success():
    value = snapshot()
    value["parcels"][0]["sources"][0]["last_success"] = SECRET
    value["accounts"][0]["source_scopes"][0]["last_attempt"] = {"token": SECRET}
    feed = build_mobile_feed(value)
    assert feed["parcels"][0]["sources"][0]["last_success"] == ""
    assert feed["accounts"][0]["source_scopes"][0]["last_attempt"] == ""
    assert SECRET not in json.dumps(feed)


def test_paused_shopping_source_keeps_absence_and_its_old_success_clock():
    value = snapshot()
    source = value["parcels"][0]["sources"][0]
    source.update(source_scope="", source_scope_enabled=False, source_scope_status="paused", last_success=OLD, absent=True)
    output = build_mobile_feed(value)["parcels"][0]["sources"][0]
    assert output["source_scope"] == "" and not output["source_scope_enabled"]
    assert output["source_scope_status"] == "paused" and output["last_success"] == OLD
    assert output["absent"] is True


@pytest.mark.parametrize("location", ["top_scope", "top_source_id", "source_scope", "source_prefix", "code_source", "chosen_code"])
def test_any_assistant_provenance_blocks_query_principal_phone_fallback(location):
    row = {"provider": "fengchao", "account_id": "SYNTHETIC_ACCOUNT", "phone_origin": "account",
        "phone": "190••••0101", "recipient_phone_ids": []}
    source = {"provider": "pdd", "source_scope": PICKUP, "source_id": PICKUP + ":SYNTHETIC"}
    if location == "top_scope":
        row.update(provider="pdd", source_scope=PICKUP)
    elif location == "top_source_id":
        row.update(provider="pdd", source_id=PICKUP + ":SYNTHETIC")
    elif location == "source_scope":
        row["sources"] = [{"provider": "pdd", "source_scope": RECEIVE}]
    elif location == "source_prefix":
        row["sources"] = [{"provider": "pdd", "source_id": RECEIVE + ":SYNTHETIC"}]
    elif location == "code_source":
        row["pickup_code_sources"] = [source]
    else:
        row["pickup_code_source"] = source
    result = present_phone(row, [{"id": "MASTER", "phone": NUMBER}], {"SYNTHETIC_ACCOUNT": NUMBER})
    assert result["phone_full"] == result["phone"] == "" and result["phone_display_kind"] == "unknown"


def test_actual_recipient_ids_still_win_for_merged_assistant_record():
    row = snapshot()["parcels"][0]
    row["owner"] = "已确认收件人"
    row["recipient_phone_ids"] = ["RECIPIENT"]
    result = present_phone(row, snapshot()["phones"], {"SYNTHETIC_ACCOUNT": NUMBER})
    assert result["phone_full"] == RECIPIENT and result["phone_display_kind"] == "recipient"
    assert result["owner"] == "已确认收件人"
    row["recipient_phone_ids"] = ["MISSING"]
    result = present_phone(row, snapshot()["phones"], {"SYNTHETIC_ACCOUNT": NUMBER})
    assert result["phone_full"] == result["phone"] == "" and result["phone_display_kind"] == "unknown"
    row["recipient_phone_ids"] = ["MASTER", "RECIPIENT"]
    row["phone_origin"] = "account"
    result = present_phone(row, snapshot()["phones"], {"SYNTHETIC_ACCOUNT": NUMBER})
    assert result["phone_full"] == result["phone"] == "" and result["phone_display_kind"] == "ambiguous"


def test_explicit_platform_recipient_mask_is_retained_without_guessing_full_number():
    row = snapshot()["parcels"][0]
    row.update(phone_origin="recipient", phone="190••••0201")
    result = present_phone(row, [], {"SYNTHETIC_ACCOUNT": NUMBER})
    assert result["phone"] == "190••••0201" and result["phone_full"] == ""


def test_legacy_unconfigured_pdd_retains_existing_account_display_contract():
    row = {"provider": "pdd", "account_id": "SYNTHETIC_ACCOUNT", "phone": "190••••0101",
        "sources": None, "pickup_code_sources": None, "owner": "我"}
    result = present_phone(row, [], {"SYNTHETIC_ACCOUNT": NUMBER})
    assert result["phone_full"] == NUMBER and result["phone_display_kind"] == "account"
    assert result["owner"] == "我"
    value = snapshot()
    value["accounts"][0].pop("source_scope_revision")
    assert "source_scopes" not in build_mobile_feed(value)["accounts"][0]


def test_lan_and_fn_readonly_feed_share_scope_metadata_and_unknown_recipient(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN", "HUB_TRUSTED_LAN_CIDRS", "HUB_TRUSTED_LAN_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    app = create_app(tmp_path / "synthetic-scope-feed", {}, scheduler=False)
    store = app.state.store
    try:
        aid = store.add_account("pdd", "合成查询账号", owner="我", phone=NUMBER)["id"]
        store.save_credentials(aid, {"synthetic": SECRET}, confirmed=True)
        version = store.account(aid)["credentials_version"]
        revision = store.configure_source_scopes(aid, [PICKUP], expected_version=version)["revision"]
        row = Parcel(PICKUP + ":SYNTHETIC", tracking_number="SYNTHETIC_PHYSICAL_WAYBILL", carrier="中通",
            status="pending", pickup_code="CODE-ONLY", status_raw="合成：在柜待取")
        assert store.success(aid, SyncResult([row], source_scope=PICKUP, current_inventory_source_ids=(row.source_id,)),
            expected_version=version, expected_scope_revision=revision)
        # A mixed old shopping source carries the same misleading query owner.
        # Both sources remain encrypted and keep their original account labels.
        other = store.add_account("pdd", "合成旧购物来源", owner="我", phone=NUMBER)["id"]
        store.save_credentials(other, {"synthetic": SECRET}, confirmed=True)
        assert store.success(other, SyncResult([Parcel("SYNTHETIC_OLD_SHOPPING", tracking_number=row.tracking_number,
            carrier="中通", status="pending", pickup_code=row.pickup_code)]))
        source_before = store.query("SELECT account_id,source_id,payload FROM source_parcels ORDER BY account_id,source_id")
        assert store.parcels()[0]["owner"] == "我"
        lan = TestClient(app)
        assert lan.post("/api/session", json={"code": store.access_code}).status_code == 200
        dashboard = lan.get("/api/dashboard").json()
        assert dashboard["parcels"][0]["phone_full"] == dashboard["parcels"][0]["phone"] == ""
        assert dashboard["parcels"][0]["owner"] == ""
        assert {s["label"] for s in dashboard["parcels"][0]["sources"]} == {"合成查询账号", "合成旧购物来源"}
        mobile = lan.get("/api/mobile-feed").json()
        key = readonly_key(store.root, create=True)
        outside = TestClient(app, base_url="https://synthetic-fn.example")
        response = outside.get("/api/mobile-feed", headers={"Authorization": "Bearer " + key})
        assert response.status_code == 200
        remote = response.json()
        for feed in (mobile, remote):
            assert feed["accounts"][0]["source_scope_revision"] == revision
            assert feed["accounts"][0]["source_scopes"] == mobile["accounts"][0]["source_scopes"]
            assert feed["parcels"][0]["phone_display_kind"] == "unknown"
            assert feed["parcels"][0]["phone_full"] == feed["parcels"][0]["phone"] == ""
            assert feed["parcels"][0]["owner"] == ""
            assert {s["label"] for s in feed["parcels"][0]["sources"]} == {"合成查询账号", "合成旧购物来源"}
            assert feed["parcels"][0]["pickup_code_sources"][0]["source_scope"] == PICKUP
            assert SECRET not in json.dumps(feed) and key not in json.dumps(feed)
            assert "_scope_inventory_observation" not in json.dumps(feed)
        proof = write_mobile_feed(tmp_path / "synthetic-fn-export", dashboard)
        saved = json.loads((tmp_path / "synthetic-fn-export/latest.json").read_text("utf-8"))
        assert proof["parcel_count"] == 1
        assert saved["accounts"][0]["source_scopes"] == mobile["accounts"][0]["source_scopes"]
        assert saved["parcels"][0]["phone_full"] == ""
        assert saved["parcels"][0]["owner"] == ""
        assert store.query("SELECT account_id,source_id,payload FROM source_parcels ORDER BY account_id,source_id") == source_before
        assert outside.post("/api/phones", json={"phone": RECIPIENT}, headers={"Authorization": "Bearer " + key}).status_code == 401
    finally:
        store.db.close()
