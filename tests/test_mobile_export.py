"""Opt-in export integration with isolated synthetic databases and no network."""

import copy
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.mobile_report import MobileReportError
from app.providers.base import Parcel, ProviderError, SyncResult


VIEW_URL = "https://share.fnnas.net/s/SYNTHETIC_SHARE_ID"


@pytest.fixture(autouse=True)
def clean_deployment_env(monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN"):
        monkeypatch.delenv(key, raising=False)


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Synthetic export did not reach its expected state")


class Writer:
    def __init__(self):
        self.calls = []
        self.guard = threading.Lock()
        self.failure = None

    def __call__(self, target, *, dashboard, now):
        with self.guard:
            self.calls.append((threading.get_ident(), copy.deepcopy(dashboard)))
            failure = self.failure
        if failure:
            raise failure
        counts = {status: sum(p["status"] == status for p in dashboard["parcels"])
                  for status in ("pending", "in_transit", "exception", "unknown", "collected")}
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(b"SYNTHETIC_SUCCESSFUL_IMAGE")
        return {"schema_version": 1, "generated_at": now, "width": 1080, "height": 1200,
                "counts": counts, "shown": counts, "omitted": {key: 0 for key in counts},
                "account_count": len(dashboard["accounts"]), "account_error_count": 0, "bytes": 26}

    def snapshots(self):
        with self.guard:
            return [snapshot for _, snapshot in self.calls]


class Provider:
    def __init__(self):
        self.error = False

    def sync(self, credentials):
        if self.error:
            raise ProviderError("auth_expired", "合成授权失效")
        return SyncResult([Parcel("SYNTHETIC_SOURCE", tracking_number="SYNTHETIC_WAYBILL", carrier="合成快递",
                                  status="pending", owner="合成原始归属", phone="19900000000", pickup_code="TEST-CODE")])


def login(client, app):
    assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200


def enabled_app(tmp_path, monkeypatch, writer, providers=None):
    monkeypatch.setenv("HUB_MOBILE_REPORT_DIR", str(tmp_path / "private-report"))
    monkeypatch.setenv("HUB_MOBILE_VIEW_URL", VIEW_URL)
    monkeypatch.setattr(main, "write_mobile_report", writer)
    return main.create_app(tmp_path / "synthetic-db", providers or {}, scheduler=False)


def test_disabled_by_default_creates_no_worker_output_or_snapshot(tmp_path, monkeypatch):
    writer = Writer(); monkeypatch.setattr(main, "write_mobile_report", writer)
    app = main.create_app(tmp_path / "synthetic-db", {}, scheduler=False)
    with TestClient(app) as client:
        login(client, app)
        settings = client.get("/api/settings").json()
        assert settings["mobile_view_url"] == ""
        assert settings["mobile_report_enabled"] is False
        assert settings["mobile_report"] is None and settings["mobile_report_error"] == ""
        app.state.refresh_mobile_report()
        assert writer.snapshots() == []
    app.state.store.db.close()


def test_startup_exports_sanitized_store_snapshot_and_protects_settings(tmp_path, monkeypatch):
    writer = Writer(); app = enabled_app(tmp_path, monkeypatch, writer)
    store = app.state.store
    account_id = store.add_account("cainiao", "合成账号")["id"]
    secret = "SYNTHETIC_CREDENTIAL_NEVER_EXPORTED"
    store.save_credentials(account_id, {"cookie": secret})
    store.success(account_id, SyncResult([Parcel("SYNTHETIC_SOURCE", status="unknown", owner="合成归属")]))
    with TestClient(app) as client:
        assert client.get("/api/settings").status_code == 401
        login(client, app)
        wait_until(lambda: app.state.mobile_report_status()["last_generated"] is not None)
        settings = client.get("/api/settings").json()
        assert settings["mobile_view_url"] == VIEW_URL
        assert settings["mobile_report_enabled"] is True and settings["mobile_report_error"] == ""
        assert settings["mobile_report"]["counts"]["unknown"] == 1
        assert secret not in json.dumps(settings)
        snapshot = writer.snapshots()[-1]
        assert "credentials" not in snapshot["accounts"][0]
        assert secret not in json.dumps(snapshot)
        assert (tmp_path / "private-report/latest.png").read_bytes() == b"SYNTHETIC_SUCCESSFUL_IMAGE"
    store.db.close()


def test_success_and_failure_refresh_health_without_losing_previous_parcels(tmp_path, monkeypatch):
    writer = Writer(); provider = Provider(); app = enabled_app(tmp_path, monkeypatch, writer, {"cainiao": provider})
    store = app.state.store; account_id = store.add_account("cainiao", "合成账号")["id"]
    store.save_credentials(account_id, {"synthetic": "SECRET"})
    with TestClient(app):
        wait_until(lambda: app.state.mobile_report_status()["last_generated"] is not None)
        app.state.sync_one(account_id)
        wait_until(lambda: any(s["accounts"][0]["status"] == "ready" and len(s["parcels"]) == 1 for s in writer.snapshots()))
        provider.error = True
        app.state.sync_one(account_id)
        wait_until(lambda: writer.snapshots()[-1]["accounts"][0]["status"] == "auth_expired")
        assert writer.snapshots()[-1]["parcels"][0]["status"] == "pending"
        assert store.account(account_id)["status"] == "auth_expired"
    store.db.close()


def test_manual_collection_phonebook_and_enabled_changes_regenerate_merged_snapshot(tmp_path, monkeypatch):
    writer = Writer(); provider = Provider(); app = enabled_app(tmp_path, monkeypatch, writer, {"cainiao": provider})
    store = app.state.store; account_id = store.add_account("cainiao", "合成账号")["id"]
    store.save_credentials(account_id, {"synthetic": "SECRET"}); app.state.sync_one(account_id)
    with TestClient(app) as client:
        login(client, app)
        wait_until(lambda: app.state.mobile_report_status()["last_generated"] is not None)
        assert client.post("/api/phones", json={"owner": "合成号码簿归属", "phone": "19900000000"}).status_code == 200
        wait_until(lambda: writer.snapshots()[-1]["parcels"][0]["owner"] == "合成号码簿归属")
        parcel_id = store.parcels()[0]["id"]
        assert client.patch("/api/parcels/" + parcel_id, json={"collected": True}).status_code == 200
        wait_until(lambda: writer.snapshots()[-1]["parcels"][0]["status"] == "collected")
        assert client.patch("/api/accounts/" + account_id, json={"enabled": False}).status_code == 200
        wait_until(lambda: writer.snapshots()[-1]["parcels"] == [] and not writer.snapshots()[-1]["accounts"][0]["enabled"])
    store.db.close()


def test_render_failure_preserves_previous_metadata_and_never_breaks_sync(tmp_path, monkeypatch):
    writer = Writer(); provider = Provider(); app = enabled_app(tmp_path, monkeypatch, writer, {"cainiao": provider})
    store = app.state.store; account_id = store.add_account("cainiao", "合成账号")["id"]
    store.save_credentials(account_id, {"synthetic": "SECRET"})
    with TestClient(app) as client:
        login(client, app)
        wait_until(lambda: app.state.mobile_report_status()["last_generated"] is not None)
        previous = app.state.mobile_report_status()["last_generated"]
        secret = "SYNTHETIC_SECRET_FILEPATH_OR_EXCEPTION"
        writer.failure = MobileReportError("font", secret)
        app.state.sync_one(account_id)
        wait_until(lambda: app.state.mobile_report_status()["last_error_kind"] == "font")
        assert store.account(account_id)["status"] == "ready"
        assert store.parcels()[0]["status"] == "pending"
        assert app.state.mobile_report_status()["last_generated"] == previous
        assert (tmp_path / "private-report/latest.png").read_bytes() == b"SYNTHETIC_SUCCESSFUL_IMAGE"
        settings = client.get("/api/settings").json()
        assert settings["mobile_report_error"] == "font" and secret not in json.dumps(settings)
        logs = store.query("SELECT message FROM activity")
        assert secret not in json.dumps(logs)
        assert any("font" in row["message"] for row in logs)
    store.db.close()


def test_blocked_renderer_does_not_block_requests_or_sync_and_coalesces_refreshes(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    writer = Writer(); guard = threading.Lock(); active = 0; maximum = 0

    def blocking_writer(*args, **kwargs):
        nonlocal active, maximum
        with guard:
            active += 1; maximum = max(maximum, active)
        try:
            if not entered.is_set():
                entered.set()
                assert release.wait(3)
            return writer(*args, **kwargs)
        finally:
            with guard:
                active -= 1

    provider = Provider(); app = enabled_app(tmp_path, monkeypatch, blocking_writer, {"cainiao": provider})
    store = app.state.store; account_id = store.add_account("cainiao", "合成账号")["id"]
    store.save_credentials(account_id, {"synthetic": "SECRET"})
    with TestClient(app) as client:
        try:
            assert entered.wait(2)
            assert client.get("/api/health").status_code == 200
            app.state.sync_one(account_id)
            assert store.account(account_id)["status"] == "ready" and not release.is_set()
            for _ in range(20):
                app.state.refresh_mobile_report()
        finally:
            release.set()
        wait_until(lambda: len(writer.snapshots()) >= 2)
        wait_until(lambda: not app.state.mobile_report_status()["running"])
        assert maximum == 1 and len(writer.snapshots()) <= 3
        assert writer.snapshots()[-1]["accounts"][0]["status"] == "ready"
    store.db.close()


@pytest.mark.parametrize("url", [
    "http://share.fnnas.net/s/SYNTHETIC", "//share.fnnas.net/s/SYNTHETIC", "javascript:alert(1)",
    "https://user:secret@share.fnnas.net/s/SYNTHETIC", "https://share.fnnas.net:0/s/SYNTHETIC",
    "https://share.fnnas.net:bad/s/SYNTHETIC", "https://share.fnnas.net\\attacker.invalid/path",
    "https://share.fnnas.net/s/%0d%0aSYNTHETIC", "https://share.fnnas.net/s/%zz",
    "https://localhost/s/SYNTHETIC", "https://127.0.0.1/s/SYNTHETIC", "https://nas.local/s/SYNTHETIC",
    "https://share.example/s/SYNTHETIC", "https://share.fnnas.net/s/SYNTHETIC BAD",
])
def test_invalid_mobile_share_url_fails_before_creating_store(tmp_path, monkeypatch, url):
    monkeypatch.setenv("HUB_MOBILE_VIEW_URL", url)
    with pytest.raises(ValueError, match="HUB_MOBILE_VIEW_URL"):
        main.create_app(tmp_path / "must-not-exist", {}, scheduler=False)
    assert not (tmp_path / "must-not-exist").exists()


def test_mobile_share_paths_query_and_fragment_are_preserved_without_fetching(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_MOBILE_VIEW_URL", "https://SHARE.FNNAS.NET:443/s/SYNTHETIC?download=1#preview")
    app = main.create_app(tmp_path / "synthetic-db", {}, scheduler=False)
    with TestClient(app) as client:
        login(client, app)
        assert client.get("/api/settings").json()["mobile_view_url"] == "https://share.fnnas.net/s/SYNTHETIC?download=1#preview"
    app.state.store.db.close()


def test_remote_family_cards_match_lan_explicit_ownership_and_keep_secrets_out(tmp_path, monkeypatch):
    saved_feeds = []
    original_write = main.write_mobile_feed
    def capture_feed(directory, snapshot, **kwargs):
        result = original_write(directory, snapshot, **kwargs)
        saved_feeds.append(copy.deepcopy(snapshot))
        return result
    monkeypatch.setattr(main, "write_mobile_feed", capture_feed)
    writer = Writer(); app = enabled_app(tmp_path, monkeypatch, writer)
    store = app.state.store
    store.import_phones([{"owner": "合成家人甲", "phone": "19011110101"},
                         {"owner": "合成家人乙", "phone": "19022220101"}])
    phones = {p["phone"]: p["id"] for p in store.query("SELECT id,phone FROM phones")}
    exact = store.add_account("fengchao", "合成完整号码", phone="19011110101")["id"]
    masked = store.add_account("cainiao", "合成掩码", owner="合成家人甲", phone="190****0101")["id"]
    unassigned = store.add_account("jd", "合成取消归属", phone="19011110101")["id"]
    explicit = store.add_account("pdd", "合成买家")["id"]
    secret = "SYNTHETIC_PRIVATE_FAMILY_TOKEN"
    store.save_credentials(exact, {"token": secret})
    exported = tmp_path / "private-report/latest.json"
    with TestClient(app) as client:
        login(client, app)
        assert client.patch(f"/api/accounts/{unassigned}/identity", json={"phone_id": None}).status_code == 200
        assert client.patch(f"/api/accounts/{explicit}/identity", json={"phone_id": phones["19022220101"]}).status_code == 200
        lan = client.get("/api/mobile-feed").json()
        def final_remote_ready():
            if not saved_feeds or app.state.mobile_report_status()["running"]:
                return False
            entries = {a["id"]: a for a in saved_feeds[-1]["accounts"]}
            return entries.get(explicit, {}).get("phone_id") == phones["19022220101"] and entries.get(unassigned, {}).get("phone_id") is None
        wait_until(final_remote_ready)
        remote = json.loads(exported.read_bytes())
        assert remote["accounts"] == lan["accounts"]
        assert remote["phones"] == lan["phones"]
        entries = {a["id"]: a for a in remote["accounts"]}
        assert entries[exact]["phone_id"] == phones["19011110101"] and entries[exact]["has_credentials"]
        assert entries[masked]["phone_id"] == "" and entries[unassigned]["phone_id"] == ""
        assert not entries[explicit]["has_credentials"] and entries[explicit]["enabled"]
        assert secret not in json.dumps(remote) and "credentials" not in entries[exact]
    store.db.close()
