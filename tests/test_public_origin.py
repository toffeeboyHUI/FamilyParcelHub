"""Synthetic TLS-termination fixtures; never contact a public host or NAS."""

from http.cookies import SimpleCookie

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


PUBLIC = "https://parcel.example"


@pytest.fixture
def app_factory(tmp_path, monkeypatch):
    apps = []

    def factory(public_origin=PUBLIC):
        monkeypatch.setenv("HUB_PUBLIC_ORIGIN", public_origin)
        monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "0")
        app = create_app(tmp_path / f"synthetic-app-{len(apps)}", providers={}, scheduler=False)
        apps.append(app)
        return app

    yield factory
    for app in apps:
        app.state.store.db.close()


def login(client, app, *, origin=None, headers=None):
    headers = dict(headers or {})
    if origin is not None:
        headers["Origin"] = origin
    return client.post("/api/session", json={"code": app.state.store.access_code}, headers=headers)


def session_cookie(response):
    cookie = SimpleCookie()
    cookie.load(response.headers["set-cookie"])
    return cookie["hub_session"]


def test_explicit_public_origin_secures_cookie_over_internal_http_transport(app_factory):
    app = app_factory()
    client = TestClient(app, base_url="http://parcel.example")
    response = login(client, app, origin=PUBLIC)
    assert response.status_code == 200
    cookie = session_cookie(response)
    assert cookie["secure"] and cookie["httponly"]
    assert cookie["samesite"] == "strict"
    assert not cookie["domain"]  # Host-only cookie, no sibling-subdomain scope.


def test_public_origin_logout_removes_cookie_with_matching_attributes(app_factory):
    app = app_factory()
    client = TestClient(app, base_url="http://parcel.example")
    created = session_cookie(login(client, app, origin=PUBLIC))
    response = client.delete("/api/session", headers={"Origin": PUBLIC})
    assert response.status_code == 200
    deleted = session_cookie(response)
    assert deleted["max-age"] == "0"
    for field in ("secure", "httponly", "samesite", "domain", "path"):
        assert deleted[field] == created[field]


@pytest.mark.parametrize("base", ["http://localhost:18766", "http://127.0.0.1:18766", "http://192.168.88.74:18766"])
def test_http_lan_and_localhost_remain_usable_without_secure_cookie(app_factory, base):
    app = app_factory()
    client = TestClient(app, base_url=base)
    response = login(client, app, origin=base)
    assert response.status_code == 200
    assert not session_cookie(response)["secure"]
    assert client.get("/api/dashboard").status_code == 200
    deleted = session_cookie(client.delete("/api/session", headers={"Origin": base}))
    assert not deleted["secure"]


def test_real_https_still_secures_cookie_without_public_origin(app_factory):
    app = app_factory("")
    client = TestClient(app, base_url="https://local.example")
    assert session_cookie(login(client, app, origin="https://local.example"))["secure"]


def test_forged_forwarding_headers_do_not_change_cookie_security_or_csrf(app_factory):
    app = app_factory()
    client = TestClient(app, base_url="http://localhost:18766")
    spoofed = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "parcel.example", "X-Forwarded-For": "192.0.2.10"}
    response = login(client, app, origin="http://localhost:18766", headers=spoofed)
    assert response.status_code == 200
    assert not session_cookie(response)["secure"]
    assert login(client, app, origin=PUBLIC, headers=spoofed).status_code == 403


@pytest.mark.parametrize("origin", ["http://parcel.example", "https://attacker.example", "https://parcel.example.attacker.invalid", "null"])
def test_public_host_requires_exact_configured_https_origin(app_factory, origin):
    app = app_factory()
    client = TestClient(app, base_url="http://parcel.example")
    response = login(client, app, origin=origin, headers={"X-Forwarded-Proto": "https"})
    assert response.status_code == 403


def test_public_host_match_is_exact_not_suffix_based(app_factory):
    app = app_factory()
    client = TestClient(app, base_url="http://parcel.example.attacker.invalid")
    response = login(client, app, origin="http://parcel.example.attacker.invalid")
    assert response.status_code == 200
    assert not session_cookie(response)["secure"]


def test_nonstandard_public_port_must_match_for_security_and_csrf(app_factory):
    app = app_factory("https://parcel.example:8443")
    public = TestClient(app, base_url="http://parcel.example:8443")
    assert session_cookie(login(public, app, origin="https://parcel.example:8443"))["secure"]
    assert login(public, app, origin=PUBLIC).status_code == 403
    different = TestClient(app, base_url="http://parcel.example:18766")
    assert not session_cookie(login(different, app, origin="http://parcel.example:18766"))["secure"]


def test_default_https_port_and_host_case_are_canonicalized(app_factory):
    app = app_factory("https://PARCEL.EXAMPLE:443")
    client = TestClient(app, base_url="http://parcel.example:443")
    assert session_cookie(login(client, app, origin=PUBLIC))["secure"]


def test_public_url_is_only_configured_origin_and_settings_stays_protected(app_factory):
    app = app_factory("https://parcel.example:8443")
    client = TestClient(app, base_url="https://parcel.example:8443")
    assert client.get("/api/settings").status_code == 401
    assert login(client, app, origin="https://parcel.example:8443").status_code == 200
    assert client.get("/api/settings").json()["public_url"] == "https://parcel.example:8443"


def test_public_origin_configuration_does_not_enable_local_setup(app_factory):
    app = app_factory()
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50001))
    assert client.post("/api/local-session").status_code == 403


@pytest.mark.parametrize("invalid", [
    "http://parcel.example", "//parcel.example", "https:parcel.example", "https://",
    "https://parcel.example/", "https://parcel.example/path", "https://parcel.example?", "https://parcel.example?query=1",
    "https://parcel.example#", "https://parcel.example#fragment", "https://user@parcel.example", "https://user:pass@parcel.example",
    "https://parcel.example:bad", "https://parcel.example:0", "https://parcel.example:65536", "https://parcel.example:",
    "https://[invalid", "https://parcel.example\\attacker.invalid", "https://parcel.ex ample", "https://*.example",
])
def test_invalid_public_origin_fails_closed_before_startup(app_factory, invalid):
    with pytest.raises(ValueError, match="HUB_PUBLIC_ORIGIN"):
        app_factory(invalid)
