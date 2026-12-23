import asyncio
import base64
import hashlib
import importlib
import ipaddress
import io
import json
import os
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlparse, urlunparse

import httpx
import qrcode
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .providers.base import ProviderError
from .mobile_report import MobileReportError, write_mobile_report
from .mobile_feed import build_mobile_feed, link_account_phones, present_phone, write_mobile_feed
from .account_health import account_login_state, account_query_health
from .account_attention import build_account_attention
from .mobile_access import readonly_key, readonly_request, verified_release
from .pickup_places import location_groups
from .place_aliases import PlaceAliasError, place_catalog
from .storage import Store, exact_phone, now, parcel_event_timestamp
from .login_identity import normalize_identity, present_login_identity
from .phone_order import PhoneOrderConflict, PhoneOrderError
from .sync_policy import SyncPolicy
from .managed_sync import ManagedScopeQueries
from .refresh_jobs import RefreshJobs
from .remote_commands import RemoteCommands, refresh_configuration

VERSION = "0.2.41"
STATIC = Path(__file__).parent / "static"


def _authority(value, default_port):
    """Parse an authority without trusting forwarding headers or URL userinfo."""
    if (not isinstance(value, str) or not value or any(c.isspace() for c in value)
            or any(c in value for c in "\\?#%")):
        return None
    try:
        parsed = urlparse("//" + value)
        if (not parsed.netloc or parsed.path or parsed.query or parsed.fragment
                or parsed.username is not None or parsed.password is not None or value.endswith(":")):
            return None
        host = parsed.hostname
        if not host:
            return None
        if ":" in host:
            host = str(ipaddress.IPv6Address(host))
        else:
            host = host.encode("idna").decode("ascii").lower().rstrip(".")
            if not host or len(host) > 253 or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            ):
                return None
        port = parsed.port if parsed.port is not None else default_port
        return (host, port) if 1 <= port <= 65535 else None
    except (ValueError, UnicodeError):
        return None


def _public_origin(value):
    """A deployment declaration, never a request-provided proxy hint."""
    value = str(value or "").strip()
    if not value:
        return "", None
    try:
        parsed = urlparse(value)
    except ValueError:
        raise ValueError("HUB_PUBLIC_ORIGIN 必须是无路径、用户信息、查询或片段的绝对 HTTPS origin。") from None
    authority = _authority(parsed.netloc, 443)
    if (parsed.scheme != "https" or not authority or parsed.path or "?" in value or "#" in value
            or any(c.isspace() for c in value) or "\\" in value):
        raise ValueError("HUB_PUBLIC_ORIGIN 必须是无路径、用户信息、查询或片段的绝对 HTTPS origin。")
    host, port = authority
    host = f"[{host}]" if ":" in host else host
    return f"https://{host}" + (f":{port}" if port != 443 else ""), authority


def _mobile_view_url(value):
    """Validate an operator-supplied share link; never discover or fetch it."""
    value = str(value or "").strip()
    if not value:
        return ""
    message = "HUB_MOBILE_VIEW_URL 必须是有效的外网 HTTPS 分享链接，不得含用户信息或控制字符。"
    try:
        parsed = urlparse(value)
        authority = _authority(parsed.netloc, 443)
        if (len(value) > 4096 or parsed.scheme != "https" or not authority
                or any(c.isspace() for c in value) or "\\" in value
                or re.search(r"%(?![0-9a-fA-F]{2})", value)
                or re.search(r"[\x00-\x1f\x7f\\]", unquote(value))):
            raise ValueError(message)
        host, port = authority
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host or host.endswith((".local", ".localhost", ".invalid", ".example", ".test")):
                raise ValueError(message)
        else:
            if not address.is_global:
                raise ValueError(message)
        netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port != 443 else "")
        return urlunparse(("https", netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))
    except (ValueError, UnicodeError):
        raise ValueError(message) from None


def _trusted_lan_config(cidrs, hosts):
    """An explicit network + Host allowlist, disabled unless both are set."""
    networks = [part for part in re.split(r"[,\s]+", str(cidrs or "").strip()) if part]
    hostnames = [part for part in re.split(r"[,\s]+", str(hosts or "").strip()) if part]
    if not networks and not hostnames:
        return (), frozenset()
    message = "HUB_TRUSTED_LAN_CIDRS 与 HUB_TRUSTED_LAN_HOSTS 必须一起配置有效网段及带端口的精确Host。"
    if not networks or not hostnames or len(networks) > 32 or len(hostnames) > 32:
        raise ValueError(message)
    try:
        parsed_networks = []
        loopbacks = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))
        for network in networks:
            if "/" not in network:
                raise ValueError(message)
            parsed = ipaddress.ip_network(network, strict=True)
            if parsed.prefixlen == 0 or any(parsed.version == local.version and parsed.overlaps(local) for local in loopbacks):
                raise ValueError(message)
            parsed_networks.append(parsed)
        parsed_hosts = frozenset(_authority(host, 0) for host in hostnames)
        if None in parsed_hosts:
            raise ValueError(message)
        return tuple(parsed_networks), parsed_hosts
    except ValueError:
        raise ValueError(message) from None


class _MobileReportExport:
    """One coalescing asyncio worker; rendering/SQLite snapshots run off-loop."""

    def __init__(self, store, directory, metadata=None):
        self.store = store
        self.enabled = bool(directory)
        self.target = Path(directory) / "latest.png" if self.enabled else None
        self._state_lock = threading.Lock()
        self._render_lock = threading.Lock()
        self._loop = None
        self._event = None
        self._task = None
        self._closing = False
        self._running = False
        self._last_generated = None
        self._last_error_kind = ""
        self.metadata = metadata or (lambda: {})

    def request(self):
        if not self.enabled:
            return
        with self._state_lock:
            loop, event = self._loop, self._event
            closing = self._closing
        if loop is not None and event is not None and not closing:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass  # The ASGI lifespan has already ended; startup regenerates.

    def status(self):
        with self._state_lock:
            return {"enabled": self.enabled, "running": self._running,
                    "last_generated": json.loads(json.dumps(self._last_generated)),
                    "last_error_kind": self._last_error_kind}

    def _render(self):
        with self._render_lock:
            with self._state_lock:
                self._running = True
            try:
                with self.store.lock:
                    # Progress is a lower bound for this data snapshot. Never
                    # attach a later 'completed' receipt to earlier parcels.
                    progress_metadata = self.metadata()
                    snapshot_generated_at = now()
                    snapshot = self.store.mobile_report_snapshot()
                    feed_snapshot = {**snapshot, **self.store.family_order(snapshot["parcels"])}
                    feed_snapshot["generated_at"] = snapshot_generated_at
                    account_numbers = {row["id"]: row["phone"] for row in self.store.query("SELECT id,phone FROM accounts")}
                    links = {row["account_id"]: row["phone_id"] for row in self.store.query("SELECT account_id,phone_id FROM account_phone_links")}
                    feed_snapshot["accounts"] = link_account_phones(snapshot["accounts"], feed_snapshot["phones"], account_numbers, links)
                    place_aliases = self.store.place_aliases()
                feed_snapshot.update(progress_metadata)
                write_mobile_feed(self.target.parent, feed_snapshot, account_numbers=account_numbers, place_aliases=place_aliases)
                metadata = write_mobile_report(self.target, dashboard=snapshot, now=now())
            except Exception as error:
                kind = error.kind if isinstance(error, MobileReportError) and error.kind in ("font", "schema", "config", "overflow", "render", "io") else "internal"
                with self._state_lock:
                    self._last_error_kind = kind
                # Never log exception text, file paths, snapshot data or URLs.
                try:
                    self.store.log(None, "warning", f"手机清单生成失败（{kind}），上一份清单已保留")
                except Exception:
                    pass
            else:
                with self._state_lock:
                    self._last_generated = metadata
                    self._last_error_kind = ""
            finally:
                with self._state_lock:
                    self._running = False

    async def start(self):
        if not self.enabled:
            return
        with self._state_lock:
            self._loop = asyncio.get_running_loop()
            self._event = asyncio.Event()
            self._closing = False
        async def worker():
            while True:
                await self._event.wait()
                # Account/progress writes commonly arrive in one short burst.
                # Read their final durable snapshot once, while keeping a new
                # event during rendering queued for the following snapshot.
                await asyncio.sleep(0.15)
                self._event.clear()
                with self._state_lock:
                    closing = self._closing
                if closing:
                    return
                await asyncio.to_thread(self._render)
        self._task = asyncio.create_task(worker())
        self.request()

    async def stop(self):
        if self._task is None:
            return
        with self._state_lock:
            self._closing = True
        self._event.set()
        # Do not cancel a live to_thread write: finish its bounded atomic write
        # before lifespan exits, rather than leave an untracked render behind.
        await self._task
        with self._state_lock:
            self._loop = self._event = self._task = None


