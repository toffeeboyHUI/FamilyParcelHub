"""Synthetic on-demand traces; preserve list freshness, authorization and history."""
import pytest
import json
from fastapi.testclient import TestClient
from app import main
from app.providers.base import Parcel, SyncResult, ProviderError


@pytest.fixture
def case(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN",
                "HUB_TRUSTED_LAN_CIDRS", "HUB_TRUSTED_LAN_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    class Provider:
        calls = 0
        result = {"events": [{"time": "2026-10-20 09:00:00", "text": "SYNTHETIC_TRANSPORT"}],
                  "complete": True, "credentials": {"cookies": {"token": "SYNTHETIC_UPDATED_SECRET"}}, "warnings": []}
        def query_trace(self, credentials, tracking):
            self.calls += 1
            if isinstance(self.result, Exception):
                raise self.result
            if callable(self.result):
                return self.result()
            return self.result
    provider = Provider()
    app = main.create_app(tmp_path / "synthetic-data", {"cainiao": provider}, scheduler=False)
    store = app.state.store
    account = store.add_account("cainiao", "SYNTHETIC_ACCOUNT")["id"]
    store.save_credentials(account, {"cookies": {"token": "SYNTHETIC_ORIGINAL_SECRET"}})
    initial = Parcel("SYNTHETIC_SOURCE", "SYNTHETIC_WAYBILL", "中通", "pending",
                     events=[{"time": "2026-10-21 10:00:00", "text": "SYNTHETIC_LOCKER"}])
    store.success(account, SyncResult([initial]))
    client = TestClient(app)
    client.post("/api/session", json={"code": store.access_code})
    parcel_id = store.parcels()[0]["id"]
    yield client, app, store, provider, account, initial, parcel_id
    store.db.close()


def test_full_trace_is_encrypted_cached_and_survives_next_list_sync(case):
    client, app, store, provider, account, initial, parcel_id = case
    freshness = store.account(account)["last_success"]
    response = client.post(f"/api/parcels/{parcel_id}/trace", json={})
    assert response.status_code == 200 and response.json()["cached"] is False
    assert "SYNTHETIC_UPDATED_SECRET" not in response.text
    parcel = response.json()["parcel"]
    assert len(parcel["events"]) == 2 and parcel["status"] == "pending"
    assert store.account(account)["last_success"] == freshness
    assert "SYNTHETIC_TRANSPORT" not in store.query("SELECT payload FROM source_traces")[0]["payload"]
    assert store.account(account, secret=True)["credentials"]["cookies"]["token"] == "SYNTHETIC_UPDATED_SECRET"
    store.success(account, SyncResult([initial]))
    assert len(store.parcels()[0]["events"]) == 2
    again = client.post(f"/api/parcels/{parcel_id}/trace", json={})
    assert again.json()["cached"] is True and provider.calls == 1


@pytest.mark.parametrize("result", [
    {"events": [], "complete": False, "warnings": ["SYNTHETIC_NO_FULL_TRACE"]},
    ProviderError("network_error", "SYNTHETIC_NETWORK_FAILURE"),
])
def test_empty_or_failed_detail_never_clears_existing_events(case, result):
    client, app, store, provider, account, initial, parcel_id = case
    provider.result = result
    response = client.post(f"/api/parcels/{parcel_id}/trace", json={})
    assert response.status_code in (200, 400)
    assert store.trace_cache(account, initial.source_id) is None
    assert len(store.parcels()[0]["events"]) == 1


def test_reauthorization_during_trace_rejects_old_generation(case):
    client, app, store, provider, account, initial, parcel_id = case
    def racing_result():
        store.save_credentials(account, {"cookies": {"token": "SYNTHETIC_NEW_LOGIN"}})
        return {"events": [{"time": "2026-10-20", "text": "SYNTHETIC_OLD_TRACE"}], "complete": True,
                "credentials": {"cookies": {"token": "SYNTHETIC_OLD_RENEWAL"}}}
    provider.result = racing_result
    assert client.post(f"/api/parcels/{parcel_id}/trace", json={}).status_code == 409
    assert store.trace_cache(account, initial.source_id) is None
    assert store.account(account, secret=True)["credentials"]["cookies"]["token"] == "SYNTHETIC_NEW_LOGIN"


def test_external_unauthenticated_client_cannot_trigger_upstream_trace(case):
    client, app, store, provider, account, initial, parcel_id = case
    guest = TestClient(app, base_url="https://external.example")
    assert guest.post(f"/api/parcels/{parcel_id}/trace", json={}).status_code == 401
    assert provider.calls == 0


def test_authentication_failure_stops_repeated_detail_requests(case):
    client, app, store, provider, account, initial, parcel_id = case
    provider.result = ProviderError("verification_required", "SYNTHETIC_VERIFY_OFFICIALLY")
    assert client.post(f"/api/parcels/{parcel_id}/trace", json={}).status_code == 400
    assert client.post(f"/api/parcels/{parcel_id}/trace", json={}).status_code == 409
    assert provider.calls == 1


def locker_parcel(store, *, tracking="SYNTHETIC_LOCKER_WAYBILL", carrier="极兔", **kwargs):
    """A known household parcel, absent from every Cainiao package list."""
    anchor = store.add_account("fengchao", "SYNTHETIC_LOCKER_ACCOUNT")["id"]
    store.save_credentials(anchor, {"token": "SYNTHETIC_LOCKER_AUTH"})
    parcel = Parcel("SYNTHETIC_LOCKER_SOURCE", tracking, carrier, "pending",
                    pickup_code="SYNTHETIC_CODE", location="SYNTHETIC_LOCKER",
                    updated_at="2026-10-21 10:00:00", status_raw="滞留中",
                    events=[{"time": "2026-10-21 10:00:00", "text": "SYNTHETIC_LOCKER_ARRIVAL"}],
                    **kwargs)
    store.success(anchor, SyncResult([parcel]))
    projected = next(p for p in store.parcels() if p["account_id"] == anchor)
    return anchor, parcel, projected


def test_known_locker_only_parcel_gets_real_cainiao_supplement_without_fake_coverage(case):
    client, app, store, provider, query_account, initial, _ = case
    anchor, source, before = locker_parcel(store)
    before_accounts = store.accounts()
    dashboard = client.get("/api/dashboard").json()
    assert next(p for p in dashboard["parcels"] if p["id"] == before["id"])["trace_available"] is True
    response = client.post(f"/api/parcels/{before['id']}/trace", json={})
    assert response.status_code == 200 and response.json()["cached"] is False
    assert "SYNTHETIC_UPDATED_SECRET" not in response.text
    after = response.json()["parcel"]
    for key in ("id", "status", "pickup_code", "location", "updated_at", "seen_at", "recipient_phone_ids"):
        assert after.get(key) == before.get(key), key
    assert after["sources"] == before["sources"]
    assert [s["provider"] for s in after["sources"]] == ["fengchao"]
    assert after["trace_sources"][0]["provider"] == "cainiao"
    assert after["trace_sources"][0]["account_id"] == query_account
    assert len(after["events"]) == 2
    supplement = next(e for e in after["events"] if e["text"] == "SYNTHETIC_TRANSPORT")
    assert supplement["sources"] == [{"provider": "cainiao", "label": "SYNTHETIC_ACCOUNT"}]
    assert "SYNTHETIC_TRANSPORT" not in store.query("SELECT payload FROM parcel_trace_supplements")[0]["payload"]
    assert len(store.query("SELECT * FROM source_parcels WHERE account_id=?", (query_account,))) == 1
    assert store.account(query_account)["parcel_count"] == next(a for a in before_accounts if a["id"] == query_account)["parcel_count"]
    assert store.account(anchor, secret=True)["credentials"] == {"token": "SYNTHETIC_LOCKER_AUTH"}
    store.success(anchor, SyncResult([source]))
    repeated = client.post(f"/api/parcels/{before['id']}/trace", json={})
    assert repeated.json()["cached"] is True and provider.calls == 1
    assert len(repeated.json()["parcel"]["events"]) == 2


@pytest.mark.parametrize("tracking,carrier", [
    ("12***456", "极兔"), ("SYNTHETIC_NO_CARRIER", ""), ("UNKNOWN", "中通"),
])
def test_locker_supplement_requires_complete_unambiguous_identity(case, tracking, carrier):
    client, app, store, provider, account, initial, _ = case
    _, _, parcel = locker_parcel(store, tracking=tracking, carrier=carrier)
    dashboard = client.get("/api/dashboard").json()
    assert next(p for p in dashboard["parcels"] if p["id"] == parcel["id"])["trace_available"] is False
    response = client.post(f"/api/parcels/{parcel['id']}/trace", json={})
    assert response.status_code == 200 and response.json()["cached"] is True
    assert provider.calls == 0


def test_locker_supplement_reauthorization_race_keeps_original_evidence(case):
    client, app, store, provider, account, initial, _ = case
    _, _, before = locker_parcel(store)
    def racing_result():
        store.save_credentials(account, {"cookies": {"token": "SYNTHETIC_NEW_LOGIN"}})
        return {"events": [{"time": "2026-10-20 09:00:00", "text": "SYNTHETIC_OLD_TRACE"}],
                "complete": True, "credentials": {"cookies": {"token": "SYNTHETIC_OLD_RENEWAL"}}}
    provider.result = racing_result
    response = client.post(f"/api/parcels/{before['id']}/trace", json={})
    assert response.status_code == 409
    assert store.supplemental_trace_cache(before["id"]) is None
    after = next(p for p in store.parcels() if p["id"] == before["id"])
    assert after["events"] == before["events"] and after["pickup_code"] == before["pickup_code"]
    assert store.account(account, secret=True)["credentials"] == {"cookies": {"token": "SYNTHETIC_NEW_LOGIN"}}


def test_locker_supplement_verification_never_tries_other_accounts(case):
    client, app, store, provider, account, initial, _ = case
    _, _, parcel = locker_parcel(store)
    other = store.add_account("cainiao", "SYNTHETIC_SECOND_ACCOUNT")["id"]
    store.save_credentials(other, {"cookies": {"token": "SYNTHETIC_SECOND_AUTH"}})
    provider.result = ProviderError("verification_required", "SYNTHETIC_OFFICIAL_VERIFICATION")
    response = client.post(f"/api/parcels/{parcel['id']}/trace", json={})
    assert response.status_code == 400 and provider.calls == 1
    assert store.account(account)["status"] == "verification_required"
    assert store.account(other)["status"] == "connected"
    assert store.supplemental_trace_cache(parcel["id"]) is None
    # Reopening the same detail must not cycle to another household session.
    repeated = client.post(f"/api/parcels/{parcel['id']}/trace", json={})
    assert repeated.status_code == 200 and repeated.json()["cached"] is True
    assert repeated.json()["parcel"]["trace_available"] is False and provider.calls == 1


def test_locker_supplement_empty_or_anchor_change_does_not_persist(case):
    client, app, store, provider, account, initial, _ = case
    anchor, _, parcel = locker_parcel(store)
    def anchor_changed():
        store.write("UPDATE source_parcels SET superseded=1 WHERE account_id=?", (anchor,))
        return {"events": [{"time": "2026-10-20 09:00:00", "text": "SYNTHETIC_OLD_ANCHOR"}], "complete": True}
    provider.result = anchor_changed
    assert client.post(f"/api/parcels/{parcel['id']}/trace", json={}).status_code == 409
    assert not store.query("SELECT * FROM parcel_trace_supplements")


def test_locker_supplement_uses_account_wide_trace_cooldown(case):
    client, app, store, provider, account, initial, _ = case
    _, _, first = locker_parcel(store)
    _, _, second = locker_parcel(store, tracking="SYNTHETIC_OTHER_LOCKER_WAYBILL")
    assert client.post(f"/api/parcels/{first['id']}/trace", json={}).status_code == 200
    assert client.post(f"/api/parcels/{second['id']}/trace", json={}).status_code == 429
    assert provider.calls == 1


def test_locker_supplement_rejects_same_waybill_incompatible_known_carriers(case):
    client, app, store, provider, account, initial, _ = case
    _, _, first = locker_parcel(store, tracking="SYNTHETIC_CARRIER_COLLISION", carrier="极兔")
    _, _, second = locker_parcel(store, tracking="SYNTHETIC_CARRIER_COLLISION", carrier="申通")
    dashboard = client.get("/api/dashboard").json()
    for target in (first, second):
        assert next(p for p in dashboard["parcels"] if p["id"] == target["id"])["trace_available"] is False
        assert client.post(f"/api/parcels/{target['id']}/trace", json={}).json()["cached"] is True
    assert provider.calls == 0


def retired_code_with_live_household_anchor(store, *, dated=False):
    old = store.add_account("pdd", "SYNTHETIC_RETIRED_BUYER")["id"]
    active = store.add_account("pdd", "SYNTHETIC_ACTIVE_HOUSEHOLD")["id"]
    for aid in (old, active):
        store.save_credentials(aid, {"synthetic": "SYNTHETIC_AUTH"})
    old_row = Parcel("SYNTHETIC_OLD_CODE", "SYNTHETIC_SHARED_TRACE_TRACK", "中通", "pending",
                     pickup_code="01-02-0034", updated_at="2026-10-20 10:00:00",
                     status_raw="包裹已暂存至合成驿站，凭码领取")
    live_row = Parcel("SYNTHETIC_LIVE_REFERENCE", old_row.tracking_number, "中通", "pending",
                      status_raw="包裹已暂存至合成驿站，凭码领取")
    if dated:
        live_row.updated_at = old_row.updated_at
        live_row.events = [{"time": old_row.updated_at, "text": live_row.status_raw}]
    store.success(old, SyncResult([old_row]))
    store.success(active, SyncResult([live_row]))
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (old,))
    (store.root / "query-source-plan.json").write_text(json.dumps({
        "schema_version": 1, "retired_account_ids": [old], "primary_account_ids": [active]}), "utf8")
    parcel = next(p for p in store.parcels() if p["tracking_number"] == old_row.tracking_number)
    assert parcel["query_suspended"] and parcel["pickup_code"] == old_row.pickup_code
    return active, old, parcel


