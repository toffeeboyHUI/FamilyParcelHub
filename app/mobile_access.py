"""Narrow read-only pairing and verified release metadata for the Android client."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
from pathlib import Path

READ_PATHS = frozenset(("/api/mobile-feed", "/api/mobile-release", "/api/mobile-release/apk"))
_key_lock = threading.Lock()


def readonly_key(directory, *, create=False):
    path = Path(directory) / "mobile-readonly.key"
    with _key_lock:
        if not path.exists() and create:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "w", encoding="ascii") as stream:
                    stream.write(secrets.token_urlsafe(48))
                    stream.flush()
                    os.fsync(stream.fileno())
        try:
            value = path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            return ""
        return value if re.fullmatch(r"[A-Za-z0-9_-]{43,128}", value) else ""


def readonly_request(request, directory):
    if request.method not in ("GET", "HEAD") or request.url.path not in READ_PATHS:
        return False
    headers = request.headers.getlist("authorization")
    if len(headers) != 1 or not headers[0].startswith("Bearer ") or len(headers[0]) > 140:
        return False
    key = readonly_key(directory)
    return bool(key) and secrets.compare_digest(headers[0][7:].encode(), key.encode())


def verified_release(directory):
    """A manifest can select only its sibling APK; never a URL or arbitrary file."""
    root = Path(directory)
    try:
        manifest = root / "family-parcel-android-release.json"
        if root.is_symlink() or manifest.is_symlink():
            return None, None
        with manifest.open("rb") as stream:
            raw = stream.read(32769)
        if len(raw) > 32768:
            raise ValueError("release metadata too large")
        item = json.loads(raw)
        filename = item["download_filename"]
        if (item.get("schema_version") != 1 or item.get("package_id") != "com.familyparcel.app"
                or type(item.get("version_code")) is not int or item["version_code"] < 1
                or not isinstance(item.get("version_name"), str) or len(item["version_name"]) > 80
                or not isinstance(filename, str)
                or not re.fullmatch(r"FamilyParcelHub-Android-v[0-9A-Za-z._-]{1,80}\.apk", filename)
                or not re.fullmatch(r"[0-9a-f]{64}", item.get("sha256", ""))
                or type(item.get("size")) is not int or not 0 < item["size"] <= 30 * 1024 * 1024):
            raise ValueError("invalid release metadata")
        apk = root / filename
        if apk.is_symlink() or apk.stat().st_size != item["size"]:
            raise ValueError("invalid release binary")
        if hashlib.sha256(apk.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("release digest mismatch")
        safe = {name: item[name] for name in ("schema_version", "package_id", "version_code", "version_name",
                                             "size", "sha256", "download_filename")}
        safe["notes"] = str(item.get("notes", ""))[:4000]
        return safe, apk
    except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError):
        return None, None
