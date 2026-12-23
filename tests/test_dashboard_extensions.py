"""Synthetic orders, bulk-phone and access-mode interfaces; no real sessions."""

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from app.providers.base import Parcel, SyncResult


LAN = "http://192.168.88.74:18766"
PUBLIC = "https://parcel.example"
PHONE_A = "19911110000"  # Both synthetic numbers deliberately share masked form.
PHONE_B = "19922220000"


@pytest.fixture
def factory(tmp_path, monkeypatch):
    apps = []
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_TRUSTED_LAN_CIDRS", "HUB_TRUSTED_LAN_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HUB_PUBLIC_ORIGIN", PUBLIC)
    monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "0")

    def make(lan=False):
        monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24" if lan else "")
        monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766" if lan else "")
        app = main.create_app(tmp_path / f"synthetic-{len(apps)}", {"jd": object(), "fengchao": object(), "cainiao": object()}, scheduler=False)
        apps.append(app)
        return app

    yield make
    for app in apps:
        app.state.store.db.close()


def authenticated(app, base_url=LAN, peer="192.168.88.20"):
    client = TestClient(app, base_url=base_url, client=(peer, 50001))
    assert client.post("/api/session", json={"code": app.state.store.access_code}, headers={"Origin": base_url}).status_code == 200
    return client


def test_dashboard_orders_are_separate_and_do_not_inflate_parcel_status_counts(factory):
    app = factory(); store = app.state.store
    account = store.add_account("jd", "合成京东账号")["id"]
    secret = "SYNTHETIC_ACCOUNT_TOKEN_NEVER_RETURNED"
    store.save_credentials(account, {"cookie": secret})
    store.success(account, SyncResult([
        Parcel("SYNTHETIC_PACKAGE", "SYNTHETIC_WAYBILL", "合成快递", "in_transit", order_id="SYNTHETIC_REAL_ORDER"),
        Parcel("SYNTHETIC_ORDER_ONLY", status="pending", record_kind="order", order_id="SYNTHETIC_UNSHIPPED", pickup_code="NOT_A_PICKUP_CODE"),
    ]))
    client = authenticated(app)
    result = client.get("/api/dashboard")
    assert result.status_code == 200 and secret not in result.text
    payload = result.json()
    assert len(payload["parcels"]) == 1 and payload["order_count"] == len(payload["orders"]) == 1
    assert payload["parcels"][0]["record_kind"] == "parcel"
    assert payload["orders"][0]["record_kind"] == "order"
    assert payload["orders"][0]["pickup_code"] == "" and payload["orders"][0]["status"] == "unknown"
    assert payload["counts"]["in_transit"] == 1 and payload["counts"]["pending"] == 0 and payload["counts"]["unknown"] == 0
    assert sum(payload["counts"].values()) == 1
    assert client.patch("/api/parcels/" + payload["orders"][0]["id"], json={"collected": True}).status_code == 404


def test_bulk_import_success_returns_counts_and_requests_mobile_refresh(factory, monkeypatch):
    app = factory(); client = authenticated(app)
    refreshed = []
    monkeypatch.setattr(main._MobileReportExport, "request", lambda self: refreshed.append(True))
    response = client.post("/api/phones/import", json={"rows": [
        {"owner": "合成家人甲", "phone": PHONE_A, "note": "合成备注"},
        {"owner": "合成家人甲", "phone": "+86" + PHONE_A, "note": "合成备注"},
        {"owner": "合成家人乙", "phone": PHONE_B},
    ]})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "created": 2, "updated": 0, "unchanged": 0, "duplicates": 1, "row_errors": []}
    assert refreshed == [True]
    assert {p["phone"] for p in app.state.store.query("SELECT phone FROM phones")} == {PHONE_A, PHONE_B}
    assert PHONE_A not in response.text and PHONE_B not in response.text


