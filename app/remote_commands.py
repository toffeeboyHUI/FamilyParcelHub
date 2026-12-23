"""Signed refresh-only commands delivered by an isolated fnOS collection.

No uploader receives account, settings or platform-login privileges. Files are
untrusted input; a valid signed nonce is durably reserved before dispatch.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import sqlite3
import stat
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

_COMMAND_KEYS = frozenset(("v", "op", "request_id", "device_id", "issued_at", "key_id", "signature"))
_CONFIG_KEYS = frozenset(("schema_version", "kind", "collection_url", "collection_init_url", "password", "key_id", "key", "status_filename"))
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_FILENAME = re.compile(r"refresh-([0-9a-f]{32})\.json\Z")
_ACK_STATES = frozenset(("started", "queued", "coalesced", "cooldown", "rejected"))


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON field")
        result[name] = value
    return result


def _parent_fd(path):
    """Linux dir-fd traversal pins every directory without following links."""
    if os.open not in os.supports_dir_fd:
        return None
    absolute = path.absolute()
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    current = os.open(absolute.anchor, flags)
    try:
        for part in absolute.parts[1:-1]:
            next_fd = os.open(part, flags, dir_fd=current)
            os.close(current)
            current = next_fd
        return current
    except BaseException:
        os.close(current)
        raise


def _fingerprint(value):
    # Python/NTFS path-stat and handle-stat can disagree on ctime immediately
    # after creation. Linux keeps the extra change-time check used on the NAS.
    changed = value.st_ctime_ns if os.name != "nt" else 0
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, changed, value.st_nlink


def _directory_safe(path):
    return all(not parent.is_symlink() for parent in (path, *path.parents)) and path.is_dir()


def _read_regular(path, limit):
    """Bounded, stable regular-file read; never follow a final symlink/hardlink."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or not 0 < before.st_size <= limit or not _directory_safe(path.parent):
        raise ValueError("invalid private file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    parent = _parent_fd(path)
    try:
        descriptor = os.open(path, flags) if parent is None else os.open(path.name, flags, dir_fd=parent)
    finally:
        if parent is not None:
            os.close(parent)
    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or _fingerprint(opened) != _fingerprint(before):
            raise ValueError("file changed")
        data = stream.read(limit + 1)
        if len(data) > limit or _fingerprint(os.fstat(stream.fileno())) != _fingerprint(before):
            raise ValueError("file changed")
    if _fingerprint(path.lstat()) != _fingerprint(before) or not _directory_safe(path.parent):
        raise ValueError("file changed")
    return data


def _key(directory):
    try:
        value = json.loads(_read_regular(Path(directory) / "mobile-refresh-key.json", 4096), object_pairs_hook=_object)
        if (not isinstance(value, dict) or set(value) != {"key_id", "key"}
                or not isinstance(value["key_id"], str) or not re.fullmatch(r"[0-9a-f]{16}", value["key_id"])
                or not isinstance(value["key"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value["key"])):
            return None
        return value
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


def _origin(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        raise ValueError("invalid collection URL")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("invalid collection URL")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        if "." not in parsed.hostname or parsed.hostname.lower().endswith((".local", ".localhost", ".invalid", ".example", ".test")):
            raise ValueError("invalid collection URL") from None
    else:
        if not address.is_global:
            raise ValueError("invalid collection URL")
    port = parsed.port or 443
    if not 1 <= port <= 65535:
        raise ValueError("invalid collection URL")
    return parsed, (parsed.hostname.lower(), port)


def refresh_configuration(directory):
    """Only the strict-LAN bootstrap may return this private configuration."""
    try:
        value = json.loads(_read_regular(Path(directory) / "mobile-refresh-client.json", 8192), object_pairs_hook=_object)
        secret = _key(directory)
        if (not isinstance(value, dict) or set(value) != _CONFIG_KEYS or type(value["schema_version"]) is not int
                or value["schema_version"] != 1 or value["kind"] != "fn_collection"
                or value["status_filename"] != "refresh-status.json" or not secret
                or value["key_id"] != secret["key_id"] or not isinstance(value["key"], str)
                or not hmac.compare_digest(value["key"].encode(), secret["key"].encode())
                or not isinstance(value["password"], str) or not 1 <= len(value["password"]) <= 200
                or re.search(r"[\x00-\x1f\x7f]", value["password"])):
            return None
        collection, origin = _origin(value["collection_url"])
        init, init_origin = _origin(value["collection_init_url"])
        if not re.fullmatch(r"/s/[A-Za-z0-9_-]{1,100}/?", collection.path) or init.path != "/trimcon" or init_origin != origin:
            return None
        return dict(value)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        return None


def verify_command(raw, filename, secret, now):
    """Return only correctly signed commands, even if their clock is rejected."""
    try:
        if not isinstance(raw, (str, bytes)) or len(raw.encode("utf-8") if isinstance(raw, str) else raw) > 2048:
            return None
        item = json.loads(raw, object_pairs_hook=_object)
        match = _FILENAME.fullmatch(filename)
        if (not match or not isinstance(item, dict) or set(item) != _COMMAND_KEYS
                or type(item["v"]) is not int or item["v"] != 1 or item["op"] != "refresh"
                or not isinstance(item["request_id"], str) or not _HEX32.fullmatch(item["request_id"])
                or item["request_id"] != match[1] or not isinstance(item["device_id"], str) or not _HEX32.fullmatch(item["device_id"])
                or type(item["issued_at"]) is not int or not 0 <= item["issued_at"] <= 4102444800
                or item["key_id"] != secret["key_id"] or not isinstance(item["signature"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", item["signature"])):
            return None
        canonical = f"v1\nrefresh\n{item['request_id']}\n{item['device_id']}\n{item['issued_at']}\n{item['key_id']}"
        expected = hmac.new(secret["key"].encode("ascii"), canonical.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(item["signature"], expected):
            return None
        return item, "expired" if now - item["issued_at"] > 300 else "future" if item["issued_at"] - now > 60 else "valid"
    except (ValueError, TypeError, KeyError, UnicodeError):
        return None


class RemoteCommands:
    def __init__(self, directory, *, dispatch, progress, status_directory=None, clock=None, stability=.5):
        self.root = Path(directory)
        self.inbox = self.root / "mobile-commands"
        self.output = Path(status_directory) if status_directory else self.root / "mobile-view"
        self.dispatch, self.progress = dispatch, progress
        self.clock = clock or time.time
        self.stability = max(.5, float(stability))
        self._seen = {}
        self._scan_stack = []
        # Dispatch can synchronously publish the new queued snapshot back to
        # this processor; terminal observers can also arrive on worker threads.
        self._lock = threading.RLock()
        self._db = None
        self._last_status = None
        self._closed = False

    def enabled(self):
        return refresh_configuration(self.root) is not None and _directory_safe(self.inbox)

    def _database(self):
        if self._db is None:
            path = self.root / "mobile-command-ledger.sqlite3"
            if path.exists() or path.is_symlink():
                entry = path.lstat()
                if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1 or path.is_symlink():
                    raise ValueError("invalid command ledger")
            self._db = sqlite3.connect(path, check_same_thread=False)
            os.chmod(path, 0o600)
            self._db.execute("""CREATE TABLE IF NOT EXISTS commands (
              request_id TEXT PRIMARY KEY, received_at REAL NOT NULL, status TEXT NOT NULL,
              message TEXT NOT NULL, refresh_id TEXT NOT NULL DEFAULT '', retry_after_seconds INTEGER NOT NULL DEFAULT 0,
              accepted INTEGER NOT NULL DEFAULT 0)""")
            self._db.execute("CREATE TABLE IF NOT EXISTS completed_jobs (refresh_id TEXT PRIMARY KEY,snapshot TEXT NOT NULL)")
            # A crash may occur after queueing but before recording its reply.
            # Reserve that nonce permanently; never automatically resubmit it.
            self._db.execute("""UPDATE commands SET status='rejected',accepted=1,
              message='此前请求未能确认处理结果，未自动重发；请核对当前查询状态。' WHERE status='processing'""")
            self._db.commit()
        return self._db

    def _close_scans(self):
        while self._scan_stack:
            self._scan_stack.pop()[2].close()

    def _open_scan(self, folder, depth):
        try:
            if not _directory_safe(folder):
                return False
            info = folder.lstat()
            iterator = os.scandir(folder)
            self._scan_stack.append((folder, depth, iterator, (info.st_dev, info.st_ino)))
            return True
        except OSError:
            return False

    def _files(self):
        """Resume bounded traversal so unrelated uploads cannot hide commands.

        Every consumed directory entry, including an ignored ordinary file,
        uses the same 256-entry budget. At most three iterators stay open.
        """
        if not self._scan_stack and not self._open_scan(self.inbox, 0):
            return
        visited = 0
        while self._scan_stack and visited < 256:
            folder, depth, entries, identity = self._scan_stack[-1]
            try:
                info = folder.lstat()
                if not _directory_safe(folder) or (info.st_dev, info.st_ino) != identity:
                    raise OSError("scan directory changed")
                entry = next(entries)
            except (OSError, StopIteration):
                self._scan_stack.pop()[2].close()
                continue
            visited += 1
            if _FILENAME.fullmatch(entry.name):
                yield Path(entry.path)
            elif depth < 2:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        self._open_scan(Path(entry.path), depth + 1)
                except OSError:
                    continue

    def _candidates(self):
        # Previously observed uploads get their second stability check even
        # when a large directory takes several ticks to traverse. This bounded
        # memory holds paths/fingerprints only, never uploaded file contents.
        yield from tuple(self._seen)
        yield from self._files()

    def _unlink(self, path, observed):
        # Delete only the validated namespace entry, never its target. A
        # changed upload or unsafe parent is left for a later bounded scan.
        try:
            path.relative_to(self.inbox)
            if (_directory_safe(self.inbox) and _directory_safe(path.parent)
                    and _FILENAME.fullmatch(path.name) and _fingerprint(path.lstat()) == _fingerprint(observed)):
                path.unlink()
        except (OSError, ValueError):
            pass

    def _record(self, request_id, status, message, refresh_id="", retry=0, accepted=False):
        db = self._database()
        db.execute("UPDATE commands SET status=?,message=?,refresh_id=?,retry_after_seconds=?,accepted=? WHERE request_id=?",
                   (status, message[:120], refresh_id, retry, int(accepted), request_id))
        db.commit()

    def _consume(self, item, timing):
        db = self._database()
        inserted = db.execute("INSERT OR IGNORE INTO commands(request_id,received_at,status,message) VALUES(?,?,'processing','')",
                              (item["request_id"], self.clock())).rowcount
        db.commit()
        if not inserted:
            return
        identity = item["request_id"]
        if timing != "valid":
            self._record(identity, "rejected", "请求时间超出允许范围，未触发平台查询；请核对手机时间后重新提交。")
            return
        accepted = db.execute("SELECT received_at FROM commands WHERE accepted=1 AND received_at>? ORDER BY received_at",
                              (self.clock() - 3600,)).fetchall()
        if len(accepted) >= 12:
            retry = max(1, min(3600, int(accepted[0][0] + 3600 - self.clock() + .999)))
            self._record(identity, "cooldown", "本小时已达到远程查询次数上限；已有清单继续保留，请稍后再试。", retry=retry)
            return
        try:
            result = self.dispatch()
            status = result.get("status")
            refresh_id = result.get("refresh", {}).get("id", "")
            retry = result.get("retry_after_seconds", 0)
            if (status not in _ACK_STATES - {"rejected"} or type(result.get("accepted")) is not bool
                    or result["accepted"] != (status in ("started", "queued"))
                    or not isinstance(refresh_id, str) or refresh_id and not _HEX32.fullmatch(refresh_id)
                    or status != "cooldown" and not refresh_id
                    or type(retry) is not int or not 0 <= retry <= 3600):
                raise ValueError("invalid queue response")
            messages = {"started": "NAS 已受理，正在准备向平台查询。", "queued": "已排队，等待当前联网查询完成。",
                        "coalesced": "已合并到正在进行或排队的查询，无需重复提交。", "cooldown": "刚刚已请求查询，请稍后再试；可继续更新清单。"}
            self._record(identity, status, messages[status], refresh_id, retry, result["accepted"])
        except Exception:
            self._record(identity, "rejected", "查询请求未能确认处理结果，未自动重发；请核对当前查询状态。", accepted=True)

    def _safe_progress(self, raw=None):
        raw = self.progress() if raw is None else raw
        if not isinstance(raw, dict) or raw.get("state") not in ("idle", "queued", "running", "completed", "failed"):
            raise ValueError("invalid progress")
        identity = raw.get("id", "")
        if not isinstance(identity, str) or identity and not _HEX32.fullmatch(identity):
            raise ValueError("invalid progress")
        result = {"id": identity, "state": raw["state"]}
        for name in ("started_at", "updated_at", "completed_at"):
            value = raw.get(name)
            result[name] = value[:100] if isinstance(value, str) else None
        result["message"] = raw.get("message", "")[:250] if isinstance(raw.get("message"), str) else ""
        for name in ("total", "completed", "succeeded", "failed", "skipped"):
            value = raw.get(name, 0)
            if type(value) is not int or not 0 <= value <= 10000:
                raise ValueError("invalid progress")
            result[name] = value
        return result

    def observe_progress(self, snapshot):
        """Persist the exact terminal copy before a newer global job hides it."""
        if not isinstance(snapshot, dict) or snapshot.get("state") not in ("completed", "failed"):
            return
        safe = self._safe_progress(snapshot)
        if not safe["id"]:
            return
        with self._lock:
            if self._closed or not self.enabled():
                return
            db = self._database()
            db.execute("INSERT OR REPLACE INTO completed_jobs(refresh_id,snapshot) VALUES(?,?)",
                       (safe["id"], json.dumps(safe, ensure_ascii=False, separators=(",", ":"))))
            db.commit()

    def _export(self):
        db = self._database()
        rows = db.execute("SELECT request_id,status,message,refresh_id,retry_after_seconds FROM commands WHERE status!='processing' ORDER BY received_at DESC,rowid DESC LIMIT 32").fetchall()
        requests = [dict(zip(("request_id", "status", "message", "refresh_id", "retry_after_seconds"), row)) for row in rows]
        for request in requests:
            if request["refresh_id"]:
                saved = db.execute("SELECT snapshot FROM completed_jobs WHERE refresh_id=?", (request["refresh_id"],)).fetchone()
                if saved:
                    try:
                        terminal = self._safe_progress(json.loads(saved[0]))
                        if terminal["id"] == request["refresh_id"] and terminal["state"] in ("completed", "failed"):
                            request["refresh"] = terminal
                    except (ValueError, TypeError, KeyError):
                        pass
        refresh = self._safe_progress()
        fingerprint = json.dumps([requests, refresh], ensure_ascii=False, sort_keys=True)
        if fingerprint == self._last_status:
            return
        if not self.output.exists():
            self.output.mkdir(parents=True, exist_ok=True)
        if not _directory_safe(self.output):
            raise ValueError("invalid status directory")
        target = self.output / "refresh-status.json"
        if target.is_symlink() or target.exists() and (not target.is_file() or target.stat().st_nlink != 1):
            raise ValueError("invalid status file")
        payload = {"schema_version": 1, "generated_at": datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(timespec="seconds"),
                   "requests": requests, "refresh": refresh}
        while True:
            blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(blob) <= 16384:
                break
            if not requests:
                raise ValueError("status too large")
            requests.pop()
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.output, prefix=".refresh-status-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(blob)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
            self._last_status = fingerprint
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def poll(self):
        if not self._lock.acquire(blocking=False):
            return 0
        processed = 0
        try:
            if self._closed:
                return 0
            config = refresh_configuration(self.root)
            if not config or not _directory_safe(self.inbox):
                self._close_scans()
                self._seen.clear()
                return 0
            secret = {key: config[key] for key in ("key_id", "key")}
            for path in self._candidates():
                if processed >= 32:
                    break
                try:
                    info = path.lstat()
                    fingerprint = _fingerprint(info)
                    first = self._seen.get(path)
                    if not first or first[0] != fingerprint:
                        if first or len(self._seen) < 256:
                            self._seen[path] = (fingerprint, self.clock())
                        continue
                    if self.clock() - first[1] < self.stability:
                        continue
                    processed += 1
                    try:
                        raw = _read_regular(path, 2048)
                        verified = verify_command(raw, path.name, secret, self.clock())
                        if verified:
                            # Rotation/removal is rechecked immediately before
                            # dispatch; the old key cannot queue another job.
                            current = _key(self.root)
                            if current and current == secret:
                                self._consume(*verified)
                    finally:
                        self._unlink(path, info)
                        self._seen.pop(path, None)
                except (OSError, ValueError, TypeError):
                    self._seen.pop(path, None)
                    continue
            self._export()
            return processed
        finally:
            self._lock.release()

    def close(self):
        with self._lock:
            self._closed = True
            self._close_scans()
            self._seen.clear()
            if self._db is not None:
                self._db.close()
                self._db = None
