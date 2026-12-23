"""Synthetic display preferences, no production parcels or upstream requests."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.mobile_access import readonly_key
from app.mobile_feed import write_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.storage import Store


ORIGIN = "http://192.168.88.74:18766"
BODY = {"display_name": "合成小区驿站", "aliases": ["合成门口驿站", "合成菜鸟站"]}


@pytest.fixture
def household(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_PUBLIC_ORIGIN", "HUB_MOBILE_VIEW_URL"):
        monkeypatch.delenv(key, raising=False)
    app = create_app(tmp_path / "synthetic", {}, scheduler=False)
    client = TestClient(app, base_url=ORIGIN, client=("192.168.88.20", 40000))
    store = app.state.store
    store.write("INSERT INTO accounts(id,provider,label,created_at) VALUES(?,?,?,?)",
                ("SYNTHETIC_ACCOUNT", "fengchao", "合成授权", "2026-01-01T00:00:00Z"))
    store.success("SYNTHETIC_ACCOUNT", SyncResult([
        Parcel("SYNTHETIC_ONE", tracking_number="SYNTHETIC_WAYBILL_ONE", carrier="合成快递", status="pending",
               pickup_code="TEST-1", location=BODY["aliases"][0]),
        Parcel("SYNTHETIC_TWO", tracking_number="SYNTHETIC_WAYBILL_TWO", carrier="合成快递", status="pending",
               pickup_code="TEST-2", location=BODY["aliases"][1]),
    ]))
    yield app, client
    store.db.close()


def test_place_edit_roundtrip_preserves_parcels_and_can_revoke(household):
    app, client = household
    before = copy.deepcopy(app.state.store.parcels())
    created = client.post("/api/place-aliases", json=BODY)
    assert created.status_code == 200
    group = created.json()["group"]
    grouped = client.get("/api/dashboard").json()["parcels"]
    assert len(grouped) == len(before) == 2
    assert {p["location_display"] for p in grouped} == {BODY["display_name"]}
    assert len({p["location_group_id"] for p in grouped}) == 1
    assert {p["id"] for p in grouped} == {p["id"] for p in before}
    assert {p["location"] for p in grouped} == set(BODY["aliases"])
    assert {p["pickup_code"] for p in grouped} == {p["pickup_code"] for p in before}
    mobile = client.get("/api/mobile-feed").json()["parcels"]
    assert {p["location_display"] for p in mobile} == {BODY["display_name"]}
    assert {p["location_manual_group_id"] for p in mobile} == {group["id"]}
    renamed = {**BODY, "display_name": "合成自选名称"}
    assert client.patch("/api/place-aliases/" + group["id"], json=renamed).status_code == 200
    assert client.get("/api/place-aliases").json()["groups"][0]["display_name"] == renamed["display_name"]
    assert client.delete("/api/place-aliases/" + group["id"]).status_code == 200
    restored = client.get("/api/dashboard").json()["parcels"]
    assert {p["location_display"] for p in restored} == set(BODY["aliases"])
    assert len({p["location_group_id"] for p in restored}) == 2
    assert app.state.store.parcels() == before


def test_conflict_bad_input_and_unknown_update_do_not_mutate(household):
    app, client = household
    assert client.post("/api/place-aliases", json=BODY).status_code == 200
    before = app.state.store.place_aliases()
    assert client.post("/api/place-aliases", json={**BODY, "display_name": "另一合成名"}).status_code == 409
    assert client.post("/api/place-aliases", json={**BODY, "aliases": ["bad\nname"]}).status_code == 400
    assert client.post("/api/place-aliases", json={**BODY, "extra": "not allowed"}).status_code == 422
    assert client.patch("/api/place-aliases/" + "a" * 32, json=BODY).status_code == 404
    assert client.delete("/api/place-aliases/" + "a" * 32).status_code == 404
    assert app.state.store.place_aliases() == before


@pytest.mark.parametrize("method,path", [("post", "/api/place-aliases"), ("patch", "/api/place-aliases/" + "a" * 32),
                                         ("delete", "/api/place-aliases/" + "a" * 32)])
def test_remote_session_and_readonly_key_do_not_grant_place_management(household, method, path):
    app, _ = household
    remote = TestClient(app, base_url=ORIGIN, client=("203.0.113.21", 40001))
    remote.post("/api/session", json={"code": app.state.store.access_code})
    assert remote.get("/api/place-aliases").status_code == 200
    kwargs = {"json": BODY} if method != "delete" else {}
    assert getattr(remote, method)(path, **kwargs).status_code == 403
    remote.cookies.clear()
    kwargs["headers"] = {"Authorization": "Bearer " + readonly_key(app.state.store.root, create=True)}
    assert getattr(remote, method)(path, **kwargs).status_code == 401
    assert app.state.store.place_aliases() == []


def test_cross_origin_and_forwarded_lan_cannot_edit(household):
    app, client = household
    assert client.post("/api/place-aliases", json=BODY, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/place-aliases", json=BODY, headers={"X-Forwarded-For": "192.168.88.20"}).status_code == 401
    assert app.state.store.place_aliases() == []


def test_preferences_survive_store_reopen_and_feed_export(household, tmp_path):
    app, client = household
    group = client.post("/api/place-aliases", json=BODY).json()["group"]
    reopened = Store(app.state.store.root)
    try:
        assert reopened.place_aliases() == [group]
        source = reopened.mobile_report_snapshot()
        write_mobile_feed(tmp_path / "export", source, place_aliases=reopened.place_aliases())
        result = json.loads((tmp_path / "export/latest.json").read_text("utf-8"))
        assert {p["location_display"] for p in result["parcels"]} == {BODY["display_name"]}
        assert "place_aliases" not in result
        assert "groups" not in result
    finally:
        reopened.db.close()
