from dataclasses import dataclass, field
from http.cookiejar import Cookie, DefaultCookiePolicy
import re
from typing import Any

import httpx


class ProviderError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class Parcel:
    source_id: str
    tracking_number: str = ""
    carrier: str = ""
    status: str = "unknown"  # pending, in_transit, collected, exception, unknown
    owner: str = ""
    phone: str = ""
    title: str = ""
    pickup_code: str = ""
    location: str = ""
    updated_at: str = ""
    collected_at: str = ""
    status_raw: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    record_kind: str = "parcel"  # parcel or order; an order is not pickup evidence.
    order_id: str = ""  # Explicit parent order for JD packages, never a waybill.
    order_events: list[dict[str, Any]] = field(default_factory=list)
    # Optional provenance for adapters whose display phone may fall back to
    # the login account. Only a reported recipient phone proves attribution.
    phone_origin: str = ""
    # Controlled native recipient-pickup flag, never inferred from an order
    # completion or a query timestamp. No pickup date is fabricated for it.
    completion_basis: str = ""
    thumbnail_url: str = ""  # Optional trusted product CDN artwork; never identity/status evidence.


@dataclass
class SyncResult:
    parcels: list[Parcel]
    credentials: dict[str, Any] | None = None
    complete: bool = True
    warnings: list[str] = field(default_factory=list)
    account_identity: dict[str, Any] | None = None
    # Empty scope retains the legacy provider contract. Nonempty PDD scopes
    # require explicit account configuration and an independently checked CAS.
    # A single result contains exactly one scope; Parcel/asdict stay unchanged.
    source_scope: str = ""
    # Explicit inventory observation permission, never inferred from a scope
    # name or an upstream numeric status. No Parcel/public payload field added.
    current_inventory_source_ids: tuple[str, ...] = ()


def snapshot_web_cookies(cookies, allowed_host):
    """Keep server-issued scope and lifetime when encrypting a web session."""
    return [{"name": cookie.name, "value": cookie.value,
             "domain": cookie.domain, "path": cookie.path,
             "domain_specified": cookie.domain_specified, "secure": cookie.secure,
             "expires": cookie.expires}
            for cookie in cookies.jar
            if allowed_host(cookie.domain.lstrip(".")) and not cookie.is_expired()]


def load_web_cookies(records, allowed_host):
    cookies = httpx.Cookies()
    for record in records:
        if not isinstance(record, dict):
            continue
        name, value, domain = (record.get(key) for key in ("name", "value", "domain"))
        path = record.get("path", "/")
        expires = record.get("expires")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", name)
                or not isinstance(value, str) or not value or re.search(r"[\x00-\x20\x7f;]", value)
                or not isinstance(domain, str) or not allowed_host(domain.lstrip("."))
                or not isinstance(path, str) or not path.startswith("/") or re.search(r"[\x00-\x20\x7f]", path)
                or expires is not None and type(expires) is not int):
            continue
        scoped = record.get("domain_specified", domain.startswith(".")) is True
        cookie = Cookie(version=0, name=name, value=value, port=None, port_specified=False,
                        domain=domain, domain_specified=scoped, domain_initial_dot=domain.startswith("."),
                        path=path, path_specified=True, secure=record.get("secure", True) is True,
                        expires=expires, discard=expires is None, comment=None, comment_url=None, rest={})
        if not cookie.is_expired():
            cookies.jar.set_cookie(cookie)
    return cookies


def keep_web_cookie_scope(client):
    # HTTPX copies the jar when preparing a request. Rebuild the header with
    # our strict host-only policy so a subdomain cannot inherit such a cookie.
    client.cookies.jar.set_policy(DefaultCookiePolicy(strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain))

    def apply(request):
        request.headers.pop("cookie", None)
        client.cookies.set_cookie_header(request)

    client.event_hooks["request"].append(apply)
