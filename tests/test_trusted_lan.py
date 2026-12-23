"""Synthetic LAN/proxy boundaries only; no actual NAS, access code or network."""

from http.cookies import SimpleCookie

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import Parcel, SyncResult


LAN_ORIGIN = "http://192.168.88.74:18766"
PUBLIC_ORIGIN = "https://parcel.example"


class SyntheticProvider:
    def sync(self, credentials):
        return SyncResult([Parcel("SYNTHETIC_SOURCE", status="pending", pickup_code="TEST-ONLY")])


@pytest.fixture
def factory(tmp_path, monkeypatch):
    apps = []
    monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "0")
    monkeypatch.setenv("HUB_PUBLIC_ORIGIN", PUBLIC_ORIGIN)
    monkeypatch.delenv("HUB_MOBILE_REPORT_DIR", raising=False)
    monkeypatch.delenv("HUB_MOBILE_VIEW_URL", raising=False)

    def make(cidrs="192.168.88.0/24", hosts="192.168.88.74:18766"):
        monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", cidrs)
        monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", hosts)
        app = create_app(tmp_path / f"synthetic-{len(apps)}", {"cainiao": SyntheticProvider()}, scheduler=False)
        apps.append(app)
        return app

    yield make
    for app in apps:
        app.state.store.db.close()


def test_explicit_lan_peer_and_host_can_use_all_existing_api_without_login(factory):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=("192.168.88.20", 50001))
    assert client.get("/api/dashboard").status_code == 200
    assert client.get("/api/settings").status_code == 200
    assert client.get("/api/activity").status_code == 200
    assert client.post("/api/phones", json={"owner": "合成家人", "phone": "19900000000"}, headers={"Origin": LAN_ORIGIN}).status_code == 200
    account = client.post("/api/accounts", json={"provider": "cainiao", "label": "合成账号"}, headers={"Origin": LAN_ORIGIN})
    assert account.status_code == 200
    account_id = account.json()["id"]
    app.state.store.save_credentials(account_id, {"synthetic": "NOT_A_REAL_TOKEN"})
    app.state.sync_one(account_id)
    parcel_id = client.get("/api/dashboard").json()["parcels"][0]["id"]
    assert client.patch("/api/parcels/" + parcel_id, json={"collected": True}, headers={"Origin": LAN_ORIGIN}).status_code == 200
    assert client.get("/api/dashboard").json()["parcels"][0]["status"] == "collected"


def test_lan_local_session_matches_middleware_and_mints_no_transferable_cookie(factory):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=("192.168.88.20", 50001))
    result = client.post("/api/local-session", headers={"Origin": LAN_ORIGIN})
    assert result.status_code == 200 and result.json()["mode"] == "trusted_lan"
    assert "set-cookie" not in result.headers and not client.cookies
    assert app.state.store.query("SELECT COUNT(*) AS amount FROM sessions")[0]["amount"] == 0
    assert client.get("/api/settings").status_code == 200


@pytest.mark.parametrize("peer", ["203.0.113.17", "192.168.51.20", "172.17.0.1", "10.0.0.10", "127.0.0.1", "::1", "::ffff:192.168.88.20", "testclient"])
def test_exact_host_alone_does_not_trust_external_bridge_loopback_or_unknown_peer(factory, peer):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=(peer, 50001))
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/settings").status_code == 401
    assert client.post("/api/local-session").status_code == 403


@pytest.mark.parametrize("host", [
    "parcel.example", "attacker.invalid:18766", "192.168.88.74.attacker.invalid:18766",
    "192.168.88.74:18767", "192.168.88.74", "192.168.88.75:18766",
    "user@192.168.88.74:18766", "192.168.88.74:18766,attacker.invalid",
])
def test_lan_peer_alone_does_not_trust_public_rebinding_or_wrong_port_host(factory, host):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=("192.168.88.74", 50001))
    assert client.get("/api/dashboard", headers={"Host": host}).status_code == 401
    assert client.post("/api/local-session", headers={"Host": host}).status_code == 403


def test_ambiguous_duplicate_hosts_cannot_trigger_lan_auto_auth(factory):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=("192.168.88.20", 50001))
    headers = [("Host", "192.168.88.74:18766"), ("Host", "parcel.example")]
    assert client.get("/api/settings", headers=headers).status_code == 401


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "192.168.88.20"}, {"X-Real-IP": "192.168.88.20"},
    {"Forwarded": 'for="192.168.88.20";host="192.168.88.74:18766";proto=http'},
    {"X-Forwarded-Host": "192.168.88.74:18766"}, {"X-Forwarded-Proto": "http"},
])
def test_forwarding_headers_never_upgrade_an_untrusted_peer(factory, headers):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=("203.0.113.17", 50001))
    assert client.get("/api/dashboard", headers=headers).status_code == 401
    assert client.get("/api/settings", headers=headers).status_code == 401
    assert client.post("/api/local-session", headers=headers).status_code == 403


