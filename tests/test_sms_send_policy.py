"""Synthetic-only rate protection and device continuity; no real SMS."""
from fastapi.testclient import TestClient
from app import main


def test_explicit_sms_reuses_owned_device_and_throttles_resends(tmp_path, monkeypatch):
    for key in ("HUB_PUBLIC_ORIGIN", "HUB_TRUSTED_LAN_CIDRS", "HUB_TRUSTED_LAN_HOSTS", "HUB_MOBILE_REPORT_DIR"):
        monkeypatch.delenv(key, raising=False)
    class Provider:
        calls = []
        def start_sms(self, phone, ticket, randstr, **kwargs):
            self.calls.append((phone, kwargs))
            return {"challenge_id": "SYNTHETIC_CHALLENGE", "status": "code_sent"}
    p = Provider()
    app = main.create_app(tmp_path / "synthetic-only", {"fengchao": p}, scheduler=False)
    s = app.state.store
    a = s.add_account("fengchao", "SYNTHETIC_A")["id"]
    b = s.add_account("fengchao", "SYNTHETIC_B")["id"]
    device = "0123456789abcdef0123456789abcdef"
    s.save_credentials(a, {"authorization": "SYNTHETIC_PRIVATE_TOKEN", "phone": "19911110000", "device_id": device})
    client = TestClient(app)
    client.post("/api/session", json={"code": s.access_code})
    first = client.post(f"/api/accounts/{a}/sms", json={"phone": "19911110000"})
    assert first.status_code == 200 and p.calls == [("19911110000", {"device_id": device})]
    assert "SYNTHETIC_PRIVATE_TOKEN" not in first.text and device not in first.text
    assert client.post(f"/api/accounts/{a}/sms", json={"phone": "19911110000"}).status_code == 429
    assert client.post(f"/api/accounts/{b}/sms", json={"phone": "19922220000"}).status_code == 429
    assert len(p.calls) == 1
    s.db.close()