@pytest.mark.parametrize('dated', [False, True])
def test_retained_old_code_can_get_on_demand_trace_through_live_authenticated_anchor(case, dated):
    client, app, store, provider, query_account, initial, _ = case
    active, old, parcel = retired_code_with_live_household_anchor(store, dated=dated)
    encrypted_before = store.query("SELECT payload FROM source_parcels WHERE account_id=?", (old,))
    assert next(p for p in client.get('/api/dashboard').json()['parcels'] if p['id'] == parcel['id'])['trace_available']
    provider.result = {"events": [{"time": "2026-10-22 11:00:00", "text": "收件人已从合成驿站取走快递"}], "complete": True}
    response = client.post(f"/api/parcels/{parcel['id']}/trace", json={})
    assert response.status_code == 200 and response.json()["cached"] is False
    result = response.json()['parcel']
    assert provider.calls == 1 and not result['manual_collected']
    assert any(e['time'] == '2026-10-22 11:00:00' and '取走' in e['text'] for e in result['events'])
    assert result['status'] == ('collected' if dated else 'pending')
    assert result['collected_at'] == ('2026-10-22 11:00:00' if dated else '')
    assert store.query("SELECT payload FROM source_parcels WHERE account_id=?", (old,)) == encrypted_before


@pytest.mark.parametrize('mode', ['paused', 'expired', 'stale_auth'])
def test_retained_code_without_valid_live_anchor_cannot_trigger_other_account_queries(case, mode):
    client, app, store, provider, query_account, initial, _ = case
    active, old, parcel = retired_code_with_live_household_anchor(store)
    if mode == 'paused':
        store.write('UPDATE accounts SET enabled=0 WHERE id=?', (active,))
    elif mode == 'expired':
        store.failure(active, 'auth_expired', 'SYNTHETIC_EXPIRED')
    else:
        store.write('UPDATE accounts SET auth_version=-1 WHERE id=?', (active,))
    response = client.post(f"/api/parcels/{parcel['id']}/trace", json={})
    assert response.status_code == 200 and response.json()['cached'] is True
    assert provider.calls == 0 and not store.query('SELECT * FROM parcel_trace_supplements')