def test_proxy_markers_prevent_auto_auth_even_if_proxy_rewrites_host_to_lan(factory):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=("192.168.88.74", 50001))
    headers = {"X-Forwarded-For": "203.0.113.17", "X-Forwarded-Host": "parcel.example"}
    assert client.get("/api/settings", headers=headers).status_code == 401
    assert client.post("/api/local-session", headers=headers).status_code == 403


def test_configured_public_origin_never_gets_lan_auto_auth_even_if_allowlist_overlaps(factory):
    app = factory(hosts="192.168.88.74:18766,parcel.example:443")
    client = TestClient(app, base_url=PUBLIC_ORIGIN, client=("192.168.88.74", 50001))
    assert client.get("/api/settings").status_code == 401
    assert client.post("/api/local-session").status_code == 403


def test_lan_exemption_does_not_bypass_same_origin_checks_for_mutations(factory):
    app = factory()
    client = TestClient(app, base_url=LAN_ORIGIN, client=("192.168.88.20", 50001))
    body = {"owner": "合成家人", "phone": "19900000000"}
    assert client.post("/api/phones", json=body, headers={"Origin": "https://attacker.invalid"}).status_code == 403
    assert client.post("/api/local-session", headers={"Origin": "https://attacker.invalid"}).status_code == 403
    assert app.state.store.query("SELECT * FROM phones") == []


def test_no_lan_configuration_preserves_original_access_code_requirement(factory):
    app = factory(cidrs="", hosts="")
    client = TestClient(app, base_url=LAN_ORIGIN, client=("192.168.88.20", 50001))
    assert client.get("/api/dashboard").status_code == 401
    assert client.post("/api/local-session").status_code == 403
    assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
    assert client.get("/api/settings").status_code == 200


def test_external_access_still_requires_code_and_keeps_existing_secure_cookie_policy(factory):
    app = factory()
    # Model a tunnel whose TCP peer is the NAS but retains its public Host.
    client = TestClient(app, base_url=PUBLIC_ORIGIN, client=("192.168.88.74", 50001))
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/settings").status_code == 401
    response = client.post("/api/session", json={"code": app.state.store.access_code}, headers={"Origin": PUBLIC_ORIGIN})
    assert response.status_code == 200
    cookie = SimpleCookie(); cookie.load(response.headers["set-cookie"])
    assert cookie["hub_session"]["httponly"] and cookie["hub_session"]["secure"]
    assert cookie["hub_session"]["samesite"] == "strict" and cookie["hub_session"]["max-age"] == str(30 * 86400)
    assert not cookie["hub_session"]["domain"]
    assert client.get("/api/settings").status_code == 200
    assert client.delete("/api/session", headers={"Origin": PUBLIC_ORIGIN}).status_code == 200
    assert client.get("/api/dashboard").status_code == 401


def test_valid_external_session_still_works_through_forwarding_proxy(factory):
    app = factory()
    client = TestClient(app, base_url=PUBLIC_ORIGIN, client=("192.168.88.74", 50001))
    headers = {"Origin": PUBLIC_ORIGIN, "X-Forwarded-For": "203.0.113.17", "X-Forwarded-Proto": "https"}
    assert client.post("/api/session", json={"code": app.state.store.access_code}, headers=headers).status_code == 200
    assert client.get("/api/dashboard", headers=headers).status_code == 200


@pytest.mark.parametrize("cidrs,hosts", [
    ("192.168.88.0/24", ""), ("", "192.168.88.74:18766"),
    ("0.0.0.0/0", "192.168.88.74:18766"), ("::/0", "192.168.88.74:18766"),
    ("127.0.0.0/8", "localhost:18766"), ("::1/128", "[::1]:18766"),
    ("192.168.88.20/24", "192.168.88.74:18766"), ("192.168.88.0/99", "192.168.88.74:18766"),
    ("192.168.88.20", "192.168.88.74:18766"),
    ("192.168.88.0/24", "http://192.168.88.74:18766"), ("192.168.88.0/24", "*.example:18766"),
    ("192.168.88.0/24", "user:password@192.168.88.74:18766"), ("192.168.88.0/24", "192.168.88.74"),
    ("192.168.88.0/24", "192.168.88.74:0"),
])
def test_invalid_or_overbroad_lan_config_fails_closed(factory, cidrs, hosts):
    with pytest.raises(ValueError, match="HUB_TRUSTED_LAN"):
        factory(cidrs=cidrs, hosts=hosts)


def test_explicit_ipv6_lan_can_be_configured_without_trusting_unrelated_addresses(factory):
    app = factory(cidrs="fd42:1234::/64", hosts="[fd42:1234::74]:18766")
    trusted = TestClient(app, base_url="http://[fd42:1234::74]:18766", client=("fd42:1234::20", 50001))
    untrusted = TestClient(app, base_url="http://[fd42:1234::74]:18766", client=("fd42:5678::20", 50001))
    assert trusted.get("/api/settings").status_code == 200
    assert untrusted.get("/api/settings").status_code == 401