def create_app(data_dir=None, providers=None, scheduler=True):
    public_url, public_authority = _public_origin(os.getenv("HUB_PUBLIC_ORIGIN", ""))
    mobile_view_url = _mobile_view_url(os.getenv("HUB_MOBILE_VIEW_URL", ""))
    lan_networks, lan_hosts = _trusted_lan_config(os.getenv("HUB_TRUSTED_LAN_CIDRS", ""), os.getenv("HUB_TRUSTED_LAN_HOSTS", ""))
    store = Store(data_dir or os.getenv("HUB_DATA_DIR", "data"))
    # A local account grouping is separate from upstream credentials and from
    # recipient/friend coverage. A null row records an explicit unassignment.
    store.write("""CREATE TABLE IF NOT EXISTS account_phone_links (
      account_id TEXT PRIMARY KEY REFERENCES accounts(id),
      phone_id TEXT REFERENCES phones(id), updated_at TEXT NOT NULL)""")
    mobile_export = _MobileReportExport(store, os.getenv("HUB_MOBILE_REPORT_DIR", "").strip())
    if providers is None:
        providers = {}
        for name, cls in (("cainiao", "CainiaoProvider"), ("fengchao", "FengchaoProvider"), ("jd", "JdProvider")):
            try:
                module = importlib.import_module(f"app.providers.{name}")
                options = ({"browser_url": os.getenv("HUB_BROWSER_URL", "").strip(),
                            "browser_key_file": os.getenv("HUB_BROWSER_KEY_FILE", "/browser-control/rpc.key")}
                           if name == "jd" else {})
                providers[name] = getattr(module, cls)(**options)
            except ImportError:
                pass
        if os.getenv("HUB_BROWSER_URL", "").strip():
            from .providers.pdd_assistant import PinduoduoAssistantProvider
            providers["pdd"] = PinduoduoAssistantProvider(
                browser_url=os.environ["HUB_BROWSER_URL"],
                key_file=os.getenv("HUB_BROWSER_KEY_FILE", "/browser-control/rpc.key"))
    sync_jobs = {}
    sync_jobs_lock = threading.Lock()
    manual_account_requests = {}
    session_check_requests = {}
    trace_last_query = {}
    sms_sends = {}
    sms_last_send = -10000.0
    sms_lock = threading.Lock()
    query_gate = threading.Lock()
    challenges = {}
    sync_gate = threading.Lock()
    login_attempts = {}
    interval = max(300, int(os.getenv("HUB_SYNC_INTERVAL", "900")))
    # Each successful or failed run starts a new minimum wait for these
    # web sessions. An explicit refresh still uses the usual safety gates.
    web_session_interval = 8 * 3600
    query_intervals = {"cainiao": web_session_interval, "fengchao": 300,
                       "jd": max(web_session_interval, interval), "pdd": max(web_session_interval, interval)}
    sync_policy = SyncPolicy(base_interval=interval, provider_intervals=query_intervals)
    managed_queries = ManagedScopeQueries(store, sync_policy, interval=query_intervals["pdd"])

    def account_due(account, *, manual=False, respect_backoff=False):
        if managed_queries.managed(account):
            return bool(managed_queries.due(account, manual=manual, respect_backoff=respect_backoff))
        return sync_policy.should_run(account, manual=manual, respect_backoff=respect_backoff)

    def record_query_failure(account_id, version, scope_revision, kind, message, credentials_update=None):
        if scope_revision is not None:
            return managed_queries.global_failure(account_id, version, scope_revision, kind, message)
        return store.failure(account_id, kind, message, expected_version=version,
                             credentials_update=credentials_update)

    refresh_jobs = RefreshJobs(changed=mobile_export.request)
    mobile_export.metadata = lambda: {"refresh": refresh_jobs.snapshot(), "query_intervals": dict(query_intervals)}

    def sync_one(account_id, manual=True, _wait=False, _respect_backoff=False):
        # Coalesce refreshes per account without holding any lock during HTTP.
        # A reauthorization can save immediately; its requested follow-up sync
        # is guaranteed to run after an already-running old-generation query.
        with sync_jobs_lock:
            if account_id in sync_jobs:
                job = sync_jobs[account_id]
                if manual and not _respect_backoff:
                    job["pending"] = True
                    job["manual"] = True
                    job["respect_backoff"] = False
                existing = True
            else:
                job = {"pending": False, "manual": manual, "respect_backoff": _respect_backoff,
                       "done": threading.Event(), "outcome": "skipped"}
                sync_jobs[account_id] = job
                existing = False
        if existing:
            if _wait:
                job["done"].wait()
                return job["outcome"]
            return "coalesced"
        try:
            managed_reloads = 0
            while True:
                retry_new_generation = False
                version = None
                scope_revision = None
                changed = False
                try:
                    try:
                        account = store.account(account_id, secret=True)
                    except KeyError:
                        return "skipped"
                    version = account["credentials_version"]
                    # Revision zero is also a fence: a legacy PDD response
                    # cannot fail a managed mode enabled while it was in flight.
                    scope_revision = account.get("source_scope_revision", 0) if account["provider"] == "pdd" else None
                    if managed_queries.managed(account):
                        scope_revision = account["source_scope_revision"]
                        with query_gate:
                            # Re-read both generations after waiting behind
                            # another query. No old scope can silently fall
                            # back to account-wide shopping writes.
                            current = store.account(account_id, secret=True)
                            if (current["credentials_version"] != version
                                    or current.get("source_scope_revision") != scope_revision):
                                retry_new_generation = True
                            else:
                                due_scopes = managed_queries.due(current, manual=job["manual"],
                                    respect_backoff=job["respect_backoff"])
                                if due_scopes:
                                    provider = providers.get(current["provider"])
                                    if provider is None:
                                        raise ProviderError("unavailable", "此来源尚未配置，已保留上次结果")
                                    outcome = managed_queries.run(current, provider, due_scopes)
                                    changed = outcome.changed
                                    retry_new_generation = outcome.stale
                                    job["outcome"] = outcome.outcome
                    else:
                        if not sync_policy.should_run(account, manual=job["manual"], respect_backoff=job["respect_backoff"]):
                            return job["outcome"]
                        if account["enabled"] and account["credentials"]:
                            provider = providers.get(account["provider"])
                            if not provider:
                                retry_new_generation = not record_query_failure(account_id, version, scope_revision, "unavailable", "此来源尚未配置")
                                changed = not retry_new_generation
                                job["outcome"] = "failed"
                            else:
                                with query_gate:
                                    # Waiting behind another provider must not erase
                                    # a newly persisted authentication pause.
                                    current = store.account(account_id)
                                    if current["credentials_version"] == version and not sync_policy.should_run(current, manual=job["manual"], respect_backoff=job["respect_backoff"]):
                                        return job["outcome"]
                                    if not store.begin_sync(account_id, version):
                                        retry_new_generation = True
                                    else:
                                        changed = True
                                        mobile_export.request()
                                        contextual_sync = getattr(provider, "sync_with_context", None)
                                        if account["provider"] == "jd" and callable(contextual_sync):
                                            has_existing_records = bool(store.query(
                                                "SELECT 1 FROM source_parcels WHERE account_id=? LIMIT 1", (account_id,)))
                                            result = contextual_sync(account["credentials"], has_existing_records=has_existing_records)
                                        else:
                                            result = provider.sync(account["credentials"])
                                        applied = store.success(account_id, result, expected_version=version)
                                        retry_new_generation = not applied
                                        if applied:
                                            sync_policy.success(account_id, version)
                                            job["outcome"] = "succeeded"
                except ProviderError as exc:
                    credentials_update = getattr(exc, "credentials_update", None)
                    applied = record_query_failure(account_id, version, scope_revision, exc.kind, exc.message,
                                                   credentials_update=credentials_update)
                    retry_new_generation = not applied
                    if applied:
                        changed = True
                        sync_policy.failure(account_id, version, exc.kind)
                        job["outcome"] = "failed"
                except (httpx.HTTPError, OSError):
                    applied = record_query_failure(account_id, version, scope_revision, "network_error", "联网查询失败，已保留上次结果，稍后重试")
                    retry_new_generation = not applied
                    if applied:
                        changed = True
                        sync_policy.failure(account_id, version, "network_error")
                        job["outcome"] = "failed"
                except Exception:
                    applied = record_query_failure(account_id, version, scope_revision, "upstream_error", "平台数据未能完整解析，已保留上次结果")
                    retry_new_generation = not applied
                    if applied:
                        changed = True
                        sync_policy.failure(account_id, version, "upstream_error")
                        job["outcome"] = "failed"
                finally:
                    # A scheduler tick that merely skips an account has not
                    # changed the snapshot. Re-rendering all history and PNGs
                    # for every skipped account was a recurring idle CPU cost.
                    if changed:
                        mobile_export.request()
                mode_is_managed = retry_new_generation and scope_revision is not None and (scope_revision > 0 or bool(store.query(
                    "SELECT 1 FROM accounts WHERE id=? AND source_scope_revision>0", (account_id,))))
                if retry_new_generation and mode_is_managed:
                    # One bounded reload follows a concurrent auth/configuration
                    # change. A continuously stale adapter cannot spin the old
                    # unbounded CAS retry loop. Explicit coalesced user work is
                    # still handled by the existing pending-job mechanism.
                    managed_reloads += 1
                    retry_new_generation = managed_reloads <= 1
                with sync_jobs_lock:
                    if retry_new_generation or job["pending"]:
                        job["pending"] = False
                        continue
                    sync_jobs.pop(account_id, None)
                    return job["outcome"]
        finally:
            with sync_jobs_lock:
                if sync_jobs.get(account_id) is job:
                    sync_jobs.pop(account_id, None)
                job["done"].set()

    def sync_all(manual=False, refresh_id=None, remote=False):
        if not manual and refresh_jobs.active():
            return
        if not sync_gate.acquire(blocking=bool(refresh_id)):
            return
        try:
            accounts = [account for account in store.accounts() if account["has_credentials"] and account["enabled"]]
            if not manual:
                accounts = [account for account in accounts if account_due(account)]
            # Fast pickup sources are not held behind a slow order-browser query
            # at the beginning of every round. The one-query gate stays intact.
            def pickup_priority(account):
                # Only explicit native pickup scopes move ahead of shopping
                # history. Unknown/legacy PDD modes keep their original place.
                if account["provider"] == "pdd" and managed_queries.managed(account):
                    sources = account.get("source_scopes")
                    if isinstance(sources, list) and any(isinstance(source, dict)
                            and source.get("source_scope") == "assistant_pickup"
                            and source.get("enabled") in (True, 1) for source in sources):
                        return 2
                return {"fengchao": 0, "cainiao": 1, "jd": 3, "pdd": 4}.get(account["provider"], 5)
            accounts.sort(key=lambda account: (sync_policy.interval_for(account), pickup_priority(account), account["created_at"]))
            if refresh_id:
                # An individual login/query can hold the same transport gate.
                # Keep the manual task visibly queued until it has settled.
                with query_gate:
                    pass
                if not refresh_jobs.start(refresh_id, len(accounts)):
                    return
            for account in accounts:
                if not manual and refresh_jobs.active():
                    # Finish the one active HTTP call, then let the queued
                    # human query take over instead of starting more slow work.
                    break
                # A verified remote button press is the same human retry as
                # LAN. Normal interval/network/schema waits may be bypassed;
                # SyncPolicy still enforces auth/verification and rate limits.
                # Global job cooldown, nonce/replay and transport gates remain.
                outcome = sync_one(account["id"], manual=manual, _wait=True, _respect_backoff=False)
                if refresh_id:
                    refresh_jobs.advance(refresh_id, outcome if outcome in ("succeeded", "failed", "skipped") else "skipped")
            if refresh_id:
                refresh_jobs.finish(refresh_id)
        except Exception:
            if refresh_id:
                refresh_jobs.finish(refresh_id, failed=True)
            else:
                raise
        finally:
            sync_gate.release()

    def request_refresh_result(remote=False):
        result = refresh_jobs.request(queued=sync_gate.locked() or query_gate.locked())
        if result["accepted"]:
            try:
                threading.Thread(target=sync_all, kwargs={"manual": True, "refresh_id": result["refresh"]["id"], "remote": remote}, daemon=True).start()
            except RuntimeError:
                refresh_jobs.finish(result["refresh"]["id"], failed=True)
                raise HTTPException(503, "查询任务暂未启动，已保留包裹，请稍后重试") from None
        return result

    def request_refresh():
        result = request_refresh_result()
        return JSONResponse(result, status_code=202 if result["accepted"] else 200)

    remote_commands = RemoteCommands(store.root, dispatch=lambda: request_refresh_result(remote=True),
                                     progress=refresh_jobs.snapshot,
                                     status_directory=mobile_export.target.parent if mobile_export.enabled else None)
    refresh_jobs.observer = remote_commands.observe_progress

    @asynccontextmanager
    async def lifespan(app):
        # This single-worker service cannot resume a previous process's HTTP
        # request. Keep its records and credentials, but do not leave a dead
        # query displayed as running until the next scheduled attempt.
        store.write("""UPDATE accounts SET status='network_error',
          message='上次查询因服务重启中断，已保留包裹和登录，等待下轮查询'
          WHERE status='syncing'""")
        async def periodic():
            await asyncio.sleep(5)
            while True:
                await asyncio.to_thread(sync_all)
                await asyncio.sleep(30)
        await mobile_export.start()
        task = asyncio.create_task(periodic()) if scheduler else None
        async def command_watcher():
            while True:
                try:
                    await asyncio.to_thread(remote_commands.poll)
                except Exception:
                    # Invalid files, temporarily unavailable storage or export
                    # failures never turn into a query or expose raw content.
                    pass
                await asyncio.sleep(1)
        command_task = asyncio.create_task(command_watcher()) if remote_commands.enabled() else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            if command_task:
                command_task.cancel()
                with suppress(asyncio.CancelledError):
                    await command_task
            # A to_thread scan can have started just before cancellation. The
            # processor lock drains it before closing its private nonce ledger.
            await asyncio.to_thread(remote_commands.close)
            await mobile_export.stop()

    app = FastAPI(title="全家快递", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.store = store
    app.state.providers = providers
    app.state.sync_one = sync_one
    app.state.sync_all = sync_all
    app.state.sync_policy = sync_policy
    app.state.managed_queries = managed_queries
    app.state.refresh_jobs = refresh_jobs
    app.state.scheduler_tick_seconds = 30
    app.state.remote_commands = remote_commands
    app.state.refresh_mobile_report = mobile_export.request
    app.state.mobile_report_status = mobile_export.status

    def is_public_host(request):
        return public_authority is not None and _authority(request.headers.get("host", ""), 443) == public_authority

    def has_forwarding_headers(request):
        # A forwarding marker can only *remove* automatic trust. Its contents
        # are never accepted as a peer address, Host or scheme declaration.
        return any(name in ("forwarded", "x-real-ip") or name.startswith("x-forwarded-") for name in request.headers)

    def trusted_lan(request):
        if not lan_networks or not lan_hosts or is_public_host(request) or has_forwarding_headers(request):
            return False
        hosts = request.headers.getlist("host")
        if len(hosts) != 1 or _authority(hosts[0], 443 if request.url.scheme == "https" else 80) not in lan_hosts:
            return False
        try:
            # This is the actual ASGI/TCP peer. Run uvicorn without proxy-header
            # rewriting; do not extend this to arbitrary private/bridge peers.
            peer = ipaddress.ip_address(request.client.host if request.client else "")
        except ValueError:
            return False
        return not peer.is_loopback and any(peer.version == network.version and peer in network for network in lan_networks)

    def secure_cookie(request):
        # Explicit HTTPS deployment + its exact Host handles TLS termination.
        # Raw X-Forwarded-Proto/Host are intentionally never consulted here.
        return request.url.scheme == "https" or is_public_host(request)

    def origin_allowed(request, origin):
        try:
            parsed = urlparse(origin)
            if parsed.scheme not in ("http", "https") or parsed.path or "?" in origin or "#" in origin:
                return False
            origin_authority = _authority(parsed.netloc, 443 if parsed.scheme == "https" else 80)
        except ValueError:
            return False
        if is_public_host(request):
            return parsed.scheme == "https" and origin_authority == public_authority
        request_authority = _authority(request.headers.get("host", ""), 443 if request.url.scheme == "https" else 80)
        return origin_authority is not None and origin_authority == request_authority

    def session_valid(request):
        token = request.cookies.get("hub_session", "")
        if not token:
            return False
        return bool(store.query("SELECT digest FROM sessions WHERE digest=? AND expires>?", (hashlib.sha256(token.encode()).hexdigest(), time.time())))

    def session_response(request, data):
        token = secrets.token_urlsafe(32)
        store.write("DELETE FROM sessions WHERE expires<?", (time.time(),))
        store.write("INSERT INTO sessions(digest,expires) VALUES(?,?)", (hashlib.sha256(token.encode()).hexdigest(), time.time() + 30 * 86400))
        response = JSONResponse(data)
        response.set_cookie("hub_session", token, httponly=True, samesite="strict", secure=secure_cookie(request), max_age=30 * 86400)
        return response

    @app.middleware("http")
    async def protect(request, call_next):
        path = request.url.path
        public = path in ("/api/health", "/api/session", "/api/local-session")
        if path.startswith("/api/"):
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                origin = request.headers.get("origin")
                if origin and not origin_allowed(request, origin):
                    return JSONResponse({"detail": "请求来源不匹配"}, 403)
            if not public and not trusted_lan(request) and not session_valid(request) and not readonly_request(request, store.root):
                return JSONResponse({"detail": "请先输入家庭访问码"}, 401)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else "no-cache"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob: https://img.pddpic.com https://commimg.pddpic.com https://funimg.pddpic.com https://images.pinduoduo.com; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
        return response

    @app.exception_handler(ProviderError)
    async def provider_error(request, exc):
        status = 410 if exc.kind == "expired" else 429 if exc.kind == "rate_limited" else 409 if exc.kind == "qr_not_ready" else 400
        return JSONResponse({"detail": exc.message, "kind": exc.kind}, status)

    @app.exception_handler(PlaceAliasError)
    async def place_alias_error(request, exc):
        return JSONResponse({"detail": exc.message}, 409 if exc.kind == "conflict" else 400)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": VERSION, "mode": "online", "time": now()}

    @app.get("/api/query-status")
    def query_status():
        # Maintenance must not decrypt/project the full parcel list to know
        # whether a batch or a single-account query is still in flight.
        with sync_jobs_lock:
            querying = bool(sync_jobs)
        return {"version": VERSION, "running": sync_gate.locked(), "querying": querying,
                "refresh": refresh_jobs.snapshot()}

    class Login(BaseModel):
        code: str = Field(max_length=200)

    @app.post("/api/session")
    def login(body: Login, request: Request):
        peer = request.client.host if request.client else "unknown"
        previous = [t for t in login_attempts.get(peer, []) if t > time.time() - 600]
        login_attempts[peer] = previous
        if len(previous) >= 12:
            raise HTTPException(429, "尝试次数过多，请十分钟后再试")
        if not secrets.compare_digest(body.code.strip().encode(), store.access_code.encode()):
            previous.append(time.time())
            raise HTTPException(401, "家庭访问码不正确")
        login_attempts.pop(peer, None)
        return session_response(request, {"ok": True})

    @app.post("/api/local-session")
    def local_session(request: Request):
        if trusted_lan(request):
            # LAN access is checked on every request. Do not mint a portable
            # login token that could later bypass the external access-code UI.
            return {"ok": True, "mode": "trusted_lan"}
        peer = request.client.host if request.client else ""
        try:
            local = ipaddress.ip_address(peer).is_loopback
        except ValueError:
            local = False
        hostname = urlparse(str(request.url)).hostname
        if (not local or hostname not in ("localhost", "127.0.0.1", "::1")
                or os.getenv("HUB_ALLOW_LOCAL_SETUP", "0") != "1" or has_forwarding_headers(request)):
            raise HTTPException(403, "请使用家庭访问码登录")
        return session_response(request, {"ok": True})

    @app.delete("/api/session")
    def logout(request: Request):
        token = request.cookies.get("hub_session", "")
        store.write("DELETE FROM sessions WHERE digest=?", (hashlib.sha256(token.encode()).hexdigest(),))
        response = JSONResponse({"ok": True})
        response.delete_cookie("hub_session", httponly=True, samesite="strict", secure=secure_cookie(request))
        return response

    def trace_context(parcel, accounts=None, parcels=None):
        """Supplement a household parcel without inventing Cainiao coverage.

        Existing Cainiao source identity remains the preferred authorization.
        Otherwise use one already connected household account for a complete,
        unambiguous waybill anchored to a present parcel. Never try accounts in
        succession or use a phone mask to claim recipient identity.
        """
        if not parcel.get("tracking_number"):
            return None
        candidates = store.accounts() if accounts is None else accounts
        by_id = {a["id"]: a for a in candidates}
        live_anchor = None
        if parcel.get("query_suspended"):
            # A retained code can come from a paused source while an enabled,
            # authenticated account still anchors this household waybill.
            # Allow its existing on-demand trace path without reviving any
            # paused query or treating that cached code as current inventory.
            live_anchor = next((s for s in parcel.get("sources", [])
                if not s.get("absent") and not s.get("query_suspended")
                and (a := by_id.get(s["account_id"])) and a.get("enabled")
                and a.get("has_credentials") and a.get("auth_state") == "authenticated"
                and a.get("auth_version") == a.get("credentials_version")), None)
            if live_anchor is None:
                return None
        source = next((s for s in parcel.get("sources", []) if s["provider"] == "cainiao"
                       and by_id.get(s["account_id"], {}).get("enabled")
                       and by_id.get(s["account_id"], {}).get("has_credentials")), None)
        if source:
            return {"account_id": source["account_id"], "source": source, "supplemental": False}
        if (not parcel.get("tracking_number_complete") or parcel.get("carrier_conflict")
                or not str(parcel.get("carrier") or "").strip()):
            return None
        siblings = store.parcels() if parcels is None else parcels
        carriers = {p["carrier"] for p in siblings if p.get("tracking_number_complete")
                    and p.get("tracking_number") == parcel["tracking_number"] and p.get("carrier")}
        if len(carriers) > 1:
            # This upstream endpoint accepts mailNo only; it cannot prove which
            # of two incompatible carrier identities its response belongs to.
            return None
        anchor = live_anchor or next((s for s in parcel.get("sources", []) if not s.get("absent")), None)
        if not anchor:
            return None
        account = next((a for a in candidates if a["provider"] == "cainiao" and a["enabled"]
                        and a["has_credentials"]), None)
        if (account is None or sync_policy.info(account)["auto_paused"]
                or account["status"] in ("auth", "auth_expired", "verification", "verification_required",
                                         "rate_limit", "rate_limited")):
            return None
        return {"account_id": account["id"], "source": anchor, "supplemental": True}

    def phone_display(parcel, phones=None, account_numbers=None):
        """UI-only full numbers with explicit recipient/account provenance.

        Never recover a masked recipient by suffix or account ownership. The
        Store and masked image export keep their existing privacy contract.
        """
        phones = store.query("SELECT id,phone FROM phones") if phones is None else phones
        account_numbers = ({row["id"]: row["phone"] for row in store.query("SELECT id,phone FROM accounts")}
                           if account_numbers is None else account_numbers)
        return present_phone(parcel, phones, account_numbers)

    def pdd_trace_source(parcel, accounts=None):
        provider = providers.get("pdd")
        if (not callable(getattr(provider, "query_assistant_waybill", None))
                or not parcel.get("tracking_number_complete") or parcel.get("carrier_conflict")):
            return None
        by_id = {account["id"]: account for account in (store.accounts() if accounts is None else accounts)}
        return next((source for source in parcel.get("sources", [])
                     if source.get("provider") == "pdd"
                     and source.get("source_scope") in ("assistant_pickup", "assistant_receive")
                     and source.get("source_scope_enabled") is True and not source.get("absent")
                     and (account := by_id.get(source["account_id"]))
                     and account.get("enabled") and account.get("has_credentials")
                     and account.get("auth_state") == "authenticated"
                     and account.get("auth_version") == account.get("credentials_version")), None)

    def query_pdd_trace(parcel, source):
        account_id, source_id = source["account_id"], source["source_id"]
        tracking, carrier = parcel["tracking_number"], parcel["carrier"]
        cache = store.pdd_waybill_detail(account_id, source_id, tracking)
        if cache and parcel_event_timestamp(cache["fetched_at"]) > time.time() - 3600:
            return {"parcel": trace_availability(parcel), "cached": True,
                    "message": "已读取最近一次拼多多物流详情。"}
        account = store.account(account_id, secret=True)
        profile_version = account["credentials_version"]
        scope_version = account["source_scope_revision"]
        if not sync_policy.should_run(account, manual=True):
            raise HTTPException(429, "拼多多当前暂停查询，请核对平台登录状态或等待查询冷却。")
        with sync_jobs_lock:
            if account_id in sync_jobs or not query_gate.acquire(blocking=False):
                raise HTTPException(409, "已有平台正在查询，请稍后补查这件包裹。")
            if time.time() - trace_last_query.get(account_id, 0) < 60:
                query_gate.release()
                raise HTTPException(429, "拼多多详情刚查过，请稍后再试。")
            trace_last_query[account_id] = time.time()
        try:
            current = store.account(account_id)
            if (current["credentials_version"] != profile_version or current["source_scope_revision"] != scope_version
                    or not current["enabled"] or not sync_policy.should_run(current, manual=True)):
                raise HTTPException(409, "拼多多授权或查询范围已变化，请刷新清单。")
            answer = providers["pdd"].query_assistant_waybill(account["credentials"], tracking,
                                                               cache.get("carrier_ref", "") if cache else "")
            if not store.save_pdd_waybill_detail(account_id, source_id, tracking, carrier, answer, profile_version, scope_version):
                raise HTTPException(409, "账号或包裹已变化，本次详情未保存。")
            mobile_export.request()
            return {"parcel": trace_availability(parcel), "cached": False,
                    "message": "已补查拼多多物流详情，同步平台提供的轨迹和收件备注。"}
        except ProviderError as error:
            if error.kind in {"rate_limit", "rate_limited"}:
                if record_query_failure(account_id, profile_version, scope_version, error.kind, error.message):
                    sync_policy.failure(account_id, profile_version, error.kind)
                    mobile_export.request()
            raise
        finally:
            query_gate.release()

    def trace_availability(parcel, accounts=None, parcels=None, phones=None, account_numbers=None):
        if parcels is None:
            parcels = store.parcels()
            parcel = next((p for p in location_groups(parcels, manual_groups=store.place_aliases()) if p["id"] == parcel["id"]), parcel)
        return {**phone_display(parcel, phones, account_numbers),
                "trace_available": bool(pdd_trace_source(parcel, accounts)
                                        or hasattr(providers.get("cainiao"), "query_trace")
                                        and trace_context(parcel, accounts, parcels))}

    @app.get("/api/dashboard")
    def dashboard():
        # If this says completed, all of that job's writes preceded the data
        # reads below. A later state change is exported on the next request.
        refresh_snapshot = refresh_jobs.snapshot()
        generated_at = now()
        parcels = store.parcels()
        orders = store.orders()
        family_order = store.family_order(parcels)
        phones = family_order["phones"]
        links = {row["account_id"]: row["phone_id"] for row in store.query("SELECT account_id,phone_id FROM account_phone_links")}
        full_numbers = {row["id"]: row["phone"] for row in store.query("SELECT id,phone FROM accounts")}
        accounts = [{**account, "sync_policy": sync_policy.info(account), "query_health": account_query_health(account),
                     "login_state": account_login_state(account)} for account in
                    link_account_phones(store.accounts(), phones, full_numbers, links)]
        parcels = location_groups([trace_availability(parcel, accounts, parcels, phones, full_numbers) for parcel in parcels],
                                  manual_groups=store.place_aliases())
        orders = [phone_display(order, phones, full_numbers) for order in orders]
        connections = {}
        # Preserve the existing safe connection contract for the SMS workflow.
        for account in accounts:
            if account["phone_id"]:
                connections.setdefault(account["phone_id"], []).append({
                    "account_id": account["id"], "provider": account["provider"], "status": account["status"],
                    "last_success": account["last_success"], "enabled": bool(account["enabled"]),
                    "has_credentials": bool(account["has_credentials"]),
                })
        phones = [{**phone, "connections": connections.get(phone["id"], [])} for phone in phones]
        return {"version": VERSION, "generated_at": generated_at, "parcels": parcels, "orders": orders, "order_count": len(orders), "accounts": accounts, "interval": interval,
                "attention": build_account_attention(accounts, parcels),
                "phones": phones, "phone_sorting": family_order["phone_sorting"],
                "counts": {s: sum(p["status"] == s for p in parcels) for s in ("pending", "in_transit", "collected", "unknown", "exception")},
                "running": sync_gate.locked(), "providers": list(providers),
                "refresh": refresh_snapshot, "query_intervals": dict(query_intervals), "scheduler_tick_seconds": 30}

    @app.get("/api/mobile-feed")
    def mobile_feed():
        return build_mobile_feed(dashboard(), interval=interval, place_aliases=store.place_aliases())

    @app.get("/api/mobile-bootstrap")
    def mobile_bootstrap(request: Request):
        if not trusted_lan(request):
            raise HTTPException(403, "首次连接请使用家里 Wi-Fi")
        base = str(request.base_url).rstrip("/")
        remote_url, remote_password = mobile_view_url, store.access_code if mobile_view_url else ""
        remote_init_url = ""
        private_config = store.root / "mobile-client.json"
        if private_config.is_file():
            try:
                config = json.loads(private_config.read_text(encoding="utf-8"))
                remote_url = _mobile_view_url(config.get("remote_url", ""))
                remote_init_url = _mobile_view_url(config.get("remote_init_url", ""))
                remote_password = config.get("remote_password", "")
                if not isinstance(remote_password, str) or len(remote_password) > 200:
                    raise ValueError("invalid connection")
            except (OSError, ValueError, TypeError, AttributeError):
                raise HTTPException(503, "手机远程连接配置暂不可用") from None
        result = {"schema_version": 1, "local_url": base + "/api/mobile-feed",
                "local_key": readonly_key(store.root, create=True), "management_url": base + "/",
                "remote_url": remote_url, "remote_kind": "fn_share" if remote_url else "",
                "remote_init_url": remote_init_url,
                "remote_filename": "latest.json", "remote_key": "", "remote_password": remote_password}
        refresh_config = refresh_configuration(store.root)
        if refresh_config:
            result["refresh_config"] = refresh_config
        return result

    @app.get("/api/mobile-release")
    def mobile_release(request: Request):
        metadata, _ = verified_release(store.root / "mobile-release")
        if metadata is None:
            raise HTTPException(503, "正式安装包尚未发布，请稍后重试")
        return {**metadata, "download_url": str(request.base_url).rstrip("/") + "/api/mobile-release/apk"}

    @app.get("/api/mobile-release/apk")
    def mobile_apk():
        metadata, path = verified_release(store.root / "mobile-release")
        if metadata is None:
            raise HTTPException(503, "正式安装包暂不可用")
        return FileResponse(path, filename=metadata["download_filename"], media_type="application/vnd.android.package-archive")

    class AccountInput(BaseModel):
        provider: str
        label: str = Field(min_length=1, max_length=80)
        owner: str = Field(default="", max_length=50)
        phone: str = Field(default="", max_length=30)
        phone_id: str | None = Field(default=None, max_length=80)

    def selected_phone(phone_id):
        rows = store.query("SELECT * FROM phones WHERE id=?", (phone_id,))
        if not rows:
            raise HTTPException(404, "号码不存在，请刷新后重试")
        return rows[0]

    def set_account_identity(account_id, phone_id):
        phone = selected_phone(phone_id) if phone_id is not None else None
        account = store.account(account_id, secret=True)
        if phone and account["provider"] == "fengchao" and account["has_credentials"]:
            credentials = account.get("credentials") or {}
            authorized_phone = exact_phone(credentials.get("phone")) or exact_phone(account["phone"])
            if authorized_phone and authorized_phone != exact_phone(phone["phone"]):
                raise HTTPException(409, "此丰巢授权属于其他手机号，请在目标号码卡片单独登录")
        with store.lock, store.db:
            store.db.execute("""INSERT INTO account_phone_links(account_id,phone_id,updated_at) VALUES(?,?,?)
              ON CONFLICT(account_id) DO UPDATE SET phone_id=excluded.phone_id,updated_at=excluded.updated_at""",
                             (account_id, phone_id, now()))
            store.db.execute("UPDATE accounts SET phone=? WHERE id=?", (phone["phone"] if phone else "", account_id))

    @app.post("/api/accounts")
    def add_account(body: AccountInput):
        if body.provider not in providers:
            raise HTTPException(400, "此平台暂未接入")
        if len(store.accounts()) >= 100:
            raise HTTPException(400, "当前最多管理 100 个平台账号")
        phone = selected_phone(body.phone_id) if body.phone_id is not None else None
        if phone and body.phone and exact_phone(body.phone) != exact_phone(phone["phone"]):
            raise HTTPException(400, "所属号码与账号手机号不一致")
        account = store.add_account(body.provider, body.label, body.owner or (phone["owner"] if phone else ""),
                                    phone["phone"] if phone else body.phone)
        if phone:
            set_account_identity(account["id"], phone["id"])
        account.update(phone_id=phone["id"] if phone else None, identity_source="explicit" if phone else None)
        mobile_export.request()
        return account

    def get_account(account_id):
        try:
            return store.account(account_id, secret=True)
        except KeyError:
            raise HTTPException(404, "账号不存在")

    @app.get("/api/accounts/{account_id}/history")
    def account_history(account_id: str):
        try:
            return store.account_history(account_id)
        except KeyError:
            raise HTTPException(404, "账号不存在") from None

    class EnabledInput(BaseModel):
        enabled: bool

    @app.patch("/api/accounts/{account_id}")
    def toggle_account(account_id: str, body: EnabledInput):
        get_account(account_id)
        store.write("UPDATE accounts SET enabled=? WHERE id=?", (int(body.enabled), account_id))
        mobile_export.request()
        return {"ok": True}

    class AccountIdentityInput(BaseModel):
        model_config = {"extra": "forbid"}
        phone_id: str | None = Field(max_length=80)

    @app.patch("/api/accounts/{account_id}/identity")
    def change_account_identity(account_id: str, body: AccountIdentityInput):
        get_account(account_id)
        set_account_identity(account_id, body.phone_id)
        mobile_export.request()
        return {"ok": True, "phone_id": body.phone_id}

    def check_sms_identity(account_id, phone):
        rows = store.query("""SELECT p.phone FROM account_phone_links l
          JOIN phones p ON p.id=l.phone_id WHERE l.account_id=?""", (account_id,))
        if rows and exact_phone(rows[0]["phone"]) != exact_phone(phone):
            raise HTTPException(409, "此账号已归属其他号码，请先更改所属号码再登录")

    def login_target(account):
        rows = store.query("SELECT phone_id FROM account_phone_links WHERE account_id=?", (account["id"],))
        phone_id = rows[0]["phone_id"] if rows else next((p["id"] for p in store.query("SELECT id,phone FROM phones")
            if exact_phone(p["phone"]) == exact_phone(account["phone"]) and exact_phone(account["phone"])), None)
        return {"phone_id": phone_id, "phone": exact_phone(account["phone"]), "owner": account["owner"]}

    def current_login_source(challenge):
        account = get_account(challenge["account_id"])
        if (account["credentials_version"] != challenge["base_version"]
                or login_target(account) != challenge["target"]):
            raise HTTPException(410, "该账号授权或所属号码已更改，请重新开始登录")
        return account

    def identity_reply(challenge):
        return {"status": "identity_required", "account_id": challenge["account_id"], "provider": challenge["provider"],
            "login_identity": present_login_identity(challenge["candidate_identity"], challenge["target"]["phone"],
                store.query("SELECT id,owner,phone FROM phones"), previous=challenge.get("previous_identity"))}

    def stage_login(challenge, account, result, credentials=None):
        current_login_source(challenge)
        challenge["candidate_identity"] = normalize_identity(result.get("account_identity"))
        challenge["candidate_credentials"] = credentials
        challenge["previous_identity"] = account.get("account_identity")
        challenge["staged"] = True
        return identity_reply(challenge)

    def validated_browser_credentials(provider_name, result, account_id):
        credentials = result.get("credentials")
        if provider_name == "jd":
            if (result.get("account_id") != account_id or not isinstance(credentials, dict)
                    or set(credentials) - {"cookie", "query_mode", "cookie_jar"} or credentials.get("query_mode") != "pc"
                    or not isinstance(credentials.get("cookie"), str) or not 1 <= len(credentials["cookie"]) <= 65536
                    or "\r" in credentials["cookie"] or "\n" in credentials["cookie"]):
                raise HTTPException(502, "京东登录结果无法核对，原登录保留")
            if "cookie_jar" in credentials:
                jar = credentials["cookie_jar"]
                if not isinstance(jar, list) or not 1 <= len(jar) <= 256:
                    raise HTTPException(502, "京东登录结果无法核对，原登录保留")
            return dict(credentials)
        generation = credentials.get("generation") if isinstance(credentials, dict) else None
        if (result.get("account_id", account_id) != account_id or not isinstance(credentials, dict)
                or credentials.get("account_id") != account_id or type(generation) is not int
                or not 1 <= generation <= 9007199254740991):
            raise HTTPException(502, "平台返回的账号会话无法核对")
        return {"account_id": account_id, "generation": generation}

    def commit_login(challenge_id, challenge, phone_id, acknowledge_unverified):
        # Hold the same storage lock through destination selection and the short
        # worker commit. A late response cannot overwrite a newer authorization.
        with store.lock:
            account = current_login_source(challenge)
            phone = selected_phone(phone_id) if phone_id else None
            if phone is None:
                raise HTTPException(400, "请选择归属的家人号码卡")
            identity = challenge["candidate_identity"]
            view = present_login_identity(identity, phone["phone"])
            if view["status"] == "mismatch":
                raise HTTPException(409, "平台返回的手机号与所选号码卡不符，请选择实际手机号对应的卡片")
            if view["status"] != "matched" and acknowledge_unverified is not True:
                raise HTTPException(409, "平台没有返回可完整核验的手机号，请核对实际账号并确认归属")
            destination = account
            moved = phone["phone"] != challenge["target"]["phone"]
            # Reauthorization of the wrong card must never destroy its old
            # working session. Use a separate account for the selected card.
            if moved and account["has_credentials"]:
                reserved = challenge.get("reserved_destination")
                if reserved:
                    destination = get_account(reserved)
                    if destination["phone"] != phone["phone"] or destination["has_credentials"]:
                        raise HTTPException(409, "此登录已为另一张号码卡保留，请重新开始登录")
                else:
                    if len(store.accounts()) >= 100:
                        raise HTTPException(400, "平台账号已达上限，请先整理账号")
                    created = store.add_account(account["provider"], phone["owner"] + " · " +
                        {"jd":"京东","pdd":"拼多多","cainiao":"菜鸟","fengchao":"丰巢"}[account["provider"]], phone["owner"], phone["phone"])
                    challenge["reserved_destination"] = created["id"]
                    destination = get_account(created["id"])
            credentials = challenge.get("candidate_credentials")
            provider = providers[challenge["provider"]]
            if challenge.get("mode") == "browser" and account["provider"] == "pdd" and credentials is None:
                result = provider.confirm_browser(challenge_id, destination["id"])
                credentials = validated_browser_credentials("pdd", result, destination["id"])
            elif account["provider"] == "pdd" and destination["id"] != account["id"]:
                raise HTTPException(409, "此旧登录窗口不支持迁移，请使用新的登录窗口")
            if not isinstance(credentials, dict) or not credentials:
                raise HTTPException(502, "登录授权尚未就绪，请重试")
            current_login_source(challenge)
            credentials = {**credentials, "owner": phone["owner"], "phone": phone["phone"]}
            if not store.save_credentials(destination["id"], credentials, expected_version=destination["credentials_version"],
                    confirmed=True, account_identity=identity, bind_phone_id=phone["id"], identity_confirmed=True):
                raise HTTPException(410, "该账号已更新授权，请使用最新的登录窗口")
            final_view = present_login_identity(identity, phone["phone"], confirmed=True)
            reply = {"ok": True, "status": "confirmed", "account_id": destination["id"],
                "source_account_id": account["id"], "provider": account["provider"],
                "credentials_version": destination["credentials_version"] + 1, "login_identity": final_view,
                "message": "授权已保存到所选号码卡，正在联网查询"}
            challenge.update(confirmed=True, final_reply=reply)
            challenge.pop("candidate_credentials", None)
        if challenge.get("mode") == "browser" and hasattr(provider, "finish_browser"):
            try:
                provider.finish_browser(challenge_id)
            except ProviderError:
                store.log(destination["id"], "warning", "授权已保存，临时登录画面等待后台关闭")
        store.log(destination["id"], "info", "平台授权已确认归属并加密保存")
        mobile_export.request()
        threading.Thread(target=sync_one, args=(destination["id"],), daemon=True).start()
        return reply

    class IdentityConfirmationInput(BaseModel):
        model_config = {"extra": "forbid"}
        phone_id: str = Field(min_length=1, max_length=80)
        acknowledge_unverified: bool = False

    @app.post("/api/auth/{challenge_id}/confirm-identity")
    def confirm_login_identity(challenge_id: str, body: IdentityConfirmationInput):
        challenge = challenges.get(challenge_id)
        if not challenge or time.time() - challenge["at"] > (900 if challenge.get("mode") == "browser" else 600):
            raise HTTPException(410, "登录窗口已过期，请重新连接")
        with challenge["lock"]:
            if challenge.get("confirmed"):
                if challenge["final_reply"]["login_identity"]["target_phone"] != selected_phone(body.phone_id)["phone"]:
                    raise HTTPException(409, "此登录已保存到另一张号码卡，请关闭当前窗口")
                return challenge["final_reply"]
            if not challenge.get("staged"):
                raise HTTPException(409, "请先完成平台登录")
            return commit_login(challenge_id, challenge, body.phone_id, body.acknowledge_unverified)

    def browser_challenge(challenge_id):
        challenge = challenges.get(challenge_id)
        if (not challenge or challenge.get("mode") != "browser"
                or time.time() - challenge["at"] > 900):
            raise HTTPException(410, "官方网页登录会话已过期，请重新连接")
        account = get_account(challenge["account_id"])
        if not challenge.get("confirmed"):
            current_login_source(challenge)
        return challenge, account, providers[challenge["provider"]]

    @app.post("/api/accounts/{account_id}/browser")
    def start_browser(account_id: str):
        account = get_account(account_id)
        provider = providers.get(account["provider"])
        if account["provider"] not in ("pdd", "jd") or not hasattr(provider, "start_browser"):
            raise HTTPException(400, "此平台暂不支持官方网页连接")
        result = provider.start_browser(account_id)
        challenge_id = result.get("challenge_id")
        if not isinstance(challenge_id, str) or not re.fullmatch(r"[a-f0-9]{48}", challenge_id):
            raise HTTPException(502, "官方网页登录画面未能建立，请稍后重试")
        for old_id, old in list(challenges.items()):
            if old.get("mode") == "browser" and old["account_id"] == account_id:
                challenges.pop(old_id, None)
        challenges[challenge_id] = {"account_id": account_id, "provider": account["provider"],
                                    "mode": "browser", "at": time.time(), "lock": threading.Lock(),
                                    "base_version": account["credentials_version"], "target": login_target(account)}
        mode = result.get("mode") if result.get("mode") in ("qr", "web") else "web"
        return {"challenge_id": challenge_id, "status": "pending", "viewport": result.get("viewport"), "mode": mode, "expires_in": 900,
                "qr_status": result.get("qr_status") if result.get("qr_status") in ("ready", "loading", "failed", "unavailable") else "unavailable",
                "image_url": f"/api/browser-auth/{challenge_id}/frame.png",
                "qr_image_url": f"/api/browser-auth/{challenge_id}/qr.png",
                "message": (f"请用原设备上已登录的{'京东' if account['provider'] == 'jd' else '拼多多'} App 扫码" if mode == "qr"
                            else "请在独立的官方网页画面选择登录方式，验证码只填在该画面中")}

    @app.get("/api/browser-auth/{challenge_id}/frame.png")
    def browser_frame(challenge_id: str):
        challenge, _, provider = browser_challenge(challenge_id)
        if challenge.get("confirmed"):
            raise HTTPException(410, "授权已完成，登录画面已关闭")
        return Response(provider.browser_frame(challenge_id), media_type="image/png")

    @app.get("/api/browser-auth/{challenge_id}/qr.png")
    def browser_qr(challenge_id: str):
        challenge, _, provider = browser_challenge(challenge_id)
        if challenge.get("confirmed"):
            raise HTTPException(410, "授权已完成，二维码已关闭")
        return Response(provider.browser_qr(challenge_id), media_type="image/png")

    class BrowserPoint(BaseModel):
        model_config = {"extra": "forbid"}
        x: float = Field(ge=0, le=4096)
        y: float = Field(ge=0, le=4096)

    class BrowserInput(BaseModel):
        model_config = {"extra": "forbid", "populate_by_name": True}
        kind: Literal["click", "drag", "type", "key"]
        x: float | None = Field(default=None, ge=0, le=4096)
        y: float | None = Field(default=None, ge=0, le=4096)
        from_: BrowserPoint | None = Field(default=None, alias="from")
        to: BrowserPoint | None = None
        text: str | None = Field(default=None, max_length=256)
        key: Literal["Enter", "Backspace", "Tab", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown",
                     "Delete", "Escape", "Home", "End", "Control+A", "Meta+A"] | None = None

    @app.post("/api/browser-auth/{challenge_id}/input")
    def browser_input(challenge_id: str, body: BrowserInput):
        challenge, _, provider = browser_challenge(challenge_id)
        if challenge.get("confirmed"):
            raise HTTPException(410, "授权已完成，登录画面已关闭")
        data = body.model_dump(exclude_none=True, by_alias=True)
        expected = {"click": {"kind", "x", "y"}, "drag": {"kind", "from", "to"},
                    "type": {"kind", "text"}, "key": {"kind", "key"}}
        if set(data) != expected[body.kind]:
            raise HTTPException(400, "登录画面操作参数不完整")
        provider.browser_input(challenge_id, data)
        return {"ok": True}

    @app.post("/api/browser-auth/{challenge_id}/poll")
    def poll_browser(challenge_id: str):
        challenge, account, provider = browser_challenge(challenge_id)
        if challenge.get("confirmed"):
            return challenge["final_reply"]
        if not challenge["lock"].acquire(blocking=False):
            return {"status": "pending", "message": "正在核对官方登录状态"}
        try:
            current_login_source(challenge)
            if challenge.get("staged"):
                return identity_reply(challenge)
            result = provider.poll_browser(challenge_id)
            if result.get("status") in {"confirmed", "identity_required"}:
                if result.get("account_id") != account["id"]:
                    raise HTTPException(502, "登录结果与当前账号不匹配，原登录保留")
                credentials = None
                if result.get("status") == "confirmed":
                    credentials = validated_browser_credentials(account["provider"], result, account["id"])
                elif account["provider"] != "pdd" or not hasattr(provider, "confirm_browser"):
                    raise HTTPException(502, "平台登录结果无法核对")
                return stage_login(challenge, account, result, credentials)
            status = result.get("status")
            if status not in {"pending", "verification_required", "expired"}:
                raise HTTPException(502, "暂未能确认官方登录状态")
            pending = {"status": status, "message": {
                "pending": "请在官方画面完成登录，验证码和手机号只填在画面中",
                "verification_required": "平台要求额外验证，请在官方画面中亲自完成",
                "expired": "登录画面已过期，请重新连接",
            }[status]}
            if result.get("qr_status") in ("ready", "loading", "failed", "unavailable"):
                pending["qr_status"] = result["qr_status"]
            if result.get("phase") in ("waiting_scan", "scanned", "verifying", "verification_required"):
                pending["phase"] = result["phase"]
            if (account["provider"] == "jd" and status == "pending"
                    and result.get("login_problem") == "service_navigation"):
                pending["login_problem"] = "service_navigation"
            return pending
        finally:
            challenge["lock"].release()

    @app.post("/api/accounts/{account_id}/qr")
    def start_qr(account_id: str):
        account = get_account(account_id)
        provider = providers[account["provider"]]
        if not hasattr(provider, "start_qr"):
            raise HTTPException(400, "该来源暂用网页登录后导入会话")
        result = provider.start_qr()
        challenge_id = result["challenge_id"]
        challenges[challenge_id] = {"account_id": account_id, "provider": account["provider"], "at": time.time(),
                                    "base_version": account["credentials_version"], "lock": threading.Lock(), "target": login_target(account)}
        qr_content = result.get("qr_content", "")
        if not qr_content:
            raise HTTPException(502, "平台未返回有效二维码")
        challenges[challenge_id]["qr_content"] = qr_content
        lifetime = result.get("expires_in")
        lifetime = lifetime if type(lifetime) is int and 1 <= lifetime <= 600 else 600
        return {"challenge_id": challenge_id, "status": result.get("status", "pending"), "expires_in": lifetime, "image_url": f"/api/auth/{challenge_id}/qr.png"}

    @app.get("/api/auth/{challenge_id}/qr.png")
    def qr_image(challenge_id: str):
        challenge = challenges.get(challenge_id)
        if not challenge or not challenge.get("qr_content"):
            raise HTTPException(404, "二维码已过期")
        if challenge["qr_content"].startswith("data:image/png;base64,"):
            try:
                png = base64.b64decode(challenge["qr_content"].split(",", 1)[1], validate=True)
            except ValueError:
                raise HTTPException(502, "平台二维码图像无效")
            if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > 2_000_000:
                raise HTTPException(502, "平台二维码图像无效")
            return Response(png, media_type="image/png")
        buffer = io.BytesIO()
        qrcode.make(challenge["qr_content"]).save(buffer, format="PNG")
        return Response(buffer.getvalue(), media_type="image/png")

    @app.post("/api/auth/{challenge_id}/poll")
    def poll_qr(challenge_id: str):
        challenge = challenges.get(challenge_id)
        if not challenge or time.time() - challenge["at"] > 600:
            return {"status": "expired", "message": "二维码已过期，请重新生成"}
        if challenge.get("confirmed"):
            return challenge["final_reply"]
        if not challenge["lock"].acquire(blocking=False):
            return {"status": "pending", "message": "正在核对授权"}
        try:
            account = current_login_source(challenge)
            if challenge.get("staged"):
                return identity_reply(challenge)
            result = providers[challenge["provider"]].poll_qr(challenge_id)
            credentials = result.get("credentials")
            if result.get("status") == "confirmed" and credentials:
                return stage_login(challenge, account, result, credentials)
            # Return only explicitly safe fields, no upstream cookies/tokens.
            return {k: result[k] for k in ("status", "message", "verification_url") if k in result}
        finally:
            challenge["lock"].release()

    class SmsInput(BaseModel):
        phone: str = Field(min_length=11, max_length=11, pattern=r"^1\d{10}$")
        slider_ticket: str = Field(default="", max_length=4096)
        slider_randstr: str = Field(default="", max_length=4096)

    @app.post("/api/accounts/{account_id}/sms")
    def start_sms(account_id: str, body: SmsInput):
        nonlocal sms_last_send
        account = get_account(account_id)
        if account["provider"] != "fengchao":
            raise HTTPException(400, "此来源不支持验证码登录")
        check_sms_identity(account_id, body.phone)
        with sms_lock:
            stamp = time.monotonic()
            delay = max(60 - (stamp - sms_sends.get(body.phone, -10000)), 5 - (stamp - sms_last_send))
            if delay > 0:
                raise HTTPException(429, f"请等待 {int(delay) + 1} 秒再获取验证码")
            sms_sends[body.phone] = stamp
            sms_last_send = stamp
        previous = store.account(account_id, secret=True)["credentials"] or {}
        device = previous.get("device_id", "") if previous.get("phone") == body.phone else ""
        kwargs = {"device_id": device} if device else {}
        result = providers["fengchao"].start_sms(body.phone, body.slider_ticket, body.slider_randstr, **kwargs)
        with store.lock:
            current_login_source({"account_id": account_id, "base_version": account["credentials_version"], "target": login_target(account)})
            check_sms_identity(account_id, body.phone)
            store.write("UPDATE accounts SET phone=? WHERE id=?", (body.phone, account_id))
            challenges[result["challenge_id"]] = {"account_id": account_id, "provider": "fengchao", "at": time.time(),
                "phone": body.phone, "base_version": account["credentials_version"], "lock": threading.Lock(),
                "target": login_target(get_account(account_id))}
        mobile_export.request()
        return {k: result[k] for k in ("challenge_id", "status", "message") if k in result}

    class CodeInput(BaseModel):
        code: str = Field(min_length=4, max_length=12, pattern=r"^\d+$")

    @app.post("/api/auth/{challenge_id}/sms")
    def finish_sms(challenge_id: str, body: CodeInput):
        challenge = challenges.get(challenge_id)
        if not challenge or time.time() - challenge["at"] > 600:
            raise HTTPException(400, "验证码会话已过期，请重新获取")
        with challenge["lock"]:
            if challenge.get("confirmed"):
                return challenge["final_reply"]
            account = current_login_source(challenge)
            if challenge.get("staged"):
                return identity_reply(challenge)
            if challenge.get("phone"):
                check_sms_identity(challenge["account_id"], challenge["phone"])
            provider = providers[challenge["provider"]]
            if hasattr(provider, "complete_sms_with_identity"):
                result = provider.complete_sms_with_identity(challenge_id, body.code)
                credentials = result.get("credentials")
            else:
                credentials = provider.complete_sms(challenge_id, body.code)
                result = {"account_identity": {"phone_verified_full": challenge["phone"], "evidence": "sms_verified"}}
            staged = stage_login(challenge, account, result, credentials)
            if staged["login_identity"]["status"] == "matched" and challenge["target"]["phone_id"]:
                return commit_login(challenge_id, challenge, challenge["target"]["phone_id"], False)
            return staged

    class ImportInput(BaseModel):
        content: str = Field(min_length=3, max_length=50000)

    @app.post("/api/accounts/{account_id}/credentials")
    def import_credentials(account_id: str, body: ImportInput):
        account = get_account(account_id)
        if account["provider"] == "pdd":
            raise HTTPException(400, "拼多多请使用官方网页连接，会话由独立浏览器加密保存")
        try:
            parsed = json.loads(body.content) if body.content.lstrip().startswith("{") else None
        except ValueError:
            raise HTTPException(400, "会话 JSON 格式不正确")
        if parsed is not None:
            if not isinstance(parsed, dict):
                raise HTTPException(400, "会话必须是 JSON 对象")
            credentials = parsed
        elif account["provider"] == "fengchao":
            credentials = {"authorization": body.content.strip(), "phone": account["phone"]}
        else:
            cookies = {}
            for fragment in body.content.split(";"):
                if "=" in fragment:
                    k, v = fragment.strip().split("=", 1)
                    cookies[k] = v
            if not cookies:
                raise HTTPException(400, "未识别到 Cookie")
            credentials = {"cookies": cookies}
        if account["provider"] == "fengchao" and exact_phone(credentials.get("phone")):
            check_sms_identity(account_id, credentials["phone"])
        store.save_credentials(account_id, credentials)
        mobile_export.request()
        threading.Thread(target=sync_one, args=(account_id,), daemon=True).start()
        return {"ok": True, "message": "会话已保存，正在进行真实联网查询"}

    @app.post("/api/sync")
    def refresh():
        return request_refresh()

    @app.post("/api/mobile-refresh")
    def mobile_refresh(request: Request):
        # A read-only capability never gains write power. Even a valid normal
        # browser session cannot trigger this mobile action outside trusted LAN.
        if not trusted_lan(request):
            raise HTTPException(403, "向平台查询请先连接家庭 Wi-Fi；外网可刷新已生成的只读清单")
        return request_refresh()

    @app.post("/api/accounts/{account_id}/sync")
    def refresh_account(account_id: str):
        account = get_account(account_id)
        policy = sync_policy.info(account)
        if policy["auto_paused"]:
            raise HTTPException(409, "此账号需要重新授权或完成官方验证，自动重试已暂停")
        if policy["last_error_kind"] in {"rate_limit", "rate_limited"} and policy["backoff_remaining_seconds"]:
            return {"ok": True, "status": "cooldown", "accepted": False,
                    "retry_after_seconds": policy["backoff_remaining_seconds"],
                    "message": "平台正在限制查询频率，已保留包裹；请等待后台退避后再查询"}
        with sync_jobs_lock:
            if account_id in sync_jobs:
                return {"ok": True, "status": "coalesced", "accepted": False,
                        "message": "此账号正在联网查询，本次已合并，请等待当前结果"}
            stamp = time.monotonic()
            remaining = max(0, int(60 - (stamp - manual_account_requests.get(account_id, stamp - 60)) + .999))
            if remaining:
                return {"ok": True, "status": "cooldown", "accepted": False, "retry_after_seconds": remaining,
                        "message": f"此账号刚刚已请求查询，请在 {remaining} 秒后再试"}
            manual_account_requests[account_id] = stamp
        queued = query_gate.locked() or sync_gate.locked()
        threading.Thread(target=sync_one, args=(account_id,), daemon=True).start()
        return {"ok": True, "status": "queued" if queued else "started", "accepted": True,
                "message": "已排队，等待当前联网查询" if queued else "已受理此账号的联网查询"}

    @app.post("/api/accounts/{account_id}/session-check")
    def check_account_session(account_id: str):
        # This is an explicit diagnostic, never an automatic retry. It uses
        # the existing NAS-local session and cannot update credentials, account
        # status, parcel state, query timestamps or synchronization policy.
        account = get_account(account_id)
        service = {"jd": "京东", "cainiao": "菜鸟"}.get(account["provider"])
        provider = providers.get(account["provider"])
        if service is None or not callable(getattr(provider, "check_session", None)):
            raise HTTPException(400, "当前平台没有独立的登录状态检查")
        policy = sync_policy.info(account)
        if policy["last_error_kind"] in {"rate_limit", "rate_limited"} and policy["backoff_remaining_seconds"]:
            raise HTTPException(429, "平台限制查询频率，请在冷却结束后再检查")
        if not account["enabled"] or not account["has_credentials"]:
            raise HTTPException(409, "账号未启用或尚未保存授权，未发送检查请求")
        with sync_jobs_lock:
            if account_id in sync_jobs:
                raise HTTPException(409, "此账号正在查询，请等待当前查询结束后检查登录状态")
            stamp = time.monotonic()
            remaining = max(0, int(60 - (stamp - session_check_requests.get(account_id, stamp - 60)) + .999))
            if remaining:
                raise HTTPException(429, f"刚刚已检查登录状态，请在 {remaining} 秒后再试")
            if not query_gate.acquire(blocking=False):
                raise HTTPException(409, "已有平台正在联网查询，请稍后再检查登录状态")
            session_check_requests[account_id] = stamp
        try:
            current = store.account(account_id, secret=True)
            version = current["credentials_version"]
            if (version != account["credentials_version"] or not current["enabled"]
                    or not current["credentials"]):
                raise HTTPException(409, "账号授权已变化，未发送检查请求")
            try:
                result = provider.check_session(current["credentials"])
            except (ProviderError, httpx.HTTPError, OSError) as error:
                # Only controlled categories select fixed local prose. Never
                # pass a provider message, raw response or cookie to the client.
                kind = error.kind if isinstance(error, ProviderError) else "network"
                message = (f"{service}官方登录状态检查遇到安全验证，尚未确认会话是否失效。"
                           if kind in ("verification", "verification_required") else
                           f"{service}官方登录状态检查暂时限频，尚未确认会话是否失效。"
                           if kind in ("rate_limit", "rate_limited") else
                           f"未能取得{service}官方登录状态的明确结果，尚未确认会话是否失效。")
                result = None
            except Exception:
                # Unexpected adapters must also fail closed without leaking
                # exception text, which can contain request/session details.
                result = None
                message = f"{service}官方登录状态检查未能完成，尚未确认会话是否失效。"
            else:
                message = f"{service}官方登录状态响应结构未能确认，尚未确认会话是否失效。"
            latest = store.account(account_id)
            if latest["credentials_version"] != version or not latest["enabled"]:
                raise HTTPException(409, "账号授权已变化，旧会话检查结果已丢弃")
            if not isinstance(result, dict) or type(result.get("authenticated")) is not bool:
                return JSONResponse({"authenticated": None, "status": "unknown", "message": message}, 502)
            alive = result["authenticated"]
            return {"authenticated": alive, "status": "authenticated" if alive else "expired",
                    "message": f"{service}官方确认当前网页登录有效。" if alive else
                               f"{service}官方明确返回当前网页登录未认证，请重新扫码授权。"}
        finally:
            query_gate.release()

    @app.post("/api/parcels/{parcel_id}/trace")
    def refresh_trace(parcel_id: str):
        parcels = store.parcels()
        parcel = next((p for p in parcels if p["id"] == parcel_id), None)
        if parcel is None:
            raise HTTPException(404, "包裹不存在")
        pdd_source = pdd_trace_source(parcel)
        if pdd_source is not None:
            return query_pdd_trace(parcel, pdd_source)
        context = trace_context(parcel, parcels=parcels)
        if context is None:
            return {"parcel": trace_availability(parcel), "cached": True, "warnings": [],
                    "message": "当前没有可用的已授权补查账号或明确完整运单，已保留平台返回的轨迹。"}
        source, supplemental = context["source"], context["supplemental"]
        account_id, source_id = context["account_id"], source["source_id"]
        cached = (store.supplemental_trace_cache(parcel_id) if supplemental
                  else store.trace_cache(account_id, source_id))
        if cached and parcel_event_timestamp(cached["fetched_at"]) > time.time() - 3600:
            return {"parcel": trace_availability(parcel), "cached": True, "warnings": [],
                    "message": "已使用一小时内补查的运输轨迹；仅展示平台实际返回的节点。"}
        account = store.account(account_id, secret=True)
        provider = providers.get("cainiao")
        if not account["enabled"] or not account["credentials"] or not hasattr(provider, "query_trace"):
            raise HTTPException(400, "菜鸟账号未连接，已保留现有轨迹")
        if account["status"] in ("auth", "auth_expired", "verification", "verification_required"):
            raise HTTPException(409, "菜鸟账号需要重新授权或完成安全验证，暂不重复请求")
        version = account["credentials_version"]
        job = {"pending": False}
        with sync_jobs_lock:
            if account_id in sync_jobs:
                raise HTTPException(409, "该账号正在查询，请稍后补查完整轨迹")
            if time.time() - trace_last_query.get(account_id, 0) < 10:
                raise HTTPException(429, "请稍等十秒再补查另一件包裹")
            sync_jobs[account_id] = job
            trace_last_query[account_id] = time.time()
        try:
            with query_gate:
                current_account = store.account(account_id)
                if (current_account["credentials_version"] != version or not current_account["enabled"]
                        or sync_policy.info(current_account)["auto_paused"]):
                    raise HTTPException(409, "账号授权已变化，请刷新后重试")
                result = provider.query_trace(account["credentials"], parcel["tracking_number"])
            has_trace = bool(result.get("complete") and result.get("events"))
            if has_trace:
                saved = (store.save_supplemental_trace(
                    parcel_id, parcel["tracking_number"], parcel["carrier"],
                    source["account_id"], source_id, account_id, result["events"], version)
                    if supplemental else store.save_trace(account_id, source_id, result["events"], version))
                if not saved:
                    raise HTTPException(409, "账号授权或包裹已变化，请刷新后重试")
            if result.get("credentials"):
                store.write("UPDATE accounts SET credentials=? WHERE id=? AND credentials_version=?",
                            (store.encode(result["credentials"]), account_id, version))
            mobile_export.request()
            current = next((p for p in store.parcels() if p["id"] == parcel_id), parcel)
            return {"parcel": trace_availability(current), "cached": False, "warnings": result.get("warnings", []),
                    "message": "已补查并合并平台返回的运输轨迹。" if has_trace else "平台暂未返回有效运输轨迹，原有记录已保留。"}
        except ProviderError as exc:
            if exc.kind in ("auth", "auth_expired", "verification", "verification_required"):
                if store.failure(account_id, exc.kind, exc.message, expected_version=version):
                    sync_policy.failure(account_id, version, exc.kind)
                mobile_export.request()
            raise
        finally:
            with sync_jobs_lock:
                pending = job["pending"]
                if sync_jobs.get(account_id) is job:
                    sync_jobs.pop(account_id, None)
            if pending:
                threading.Thread(target=sync_one, args=(account_id,), daemon=True).start()

    @app.get("/api/place-aliases")
    def get_place_aliases():
        groups = store.place_aliases()
        return {"groups": groups, "places": place_catalog(store.parcels(), groups)}

    def require_place_management(request):
        if not trusted_lan(request):
            raise HTTPException(403, "请连接家庭 Wi-Fi 整理取件地点")

    class PlaceAliasInput(BaseModel):
        model_config = {"extra": "forbid"}
        display_name: str = Field(min_length=1, max_length=120)
        aliases: list[str] = Field(min_length=1, max_length=30)

    @app.post("/api/place-aliases")
    def create_place_alias(body: PlaceAliasInput, request: Request):
        require_place_management(request)
        group = store.save_place_alias(body.model_dump())
        mobile_export.request()
        return {"ok": True, "group": group}

    @app.patch("/api/place-aliases/{group_id}")
    def update_place_alias(group_id: str, body: PlaceAliasInput, request: Request):
        require_place_management(request)
        group = store.save_place_alias(body.model_dump(), group_id)
        if group is None:
            raise HTTPException(404, "地点设置不存在")
        mobile_export.request()
        return {"ok": True, "group": group}

    @app.delete("/api/place-aliases/{group_id}")
    def delete_place_alias(group_id: str, request: Request):
        require_place_management(request)
        if not store.delete_place_alias(group_id):
            raise HTTPException(404, "地点设置不存在")
        mobile_export.request()
        return {"ok": True}

    class ManualPickupInput(BaseModel):
        model_config = {"extra": "forbid"}
        code: str = Field(min_length=1, max_length=40)
        location: str = Field(min_length=1, max_length=120)
        phone_id: str = Field(default="", max_length=80)
        title: str = Field(default="", max_length=100)

    @app.post("/api/manual-pickups")
    def add_manual_pickup(body: ManualPickupInput):
        try:
            parcel_id, created = store.add_manual_pickup(**body.model_dump())
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        if created:
            mobile_export.request()
        return {"ok": True, "id": parcel_id, "created": created}

    class CollectionInput(BaseModel):
        collected: bool

    @app.patch("/api/parcels/{parcel_id}")
    def mark_collected(parcel_id: str, body: CollectionInput):
        try:
            saved = store.set_collected(parcel_id, body.collected)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        if not saved:
            raise HTTPException(404, "包裹不存在")
        mobile_export.request()
        return {"ok": True}

    class PhoneInput(BaseModel):
        owner: str = Field(min_length=1, max_length=50)
        phone: str = Field(pattern=r"^1\d{10}$")
        note: str = Field(default="", max_length=200)

    class PhoneOrderInput(BaseModel):
        model_config = {"extra": "forbid"}
        mode: Literal["manual", "name_asc", "phone_asc", "pending_desc"]
        revision: int = Field(strict=True, ge=0, le=9007199254740990)
        phone_ids: list[str] | None = Field(default=None, max_length=200)

    @app.get("/api/phones/order")
    def get_phone_order():
        return {"ok": True, **store.family_order()}

    @app.put("/api/phones/order")
    def save_phone_order(body: PhoneOrderInput):
        try:
            store.save_phone_sorting(body.mode, body.revision, body.phone_ids)
        except PhoneOrderConflict as error:
            return JSONResponse({"detail": str(error), **store.family_order()}, status_code=409)
        except PhoneOrderError as error:
            raise HTTPException(400, str(error))
        mobile_export.request()
        return {"ok": True, **store.family_order()}

    @app.post("/api/phones")
    def add_phone(body: PhoneInput):
        if len(store.query("SELECT id FROM phones")) >= 50:
            raise HTTPException(400, "当前最多管理 50 个号码")
        store.write("INSERT INTO phones(id,owner,phone,note) VALUES(?,?,?,?) ON CONFLICT(phone) DO UPDATE SET owner=excluded.owner,note=excluded.note", (secrets.token_hex(8), body.owner, body.phone, body.note))
        mobile_export.request()
        return {"ok": True}

    class PhoneEditInput(BaseModel):
        model_config = {"extra": "forbid"}
        owner: str = Field(min_length=1, max_length=50)
        note: str = Field(default="", max_length=200)

    @app.patch("/api/phones/{phone_id}")
    def edit_phone(phone_id: str, body: PhoneEditInput):
        selected_phone(phone_id)
        if not body.owner.strip():
            raise HTTPException(400, "家人称呼不能为空")
        store.write("UPDATE phones SET owner=?,note=? WHERE id=?", (body.owner.strip(), body.note.strip(), phone_id))
        mobile_export.request()
        return {"ok": True}

    @app.post("/api/phones/import")
    async def import_phones(request: Request):
        def invalid(message, row_errors=None):
            return JSONResponse({"ok": False, "detail": message, "row_errors": row_errors or [
                {"row": 0, "field": "rows", "message": message}
            ]}, status_code=400)
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return invalid("请提供有效 JSON，格式为 rows 号码列表。")
        if not isinstance(body, dict) or not isinstance(body.get("rows"), list):
            return invalid("rows 必须是号码列表。")
        if not 1 <= len(body["rows"]) <= 100:
            return invalid("每次请导入 1 至 100 行号码。")
        try:
            result = await asyncio.to_thread(store.import_phones, body["rows"])
        except Exception:
            # Never reflect row values, exception text, credentials or SQL.
            return invalid("号码导入未完成，请检查格式后重试；原有号码已保留。")
        if not isinstance(result, dict) or result.get("ok") is not True or result.get("row_errors"):
            errors = result.get("row_errors") if isinstance(result, dict) else None
            safe_errors = []
            if isinstance(errors, list):
                for error in errors[:101]:
                    if not isinstance(error, dict):
                        continue
                    row, field, message = error.get("row"), error.get("field"), error.get("message")
                    safe_errors.append({
                        "row": row if isinstance(row, int) and not isinstance(row, bool) and 0 <= row <= 100 else 0,
                        "field": field if field in ("rows", "row", "owner", "phone", "note") else "rows",
                        "message": message[:200] if isinstance(message, str) else "该行格式需要核对。",
                    })
            return invalid("导入未完成，请检查行错误；本批号码未写入。", safe_errors)
        counts = {key: result.get(key, 0) for key in ("created", "updated", "unchanged", "duplicates")}
        if any(not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100 for value in counts.values()):
            return invalid("号码导入结果需要核对，请刷新号码簿后检查。")
        mobile_export.request()
        return {"ok": True, **counts, "row_errors": []}

    @app.get("/api/activity")
    def activity():
        return store.query("SELECT l.*,a.label FROM activity l LEFT JOIN accounts a ON a.id=l.account_id ORDER BY l.id DESC LIMIT 150")

    @app.get("/api/settings")
    def settings(request: Request):
        report_status = mobile_export.status()
        view_url = mobile_view_url
        private_config = store.root / "mobile-client.json"
        if private_config.is_file():
            try:
                view_url = _mobile_view_url(json.loads(private_config.read_text(encoding="utf-8")).get("remote_url", ""))
            except (OSError, ValueError, TypeError, AttributeError):
                view_url = ""
        return {"access_code": store.access_code, "interval": interval, "version": VERSION,
                "mode": "平台联网查询", "data_dir": str(store.root), "public_url": public_url,
                "mobile_view_url": view_url, "mobile_report_enabled": mobile_export.enabled,
                "mobile_report": report_status["last_generated"],
                "mobile_report_error": report_status["last_error_kind"],
                "access_mode": "trusted_lan" if trusted_lan(request) else "session",
                "lan_auto_login_enabled": bool(lan_networks and lan_hosts)}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    return app


app = create_app()
