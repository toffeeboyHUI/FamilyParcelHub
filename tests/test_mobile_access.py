"""Narrow mobile capabilities and release verification; entirely local fixtures."""
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.main import create_app
from app.mobile_access import READ_PATHS, readonly_key, readonly_request, verified_release


def request(path, *, method="GET", headers=()):
    return Request({"type": "http", "method": method, "path": path, "raw_path": path.encode(),
                    "query_string": b"", "scheme": "https", "server": ("synthetic-outside.example", 443),
                    "client": ("203.0.113.8", 12345), "headers": [(a.lower().encode(), b.encode()) for a, b in headers]})


def release(directory, **changes):
    directory.mkdir(parents=True, exist_ok=True)
    data = b"PK\x03\x04SYNTHETIC_ONLY_NOT_AN_INSTALLABLE_APK"
    filename = "FamilyParcelHub-Android-v0.1.0.apk"
    (directory / filename).write_bytes(data)
    metadata = {"schema_version": 1, "package_id": "com.familyparcel.app", "version_code": 1,
                "version_name": "0.1.0", "download_filename": filename, "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data), "notes": "SYNTHETIC RELEASE ONLY", **changes}
    (directory / "family-parcel-android-release.json").write_text(json.dumps(metadata), encoding="utf-8")
    return metadata, directory / filename


def symlink(link, target):
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Host does not permit synthetic symlink creation")


def test_readonly_key_is_explicitly_created_stable_and_invalid_file_fails_closed(tmp_path):
    assert readonly_key(tmp_path) == "" and not (tmp_path / "mobile-readonly.key").exists()
    key = readonly_key(tmp_path, create=True)
    assert 43 <= len(key) <= 128 and readonly_key(tmp_path, create=True) == key
    (tmp_path / "mobile-readonly.key").write_text("SHORT_SYNTHETIC", encoding="ascii")
    assert readonly_key(tmp_path) == ""


@pytest.mark.parametrize("path", sorted(READ_PATHS))
@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_capability_accepts_only_three_exact_read_paths(tmp_path, path, method):
    key = readonly_key(tmp_path, create=True)
    assert readonly_request(request(path, method=method, headers=[("Authorization", "Bearer " + key)]), tmp_path)


@pytest.mark.parametrize("path,method", [
    ("/api/dashboard", "GET"), ("/api/settings", "GET"), ("/api/mobile-bootstrap", "GET"),
    ("/api/accounts", "POST"), ("/api/sync", "POST"), ("/api/mobile-feed", "POST"),
    ("/api/mobile-release/apk/extra", "GET"), ("/api/mobile-feed/", "GET"), ("/api/local-session", "POST"),
])
def test_capability_cannot_authorize_admin_bootstrap_writes_or_prefixes(tmp_path, path, method):
    key = readonly_key(tmp_path, create=True)
    assert not readonly_request(request(path, method=method, headers=[("Authorization", "Bearer " + key)]), tmp_path)


def test_duplicate_wrong_scheme_and_bad_token_fail_closed(tmp_path):
    key = readonly_key(tmp_path, create=True)
    for headers in ([], [("Authorization", "Basic " + key)], [("Authorization", "Bearer invalid")],
                    [("Authorization", "Bearer " + key), ("Authorization", "Bearer " + key)],
                    [("Authorization", "Bearer " + key + "x")]):
        assert not readonly_request(request("/api/mobile-feed", headers=headers), tmp_path)


def test_verified_release_returns_only_safe_metadata_and_expected_sibling(tmp_path):
    metadata, apk = release(tmp_path, credentials={"token": "SYNTHETIC_PRIVATE"}, arbitrary="SYNTHETIC_PRIVATE")
    safe, actual = verified_release(tmp_path)
    assert actual == apk and safe["sha256"] == metadata["sha256"]
    assert set(safe) == {"schema_version", "package_id", "version_code", "version_name", "size", "sha256", "download_filename", "notes"}
    assert "SYNTHETIC_PRIVATE" not in json.dumps(safe)


@pytest.mark.parametrize("changes", [
    {"download_filename": "../other.apk"}, {"download_filename": "..\\other.apk"},
    {"download_filename": "/tmp/other.apk"}, {"download_filename": "https://synthetic.invalid/other.apk"},
    {"download_filename": "FamilyParcelHub-Android-v1/other.apk"}, {"size": 0}, {"size": -1},
    {"size": 30 * 1024 * 1024 + 1}, {"size": True}, {"sha256": "0" * 64}, {"sha256": "bad"},
    {"version_code": True}, {"version_code": 0}, {"package_id": "synthetic.wrong.package"},
])
def test_invalid_release_fields_paths_sizes_and_digest_are_rejected(tmp_path, changes):
    release(tmp_path, **changes)
    assert verified_release(tmp_path) == (None, None)


def test_release_binary_size_mismatch_missing_file_and_oversized_manifest_reject(tmp_path):
    _, apk = release(tmp_path)
    apk.write_bytes(apk.read_bytes() + b"CHANGED")
    assert verified_release(tmp_path) == (None, None)
    apk.unlink()
    assert verified_release(tmp_path) == (None, None)
    (tmp_path / "family-parcel-android-release.json").write_text(" " * 32769, encoding="ascii")
    assert verified_release(tmp_path) == (None, None)


def test_release_apk_symlink_outside_directory_is_rejected(tmp_path):
    directory = tmp_path / "release"
    _, apk = release(directory)
    outside = tmp_path / "synthetic-outside.apk"
    outside.write_bytes(apk.read_bytes())
    apk.unlink()
    symlink(apk, outside)
    assert verified_release(directory) == (None, None)


def test_release_manifest_symlink_outside_directory_is_rejected(tmp_path):
    directory = tmp_path / "release"
    release(directory)
    manifest = directory / "family-parcel-android-release.json"
    outside = tmp_path / "synthetic-outside.json"
    outside.write_bytes(manifest.read_bytes())
    manifest.unlink()
    symlink(manifest, outside)
    assert verified_release(directory) == (None, None)


@pytest.mark.parametrize("marked", ["family-parcel-android-release.json", "FamilyParcelHub-Android-v0.1.0.apk"])
def test_release_rejects_symlink_marked_paths_without_host_symlink_privileges(tmp_path, monkeypatch, marked):
    """Exercise both checks on Windows where real symlinks require elevation."""
    release(tmp_path)
    concrete = type(Path())

    class SyntheticSymlinkPath(concrete):
        def is_symlink(self):
            return self.name == marked or super().is_symlink()

    monkeypatch.setattr("app.mobile_access.Path", SyntheticSymlinkPath)
    assert verified_release(tmp_path) == (None, None)


@pytest.fixture
def mobile_app(tmp_path, monkeypatch):
    for key in ("HUB_MOBILE_REPORT_DIR", "HUB_MOBILE_VIEW_URL", "HUB_PUBLIC_ORIGIN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HUB_ALLOW_LOCAL_SETUP", "0")
    monkeypatch.setenv("HUB_TRUSTED_LAN_CIDRS", "192.168.88.0/24")
    monkeypatch.setenv("HUB_TRUSTED_LAN_HOSTS", "192.168.88.74:18766")
    app = create_app(tmp_path / "synthetic-data", {}, scheduler=False)
    release(app.state.store.root / "mobile-release")
    yield app
    app.state.store.db.close()


def test_lan_bootstrap_pairs_readonly_reads_but_never_admin_or_mutations(mobile_app):
    home = TestClient(mobile_app, base_url="http://192.168.88.74:18766", client=("192.168.88.20", 50100))
    bootstrap = home.get("/api/mobile-bootstrap")
    assert bootstrap.status_code == 200 and "hub_session" not in bootstrap.cookies
    key = bootstrap.json()["local_key"]
    outside = TestClient(mobile_app, base_url="https://synthetic-outside.example", client=("203.0.113.8", 50101))
    headers = {"Authorization": "Bearer " + key}
    for path in READ_PATHS:
        assert outside.get(path, headers=headers).status_code == 200
    for path, method in (("/api/settings", "GET"), ("/api/dashboard", "GET"), ("/api/mobile-bootstrap", "GET"),
                         ("/api/accounts", "POST"), ("/api/sync", "POST"), ("/api/mobile-feed", "POST")):
        assert outside.request(method, path, headers=headers, json={} if method == "POST" else None).status_code == 401
    assert mobile_app.state.store.accounts() == []


@pytest.mark.parametrize("peer,host,extra", [
    ("203.0.113.8", "192.168.88.74:18766", {}), ("192.168.88.20", "synthetic-outside.example", {}),
    ("127.0.0.1", "192.168.88.74:18766", {}), ("172.17.0.2", "192.168.88.74:18766", {}),
    ("192.168.88.20", "192.168.88.74:18766", {"X-Forwarded-For": "192.168.88.20"}),
])
def test_bootstrap_requires_actual_trusted_lan_even_with_valid_household_session(mobile_app, peer, host, extra):
    client = TestClient(mobile_app, base_url="http://" + host, client=(peer, 50102))
    assert client.post("/api/session", json={"code": mobile_app.state.store.access_code}).status_code == 200
    response = client.get("/api/mobile-bootstrap", headers=extra)
    assert response.status_code == 403
    assert "local_key" not in response.text and not (mobile_app.state.store.root / "mobile-readonly.key").exists()


def test_settings_and_bootstrap_use_operator_share_config_without_exposing_pin_in_settings(mobile_app):
    home = TestClient(mobile_app, base_url="http://192.168.88.74:18766", client=("192.168.88.20", 50100))
    config = {"remote_url": "https://share.fnnas.net:443/s/SYNTHETIC_SHARE",
              "remote_init_url": "https://share.fnnas.net:443/trimcon", "remote_password": "SYNTHETIC_SHARE_PIN"}
    path = mobile_app.state.store.root / "mobile-client.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    paired = home.get("/api/mobile-bootstrap").json()
    settings = home.get("/api/settings")
    assert paired["remote_init_url"] == "https://share.fnnas.net/trimcon"
    assert paired["remote_filename"] == "latest.json"
    assert paired["remote_password"] == config["remote_password"]
    assert settings.json()["mobile_view_url"] == paired["remote_url"]
    assert config["remote_password"] not in settings.text
    path.write_text("INVALID_SYNTHETIC_CONFIG", encoding="ascii")
    assert home.get("/api/settings").json()["mobile_view_url"] == ""
    assert home.get("/api/mobile-bootstrap").status_code == 503

