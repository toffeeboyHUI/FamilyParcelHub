"""Synthetic race: a terminal receipt must never label an older data snapshot."""
import json
from fastapi.testclient import TestClient
from app import main
from app.providers.base import Parcel, SyncResult


def test_export_captures_progress_before_snapshot_if_job_finishes_during_snapshot(tmp_path, monkeypatch):
    store = main.Store(tmp_path / "db")
    aid = store.add_account("pdd", "合成来源")["id"]
    store.success(aid, SyncResult([Parcel("SYNTHETIC", tracking_number="SYNTHETIC_TRACK", carrier="中通", status="pending")]))
    progress = {"id": "SYNTHETIC_JOB", "state": "running"}
    exporter = main._MobileReportExport(store, str(tmp_path / "export"), metadata=lambda: {"refresh": dict(progress)})
    original_snapshot = store.mobile_report_snapshot
    def race_snapshot():
        old_data = original_snapshot()
        progress["state"] = "completed"
        return old_data
    monkeypatch.setattr(store, "mobile_report_snapshot", race_snapshot)
    monkeypatch.setattr(main, "write_mobile_report", lambda *args, **kwargs: {"synthetic": True})
    exporter._render()
    feed = json.loads((tmp_path / "export/latest.json").read_text("utf-8"))
    assert feed["refresh"]["state"] == "running"
    exporter._render()
    assert json.loads((tmp_path / "export/latest.json").read_text("utf-8"))["refresh"]["state"] == "completed"
    store.db.close()


def test_dashboard_progress_is_not_captured_after_a_slow_parcel_read(tmp_path, monkeypatch):
    app = main.create_app(tmp_path / "db", {}, scheduler=False)
    store = app.state.store
    jobs = app.state.refresh_jobs
    response = jobs.request(); identity = response["refresh"]["id"]
    assert jobs.start(identity, 0)
    original = store.parcels
    def race_read():
        value = original()
        jobs.finish(identity)
        return value
    monkeypatch.setattr(store, "parcels", race_read)
    with TestClient(app) as client:
        assert client.post("/api/session", json={"code": store.access_code}).status_code == 200
        data = client.get("/api/dashboard").json()
        assert data["refresh"]["state"] == "running"
        assert jobs.snapshot()["state"] == "completed"
        assert client.get("/api/dashboard").json()["refresh"]["state"] == "completed"
    store.db.close()


def test_feed_timestamp_belongs_to_snapshot_not_serialization_finish():
    from app.mobile_feed import build_mobile_feed
    snapshot = {"generated_at": "2026-10-20T01:00:00Z", "parcels": [], "phones": [], "accounts": []}
    assert build_mobile_feed(snapshot)["generated_at"] == snapshot["generated_at"]
