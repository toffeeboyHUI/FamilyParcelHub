"""Local ASGI/SQLite integration of synthetic display preferences only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import threading

from fastapi.testclient import TestClient

from app.main import create_app
from app.mobile_feed import build_mobile_feed
from app.place_aliases import PlaceAliasError
from app.providers.base import Parcel, SyncResult
from app.storage import Store


def test_current_place_preferences_do_not_rewrite_history_credentials_sources_or_manual_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_PUBLIC_ORIGIN", "HUB_MOBILE_VIEW_URL"):
        monkeypatch.delenv(key, raising=False)

    class NeverQuery:
        sync_calls = 0

        def sync(self, _):
            self.sync_calls += 1
            raise AssertionError("Place preference must not query a platform")

    provider = NeverQuery()
    app = create_app(tmp_path / "synthetic-hub", {"fengchao": provider}, scheduler=False)
    store = app.state.store
    try:
        account = store.add_account("fengchao", "合成授权账号")
        store.save_credentials(account["id"], {"authorization": "SYNTHETIC-PRIVATE-ONLY"})
        current = datetime.now(timezone.utc)
        old = (current - timedelta(days=45)).isoformat()
        raw_a, raw_b = "合成门口驿站", "合成菜鸟驿站"
        rows = []
        for identity, location, status, when in [
            ("CURRENT_A", raw_a, "pending", current.isoformat()),
            ("CURRENT_B", raw_b, "pending", current.isoformat()),
            ("HISTORY", raw_b, "pending", old),
            ("COLLECTED", raw_a, "collected", current.isoformat()),
            ("MANUAL", raw_b, "pending", current.isoformat()),
        ]:
            rows.append(Parcel(identity, tracking_number="SYNTHETIC_WAYBILL_" + identity,
                               carrier="合成承运商", status=status, location=location,
                               pickup_code="SYNTHETIC-SAME-CODE" if status == "pending" else "",
                               events=[{"time": when, "text": "合成平台记录"}]))
        store.success(account["id"], SyncResult(rows))
        manual = next(parcel for parcel in store.parcels() if parcel["tracking_number"].endswith("_MANUAL"))
        assert store.set_collected(manual["id"], True)
        original = {parcel["tracking_number"]: parcel for parcel in store.parcels()}
        sources_before = store.query("SELECT * FROM source_parcels ORDER BY source_id")
        credentials_before = store.query("SELECT credentials,credentials_version FROM accounts")
        ledger_before = store.query("SELECT * FROM overrides ORDER BY parcel_id")
        client = TestClient(app, base_url="http://192.168.88.74:18766", client=("192.168.88.20", 40000))
        body = {"display_name": "合成统一取件站", "aliases": [raw_a, raw_b]}
        created = client.post("/api/place-aliases", json=body)
        assert created.status_code == 200
        group_id = created.json()["group"]["id"]
        for endpoint in ("/api/dashboard", "/api/mobile-feed"):
            response = client.get(endpoint)
            assert response.status_code == 200
            projected = {parcel["tracking_number"]: parcel for parcel in response.json()["parcels"]}
            assert set(projected) == set(original)
            for tracking, parcel in projected.items():
                before = original[tracking]
                for key in ("id", "status", "location", "pickup_code", "manual_collected"):
                    assert parcel[key] == before[key]
                assert [{key: event.get(key) for key in ("time", "text", "sources")}
                        for event in parcel["events"]] == [
                            {key: event.get(key) for key in ("time", "text", "sources")}
                            for event in before["events"]]
                if tracking.endswith(("_CURRENT_A", "_CURRENT_B")):
                    assert parcel["location_display"] == body["display_name"]
                    assert parcel["location_manual_group_id"] == group_id
                    assert parcel["location_original_names"] == [before["location"]]
                    assert {source["name"] for source in parcel["location_alias_sources"]} >= set(body["aliases"])
                    assert all(source["kind"] == "manual" for source in parcel["location_alias_sources"])
                else:
                    assert parcel["location_display"] == before["location"]
                    assert not parcel.get("location_manual_group_id")
                    assert parcel["location_alias_sources"] == [{"name": before["location"],
                                                                   "kind": "original", "group_id": parcel["location_group_id"]}]
        assert provider.sync_calls == 0
        assert client.delete("/api/place-aliases/" + group_id).status_code == 200
        restored = client.get("/api/dashboard").json()["parcels"]
        assert all(parcel["location_display"] == parcel["location"] for parcel in restored)
        assert store.query("SELECT * FROM source_parcels ORDER BY source_id") == sources_before
        assert store.query("SELECT credentials,credentials_version FROM accounts") == credentials_before
        assert store.query("SELECT * FROM overrides ORDER BY parcel_id") == ledger_before
        assert provider.sync_calls == 0
    finally:
        store.db.close()


def test_mobile_alias_provenance_has_a_deep_bounded_allowlist(monkeypatch):
    secret = "SYNTHETIC_PRIVATE_FIELD_NOT_EXPORTED"
    sources = [
        {"name": "合成手工原名", "kind": "manual", "group_id": "a" * 32, "cookie": secret,
         "credentials": {"authorization": secret}},
        {"name": "合成自动别名", "kind": "same_parcel_same_code", "group_id": "b" * 100, "raw": secret},
        {"name": "原" * 600, "kind": "original", "group_id": {"token": secret}},
        {"name": "合成同名", "kind": "same_name", "group_id": "c" * 20},
        {"name": "合成未知来源", "kind": "SYNTHETIC-UNRECOGNIZED", "raw": secret},
        {"name": {"token": secret}, "kind": "manual"},
    ]
    monkeypatch.setattr("app.mobile_feed.location_groups", lambda rows, **_: [
        {**rows[0], "location_alias_sources": sources}])
    result = build_mobile_feed({"phones": [], "accounts": [],
                               "parcels": [{"id": "SYNTHETIC", "status": "pending", "location": "合成地点"}]})
    entries = result["parcels"][0]["location_alias_sources"]
    assert len(entries) == 4
    assert all(set(entry) == {"name", "kind", "group_id"} for entry in entries)
    assert entries[0] == {"name": "合成手工原名", "kind": "manual", "group_id": "a" * 32}
    assert len(entries[1]["group_id"]) == 40
    assert len(entries[2]["name"]) == 512 and entries[2]["group_id"] == ""
    assert secret not in json.dumps(result, ensure_ascii=False)


def test_concurrent_explicit_groups_cannot_claim_the_same_alias(tmp_path):
    store = Store(tmp_path / "synthetic-preferences")
    barrier = threading.Barrier(2)

    def save(label):
        barrier.wait()
        try:
            return store.save_place_alias({"display_name": label, "aliases": ["合成同一原名"]})
        except PlaceAliasError as error:
            return error.kind

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, ["合成地点甲", "合成地点乙"]))
        assert sum(isinstance(result, dict) for result in results) == 1
        assert results.count("conflict") == 1
        assert len(store.place_aliases()) == 1
    finally:
        store.db.close()
