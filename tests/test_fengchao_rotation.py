"""Synthetic session-rotation fixtures; no real accounts or network requests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import parse_qs

import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.fengchao import FengchaoProvider


ORIGINAL = "SYNTHETIC_ORIGINAL_SESSION"
FIRST = "SYNTHETIC_ROTATED_FIRST_SESSION"
SECOND = "SYNTHETIC_ROTATED_SECOND_SESSION"


def credentials(token=ORIGINAL, device="synthetic-owned-device"):
    return {"authorization": token, "device_id": device, "user_id": "SYNTHETIC_USER"}


def pending():
    return {"success": True, "data": {"cabinets": [], "total": 0}}


def history(rows=None, total=0):
    return {"success": True, "data": {"data": rows or [], "total": total}}


def test_each_successful_response_rotates_only_following_requests_and_returns_final_session():
    original = credentials()
    seen = []

    def handler(request):
        seen.append(request.headers["Authorization"])
        assert "synthetic-owned-device" in request.headers["User-Agent"]
        if request.method == "GET":
            return httpx.Response(200, json=pending(), headers={"authorization": FIRST})
        page = int(parse_qs(request.content.decode())["pageNo"][0])
        if page == 1:
            return httpx.Response(200, json=history([{"expressId": "SYNTHETIC_PARCEL_1"}], 2),
                                  headers={"Authorization": SECOND})
        return httpx.Response(200, json=history([{"expressId": "SYNTHETIC_PARCEL_2"}], 2))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = FengchaoProvider(client, page_size=1).sync(original)
    assert seen == [ORIGINAL, FIRST, SECOND]
    assert result.complete and result.credentials == {**original, "authorization": SECOND}
    assert original == credentials()  # Never modify the caller's old version in place.


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": ""}, {"Authorization": "null"}, {"Authorization": "undefined"},
    {"Authorization": "Bearer"}, {"Authorization": "Basic SYNTHETIC_UNTRUSTED"},
    {"Authorization": "SYNTHETIC_BAD TOKEN"}, {"Authorization": "SYNTHETIC_TOKEN,OTHER"},
    {"Authorization": "SYNTHETIC_" + "A" * 8192},
    [(b"Authorization", b"SYNTHETIC_BAD\r\nTOKEN")],
    [(b"Authorization", b"\tSYNTHETIC_BAD_TOKEN")],
    [(b"Authorization", b"SYNTHETIC_BAD\x00TOKEN")],
    [(b"Authorization", b"SYNTHETIC_BAD\xffTOKEN")],
    [("Authorization", FIRST), ("authorization", SECOND)],
])
def test_missing_or_malformed_response_authorization_keeps_original_session(headers):
    seen = []

    def handler(request):
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json=pending() if request.method == "GET" else history(), headers=headers)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = FengchaoProvider(client).sync(credentials())
    assert result.complete and result.credentials["authorization"] == ORIGINAL
    assert seen == [ORIGINAL, ORIGINAL]


@pytest.mark.parametrize("header", [FIRST, "Bearer SYNTHETIC_TOKEN.with-punctuation_~+/=="])
def test_single_opaque_or_bearer_token68_header_is_accepted(header):
    response = httpx.Response(200, headers={"Authorization": header})
    assert FengchaoProvider._rotated_authorization(response) == header


@pytest.mark.parametrize("status,kind", [(401, "auth_expired"), (403, "upstream_error"), (429, "rate_limited"), (500, "upstream_error")])
def test_non200_cannot_replace_authorization_or_silently_clear_it(status, kind):
    original = credentials()
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
            status, json={"success": False}, headers={"Authorization": FIRST}))) as client:
        with pytest.raises(ProviderError) as raised:
            FengchaoProvider(client).sync(original)
    assert raised.value.kind == kind and not hasattr(raised.value, "credentials_update")
    assert original == credentials()


@pytest.mark.parametrize("failure", ["network", "os", "auth", "schema", "bad_json"])
def test_rotation_is_available_for_cas_even_when_later_history_fails(failure):
    original = credentials()
    calls = []

    def handler(request):
        calls.append(request.headers["Authorization"])
        if request.method == "GET":
            return httpx.Response(200, json=pending(), headers={"Authorization": FIRST})
        if failure == "network":
            raise httpx.ReadTimeout("SYNTHETIC_PRIVATE_NETWORK_DETAIL")
        if failure == "os":
            raise OSError("SYNTHETIC_PRIVATE_OS_DETAIL")
        if failure == "auth":
            return httpx.Response(401, json={"success": False}, headers={"Authorization": SECOND})
        if failure == "bad_json":
            return httpx.Response(200, content=b"SYNTHETIC_PRIVATE_NOT_JSON", headers={"Authorization": SECOND})
        return httpx.Response(200, json={"success": True, "data": {}}, headers={"Authorization": SECOND})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderError) as raised:
            FengchaoProvider(client).sync(original)
    error = raised.value
    assert calls == [ORIGINAL, FIRST]
    assert error.kind == ("network_error" if failure in {"network", "os"} else "auth_expired" if failure == "auth" else "upstream_error")
    expected = SECOND if failure in {"schema", "bad_json"} else FIRST
    assert error.credentials_update == {**original, "authorization": expected}
    assert original == credentials()
    assert all(secret not in str(error) + repr(error) for secret in (ORIGINAL, FIRST, SECOND, "SYNTHETIC_PRIVATE"))


def test_incomplete_pagination_still_returns_candidate_without_claiming_complete():
    def handler(request):
        return httpx.Response(200, json=pending() if request.method == "GET" else history([], 1),
                              headers={"Authorization": FIRST})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = FengchaoProvider(client).sync(credentials())
    assert result.complete is False and result.credentials["authorization"] == FIRST
    assert result.warnings


def test_concurrent_accounts_never_share_candidate_tokens_or_change_device_ids():
    meet = Barrier(2)
    originals = {"SYNTHETIC_ACCOUNT_A": "SYNTHETIC_NEW_A", "SYNTHETIC_ACCOUNT_B": "SYNTHETIC_NEW_B"}

    def handler(request):
        token = request.headers["Authorization"]
        if request.method == "GET":
            assert token in originals
            assert "device-" + token in request.headers["User-Agent"]
            meet.wait(timeout=5)
            return httpx.Response(200, json=pending(), headers={"Authorization": originals[token]})
        assert token in originals.values()
        owner = next(old for old, new in originals.items() if new == token)
        assert "device-" + owner in request.headers["User-Agent"]
        return httpx.Response(200, json=history())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = FengchaoProvider(client)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda token: provider.sync(credentials(token, "device-" + token)), originals))
    assert [result.credentials["authorization"] for result in results] == list(originals.values())
    assert [result.credentials["device_id"] for result in results] == ["device-" + token for token in originals]


@pytest.mark.parametrize("device", [None, "", "\r\nSYNTHETIC_BAD_DEVICE"])
def test_missing_or_invalid_owned_device_never_fabricates_replacement_or_queries(device):
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail("Must not invent a new verification device"))) as client:
        with pytest.raises(ProviderError) as raised:
            FengchaoProvider(client).sync(credentials(device=device))
    assert raised.value.kind == "auth_expired" and not hasattr(raised.value, "credentials_update")
