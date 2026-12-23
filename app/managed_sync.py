"""Explicit PDD query scopes: independent scheduling and versioned commits.

No feature is enabled here. Existing accounts without a configured revision
continue through the original main/provider path. This controller owns no
credentials, browser context, additional query thread or upstream mutation.
"""
from dataclasses import dataclass
import threading
import httpx

from .providers.base import ProviderError, SyncResult
from .source_scopes import ASSISTANT_SCOPES, SOURCE_SCOPES
from .sync_policy import SyncPolicy


_ACCOUNT_ERRORS = frozenset({"auth", "auth_expired", "authentication", "verification",
    "verification_required", "rate_limit", "rate_limited"})


@dataclass(frozen=True)
class ManagedOutcome:
    outcome: str = "skipped"
    changed: bool = False
    stale: bool = False


class ManagedScopeQueries:
    def __init__(self, store, account_policy, *, interval=900):
        self.store = store
        self.account_policy = account_policy
        self.interval = interval
        self._lock = threading.RLock()
        # At most one policy per configured account, replaced on credentials
        # or configuration revision changes. No unbounded revision namespace.
        self._policies = {}

    @staticmethod
    def managed(account):
        revision = account.get("source_scope_revision")
        return type(revision) is int and revision > 0

    def _policy(self, account):
        generation = (account["credentials_version"], account["source_scope_revision"])
        with self._lock:
            value = self._policies.get(account["id"])
            if value is None or value[0] != generation:
                value = (generation, SyncPolicy(base_interval=self.interval))
                self._policies[account["id"]] = value
            return value[1]

    @staticmethod
    def _scope_snapshot(account, source):
        snapshot = {"id": account["id"] + "|" + (source["source_scope"] or "shopping"),
            "provider": account["provider"], "credentials_version": account["credentials_version"],
            "has_credentials": account.get("has_credentials", bool(account.get("credentials"))),
            "enabled": bool(account["enabled"] and source["enabled"]), "status": source["status"],
            "last_attempt": source["last_attempt"], "last_success": source["last_success"]}
        if snapshot["status"] == "not_queried":
            # DB clocks remain historical; a new auth/configuration must not
            # wait behind a previous generation's ordinary polling interval.
            snapshot.update(status="connected", last_attempt=None, last_success=None)
        return snapshot

    def due(self, account, *, manual=False, respect_backoff=False):
        if not self.managed(account) or account.get("provider") != "pdd":
            return ()
        # Both assistant scopes share a browser read. Count each attempt
        # against the account clock, including partial or whole-RPC errors.
        if not self.account_policy.should_run(account, manual=manual, respect_backoff=respect_backoff):
            return ()
        policy = self._policy(account)
        sources = account.get("source_scopes")
        if not isinstance(sources, list):
            return ()
        due = []
        for source in sources:
            if not isinstance(source, dict) or source.get("source_scope") not in SOURCE_SCOPES:
                continue
            snapshot = self._scope_snapshot(account, source)
            if policy.should_run(snapshot, manual=manual, respect_backoff=respect_backoff):
                due.append(source["source_scope"])
        priority = {"assistant_pickup": 0, "assistant_receive": 1, "": 2}
        return tuple(sorted(set(due), key=priority.__getitem__))

    def global_failure(self, account_id, version, revision, kind, message):
        """A delayed scope request cannot fail another configuration/auth.

        Keep the account revision SELECT and existing account failure write in
        one write transaction, including when invoked inside a caller's outer
        transaction. No assistant response can update authorization material.
        """
        with self.store.lock, self.store._scope_atomic():
            current = self.store.db.execute("""SELECT enabled,provider,credentials_version,source_scope_revision
              FROM accounts WHERE id=?""", (account_id,)).fetchone()
            if (current is None or not current["enabled"] or current["provider"] != "pdd"
                    or type(version) is not int or type(revision) is not int or revision < 0
                    or current["credentials_version"] != version or current["source_scope_revision"] != revision):
                return False
            return self.store.failure(account_id, kind, message, expected_version=version)

    def run(self, account, provider, scopes):
        if not self.managed(account) or not scopes:
            return ManagedOutcome()
        version, revision = account["credentials_version"], account["source_scope_revision"]
        if any(scope not in SOURCE_SCOPES for scope in scopes) or len(set(scopes)) != len(scopes):
            raise ProviderError("schema", "查询范围配置无法确认，已保留上次结果。")
        # Validate the entire provider contract before any source commit. A
        # valid result for one module is separate from a controlled error in
        # another module; authentication/rate errors remain account wide.
        assistant = tuple(scope for scope in scopes if scope in ASSISTANT_SCOPES)
        results, errors = {}, {}
        if assistant:
            method = getattr(provider, "sync_assistant", None)
            if not callable(method):
                raise ProviderError("unavailable", "当前浏览器服务尚未支持亲友快递查询，已保留上次结果。")
            response = method(account["credentials"], scopes=assistant)
            received, failed = getattr(response, "results", None), getattr(response, "errors", None)
            if (not isinstance(received, dict) or not isinstance(failed, dict)
                    or set(received) & set(failed) or set(received) | set(failed) != set(assistant)):
                raise ProviderError("schema", "平台查询范围响应无法确认，已保留上次结果。")
            for scope, result in received.items():
                if (not isinstance(result, SyncResult) or result.source_scope != scope
                        or result.credentials is not None or result.account_identity is not None
                        or type(result.complete) is not bool):
                    raise ProviderError("schema", "平台查询范围响应无法确认，已保留上次结果。")
            for error in failed.values():
                if not isinstance(error, ProviderError):
                    raise ProviderError("schema", "平台查询范围错误无法确认，已保留上次结果。")
                if error.kind in _ACCOUNT_ERRORS:
                    raise error
            results.update(received)
            errors.update(failed)
        if "" in scopes:
            # An explicitly re-enabled shopping range is a scope-aware mode
            # rollback, never an implicit fallback from a failed assistant.
            try:
                result = provider.sync(account["credentials"])
                if not isinstance(result, SyncResult) or result.source_scope != "":
                    raise ProviderError("schema", "购物查询响应无法确认，已保留上次结果。")
                results[""] = result
            except ProviderError as error:
                if error.kind in _ACCOUNT_ERRORS:
                    raise
                errors[""] = error
            except (httpx.HTTPError, OSError):
                errors[""] = ProviderError("network_error", "购物查询连接失败，已保留该范围上次结果。")
            except Exception:
                errors[""] = ProviderError("schema", "购物查询响应无法确认，已保留该范围上次结果。")
        changed = stale = failed = False
        policy = self._policy(account)
        by_scope = {row["source_scope"]: row for row in account["source_scopes"]}
        for scope in scopes:
            source = self._scope_snapshot(account, by_scope[scope])
            error = errors.get(scope)
            if error is None:
                try:
                    applied = self.store.success(account["id"], results[scope], expected_version=version,
                        expected_scope_revision=revision)
                except (ValueError, TypeError):
                    error = ProviderError("schema", "该范围包裹标识或结构无法确认，已保留上次结果。")
            if error is not None:
                applied = self.store.scope_failure(account["id"], scope, error.kind, error.message,
                    expected_version=version, expected_scope_revision=revision)
                failed = True
            if not applied:
                stale = True
                continue
            changed = True
            if error is not None:
                policy.failure(source["id"], version, error.kind)
            else:
                policy.success(source["id"], version)
        if changed:
            self.account_policy.success(account["id"], version)
        return ManagedOutcome("failed" if failed and changed else "succeeded" if changed else "skipped", changed, stale)