def test_conflicting_bulk_owner_rejects_whole_batch_with_safe_row_error(factory, monkeypatch):
    app = factory(); client = authenticated(app); store = app.state.store
    store.import_phones([{"owner": "合成原归属", "phone": PHONE_A}])
    refreshed = []; monkeypatch.setattr(main._MobileReportExport, "request", lambda self: refreshed.append(True))
    response = client.post("/api/phones/import", json={"rows": [
        {"owner": "合成新号码", "phone": PHONE_B}, {"owner": "合成不同归属", "phone": PHONE_A},
    ]})
    assert response.status_code == 400
    assert response.json()["detail"] and response.json()["row_errors"][0]["row"] == 2
    assert response.json()["row_errors"][0]["field"] == "owner"
    assert PHONE_A not in response.text and "合成不同归属" not in response.text
    assert store.query("SELECT phone,owner FROM phones") == [{"phone": PHONE_A, "owner": "合成原归属"}]
    assert refreshed == []


@pytest.mark.parametrize("payload", [{}, [], {"rows": None}, {"rows": "bad"}, {"rows": []}, {"rows": [None]},
                                         {"rows": [{"owner": "合成家人", "phone": "199****0000"}]},
                                         {"rows": [{"owner": "合成家人", "phone": PHONE_A} for _ in range(101)]}])
def test_any_bulk_validation_error_is_400_with_row_errors_and_no_write(factory, payload):
    app = factory(); client = authenticated(app)
    response = client.post("/api/phones/import", json=payload)
    assert response.status_code == 400
    assert response.json()["detail"] and response.json()["row_errors"]
    assert app.state.store.query("SELECT * FROM phones") == []


@pytest.mark.parametrize("content", [b"{broken", b"", b"\xff"])
def test_malformed_bulk_json_has_same_safe_400_contract(factory, content):
    app = factory(); client = authenticated(app)
    response = client.post("/api/phones/import", content=content, headers={"Content-Type": "application/json"})
    assert response.status_code == 400 and response.json()["row_errors"][0]["row"] == 0


def test_unexpected_import_failure_never_reflects_or_logs_exception_data(factory, monkeypatch):
    app = factory(); client = authenticated(app); secret = "SYNTHETIC_PRIVATE_EXCEPTION_VALUE"

    def failure(rows):
        raise RuntimeError(secret)

    monkeypatch.setattr(app.state.store, "import_phones", failure)
    response = client.post("/api/phones/import", json={"rows": [{"owner": "合成家人", "phone": PHONE_A}]})
    assert response.status_code == 400 and secret not in response.text
    assert secret not in json.dumps(app.state.store.query("SELECT * FROM activity"))


def test_bulk_endpoint_remains_authenticated_and_same_origin(factory):
    app = factory(lan=True)
    public = TestClient(app, base_url=PUBLIC, client=("192.168.88.74", 50001))
    rows = {"rows": [{"owner": "合成家人", "phone": PHONE_A}]}
    assert public.post("/api/phones/import", json=rows).status_code == 401
    lan = TestClient(app, base_url=LAN, client=("192.168.88.20", 50001))
    assert lan.post("/api/phones/import", json=rows, headers={"Origin": "https://attacker.invalid"}).status_code == 403
    assert app.state.store.query("SELECT * FROM phones") == []


