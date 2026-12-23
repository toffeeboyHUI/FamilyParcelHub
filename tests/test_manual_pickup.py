"""Synthetic checks for the manual fallback, isolated from platform accounts."""
from fastapi.testclient import TestClient
from app.main import create_app


def test_household_manual_code_is_idempotent_shared_and_can_be_taken(tmp_path):
    app = create_app(tmp_path, {}, scheduler=False)
    payload = {"code": "SYNTH-4-3852", "location": "合成取件点", "title": "合成物品"}
    with TestClient(app) as client:
        path = "/api/manual-pickups"
        assert client.post(path, json=payload).status_code == 401
        assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
        assert client.post(path, headers={"Origin": "https://synthetic.invalid"}, json=payload).status_code == 403
        assert client.post(path, json={**payload, "code": "NEEDSMS"}).status_code == 422
        assert client.post(path, json={**payload, "phone_id": "SYNTH-MISSING"}).status_code == 422
        chosen = client.post(path, json=payload).json()
        duplicate = client.post(path, json=payload).json()
        assert chosen["created"] is True and duplicate["created"] is False and chosen["id"] == duplicate["id"]
        for endpoint in ("/api/dashboard", "/api/mobile-feed"):
            snapshot = client.get(endpoint).json()
            records = snapshot["parcels"]
            assert len(records) == 1
            assert records[0]["id"] == chosen["id"] and records[0]["tracking_number"] == ""
            assert records[0]["pickup_action"]["kind"] == "ready"
            assert records[0]["pickup_code"] == payload["code"] and records[0]["sources"] == []
        assert client.patch("/api/parcels/" + chosen["id"], json={"collected": True}).status_code == 200
        taken = client.get("/api/mobile-feed").json()["parcels"][0]
        assert taken["status"] == "collected" and taken["manual_collected"] and not taken["pickup_code"]
        assert client.patch("/api/parcels/" + chosen["id"], json={"collected": False}).status_code == 200
        assert client.get("/api/mobile-feed").json()["parcels"][0]["pickup_code"] == payload["code"]
        saved = app.state.store.query("SELECT * FROM manual_pickups")[0]
        assert payload["code"] not in saved["payload"] and payload["title"] not in saved["payload"]
