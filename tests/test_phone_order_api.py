"""Shared sorting on authorized local HTTP only; synthetic family records."""
import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app, _MobileReportExport
from app.mobile_access import readonly_key
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult


@pytest.fixture
def hub(tmp_path):
    app = create_app(tmp_path / "data", providers={}, scheduler=False)
    store = app.state.store
    store.import_phones([{"owner": "合成家人10", "phone": "19900000001"},
                         {"owner": "合成家人2", "phone": "19900000002"},
                         {"owner": "合成家人1", "phone": "19900000003"}])
    with TestClient(app) as c:
        assert c.post("/api/session", json={"code": store.access_code}).status_code == 200
        yield app, c, store, tmp_path
    store.db.close()


def order(c):
    r = c.get("/api/phones/order")
    assert r.status_code == 200
    return r.json()


def ids(rows):
    return [row["id"] for row in rows]


def test_manual_order_shared_by_dashboard_feed_new_browser_and_restart(hub):
    app, c, s, root = hub
    before = order(c)
    desired = list(reversed(ids(before["phones"])))
    r = c.put("/api/phones/order", json={"mode": "manual", "revision": before["phone_sorting"]["revision"], "phone_ids": desired})
    assert r.status_code == 200 and ids(r.json()["phones"]) == desired
    d = c.get("/api/dashboard").json()
    feed = c.get("/api/mobile-feed").json()
    assert ids(d["phones"]) == ids(feed["phones"]) == desired
    assert d["phone_sorting"] == feed["phone_sorting"] == r.json()["phone_sorting"]
    with TestClient(app) as other:
        other.post("/api/session", json={"code": s.access_code})
        assert order(other)["phone_sorting"] == d["phone_sorting"]


def test_automatic_sort_preserves_custom_order_and_name_is_natural(hub):
    app, c, s, root = hub
    previous = order(c)
    manual = ids(previous["phones"])
    for mode, expected in (("name_asc", ["合成家人1", "合成家人2", "合成家人10"]),
                           ("phone_asc", ["合成家人10", "合成家人2", "合成家人1"])):
        current = order(c)
        r = c.put("/api/phones/order", json={"mode": mode, "revision": current["phone_sorting"]["revision"]})
        assert r.status_code == 200 and [p["owner"] for p in r.json()["phones"]] == expected
        assert r.json()["phone_sorting"]["manual_ids"] == manual
    current = order(c)
    r = c.put("/api/phones/order", json={"mode": "manual", "revision": current["phone_sorting"]["revision"]})
    assert ids(r.json()["phones"]) == manual


@pytest.mark.parametrize("kind", ["subset", "duplicate", "unknown", "automatic_ids", "revision_bool", "extra", "mode"])
def test_invalid_sort_requests_cannot_change_any_preferences(hub, kind):
    app, c, s, root = hub
    before = order(c)
    saved = before["phone_sorting"]
    body = {"mode": "manual", "revision": saved["revision"], "phone_ids": saved["manual_ids"]}
    if kind == "subset": body["phone_ids"] = body["phone_ids"][:-1]
    if kind == "duplicate": body["phone_ids"] = [body["phone_ids"][0]] * len(body["phone_ids"])
    if kind == "unknown": body["phone_ids"] = ["SYNTHETIC_UNKNOWN"] + body["phone_ids"][1:]
    if kind == "automatic_ids": body["mode"] = "name_asc"
    if kind == "revision_bool": body["revision"] = True
    if kind == "extra": body["credentials"] = "SYNTHETIC_PRIVATE"
    if kind == "mode": body["mode"] = "SYNTHETIC_UNKNOWN"
    assert c.put("/api/phones/order", json=body).status_code in (400, 422)
    assert order(c) == before


def test_stale_draft_cannot_drop_a_newly_registered_number_and_returns_fresh_state(hub):
    app, c, s, root = hub
    old = order(c)
    assert c.post("/api/phones", json={"owner": "合成新家人", "phone": "19900000004"}).status_code == 200
    r = c.put("/api/phones/order", json={"mode": "manual", "revision": old["phone_sorting"]["revision"], "phone_ids": list(reversed(ids(old["phones"])))})
    assert r.status_code == 409 and len(r.json()["phones"]) == 4
    assert r.json()["phone_sorting"]["revision"] > old["phone_sorting"]["revision"]
    assert order(c)["phone_sorting"] == r.json()["phone_sorting"]


def test_pending_sort_uses_current_merged_parcels_and_updates_both_views(hub):
    app, c, s, root = hub
    aid = s.add_account("cainiao", "合成查询账号")["id"]
    s.save_credentials(aid, {"cookie": "SYNTHETIC_PRIVATE"})
    s.success(aid, SyncResult([Parcel("SYNTHETIC-P1", "SYNTHETICTRACK01", "中通", "pending", phone="19900000002"),
                              Parcel("SYNTHETIC-P2", "SYNTHETICTRACK02", "中通", "pending", phone="19900000002"),
                              Parcel("SYNTHETIC-P3", "SYNTHETICTRACK03", "中通", "pending", phone="19900000001")]))
    current = order(c)
    r = c.put("/api/phones/order", json={"mode": "pending_desc", "revision": current["phone_sorting"]["revision"]})
    assert r.status_code == 200 and r.json()["phones"][0]["phone"] == "19900000002"
    for path in ("/api/dashboard", "/api/mobile-feed"):
        data = c.get(path).json()
        assert ids(data["phones"]) == ids(r.json()["phones"])
        assert data["phone_sorting"] == r.json()["phone_sorting"]
        assert "SYNTHETIC_PRIVATE" not in json.dumps(data)


def test_readonly_mobile_capability_cannot_read_management_or_write_order(hub):
    app, c, s, root = hub
    key = readonly_key(s.root, create=True)
    before = order(c)
    c.cookies.clear()
    headers = {"authorization": "Bearer " + key}
    assert c.get("/api/phones/order", headers=headers).status_code == 401
    assert c.put("/api/phones/order", headers=headers, json={"mode": "name_asc", "revision": before["phone_sorting"]["revision"]}).status_code == 401
    assert c.get("/api/mobile-feed", headers=headers).status_code == 200
    assert s.phone_sorting() == before["phone_sorting"]


def test_remote_snapshot_export_has_exact_same_sorted_family_and_safe_metadata(hub):
    app, c, s, root = hub
    before = order(c)
    desired = list(reversed(ids(before["phones"])))
    s.save_phone_sorting("manual", before["phone_sorting"]["revision"], desired)
    export = _MobileReportExport(s, str(root / "export"))
    export._render()
    data = json.loads((root / "export" / "latest.json").read_text("utf-8"))
    assert ids(data["phones"]) == desired
    assert data["phone_sorting"] == s.phone_sorting()
    # The public snapshot metadata must not carry arbitrary preference values.
    snapshot = {"phones": data["phones"], "parcels": [], "phone_sorting": {**data["phone_sorting"], "credentials": "SYNTHETIC_PRIVATE"}}
    assert "SYNTHETIC_PRIVATE" not in json.dumps(build_mobile_feed(snapshot))