def test_phone_connections_use_full_number_never_masked_suffix_or_friend_inference(factory):
    app = factory(); store = app.state.store
    store.import_phones([{"owner": "合成家人甲", "phone": PHONE_A}, {"owner": "合成家人乙", "phone": PHONE_B}])
    a = store.add_account("fengchao", "合成丰巢甲", phone=PHONE_A)["id"]
    b = store.add_account("fengchao", "合成丰巢乙", phone=PHONE_B)["id"]
    cn = store.add_account("cainiao", "合成菜鸟甲", phone="+86" + PHONE_A)["id"]
    masked = store.add_account("fengchao", "合成掩码账号", phone="199••••0000")["id"]
    secret = "SYNTHETIC_CREDENTIAL_NOT_IN_CONNECTIONS"
    store.save_credentials(b, {"authorization": secret}); store.success(b, SyncResult([]))
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (a,))
    # Even a known parcel on another phone does not assert an account's entire
    # friend/relative authorization scope for automatic SMS-login coverage.
    store.success(cn, SyncResult([Parcel("SYNTHETIC_RELATIVE_PARCEL", phone=PHONE_B, status="pending")]))
    client = authenticated(app)
    response = client.get("/api/dashboard"); payload = response.json()
    by_phone = {phone["phone"]: phone["connections"] for phone in payload["phones"]}
    assert {connection["account_id"] for connection in by_phone[PHONE_A]} == {a, cn}
    assert {connection["account_id"] for connection in by_phone[PHONE_B]} == {b}
    assert masked not in {c["account_id"] for connections in by_phone.values() for c in connections}
    first = next(c for c in by_phone[PHONE_A] if c["account_id"] == a)
    assert first["status"] == "not_connected" and first["enabled"] is False
    assert first["has_credentials"] is False
    assert by_phone[PHONE_B][0]["status"] == "ready" and by_phone[PHONE_B][0]["last_success"]
    assert by_phone[PHONE_B][0]["has_credentials"] is True
    for connections in by_phone.values():
        for connection in connections:
            assert set(connection) == {"account_id", "provider", "status", "last_success", "enabled", "has_credentials"}
    assert secret not in response.text
    assert next(account for account in payload["accounts"] if account["id"] == a)["phone"] == next(account for account in payload["accounts"] if account["id"] == b)["phone"]


@pytest.mark.parametrize("status", [
    "connected", "syncing", "ready", "upstream_error", "network_error",
    "rate_limited", "auth_expired", "verification_required",
])
def test_phone_connection_exposes_saved_authorization_independently_of_query_health(factory, status):
    app = factory(); store = app.state.store
    store.import_phones([{"owner": "合成家人", "phone": PHONE_A}])
    account_id = store.add_account("fengchao", "合成丰巢账号", phone=PHONE_A)["id"]
    secret = "SYNTHETIC_FENGCHAO_CREDENTIAL_NEVER_RETURNED"
    # A masked number returned inside provider credentials must not replace the
    # explicitly entered, complete number used for exact phonebook matching.
    store.save_credentials(account_id, {"authorization": secret, "phone": "199••••0000"})
    store.write("UPDATE accounts SET status=? WHERE id=?", (status, account_id))
    response = authenticated(app).get("/api/dashboard")
    connection = response.json()["phones"][0]["connections"][0]
    assert connection["account_id"] == account_id and connection["status"] == status
    assert connection["has_credentials"] is True
    assert store.query("SELECT phone FROM accounts WHERE id=?", (account_id,))[0]["phone"] == PHONE_A
    assert secret not in response.text


def test_query_success_without_saved_authorization_does_not_claim_phone_is_connected(factory):
    app = factory(); store = app.state.store
    store.import_phones([{"owner": "合成家人", "phone": PHONE_A}])
    account_id = store.add_account("fengchao", "合成无授权账号", phone=PHONE_A)["id"]
    store.success(account_id, SyncResult([]))
    connection = authenticated(app).get("/api/dashboard").json()["phones"][0]["connections"][0]
    assert connection["status"] == "ready" and connection["last_success"]
    assert connection["has_credentials"] is False


@pytest.mark.parametrize("lan,base,peer,expected_mode,enabled", [
    (True, LAN, "192.168.88.20", "trusted_lan", True),
    (True, PUBLIC, "192.168.88.74", "session", True),
    (False, LAN, "192.168.88.20", "session", False),
])
def test_settings_reports_current_access_mode_without_exposing_config_values(factory, lan, base, peer, expected_mode, enabled):
    app = factory(lan=lan)
    client = authenticated(app, base_url=base, peer=peer)
    settings = client.get("/api/settings").json()
    assert settings["access_mode"] == expected_mode
    assert settings["lan_auto_login_enabled"] is enabled
    assert "trusted_lan_cidrs" not in settings and "trusted_lan_hosts" not in settings
