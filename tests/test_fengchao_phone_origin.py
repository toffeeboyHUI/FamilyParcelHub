"""Synthetic phone provenance fixtures; no SMS or network requests."""
import httpx
import pytest

from app.providers.fengchao import FengchaoProvider


@pytest.mark.parametrize("fields,expected,origin", [
    ({"clientMobile": "19900000001"}, "19900000001", "recipient"),
    ({"pickerPhone": "19900000002"}, "19900000002", "recipient"),
    ({"clientMobile": "  ", "pickerPhone": "19900000002"}, "19900000002", "recipient"),
    ({"clientMobile": "199****0001"}, "199****0001", "recipient"),
    ({}, "19900000000", "account"),
    ({"clientMobile": None, "pickerPhone": " "}, "19900000000", "account"),
])
def test_reported_phone_is_distinct_from_login_fallback(fields, expected, origin):
    def deny_network(request):
        raise AssertionError("synthetic parsing cannot use network")
    with httpx.Client(transport=httpx.MockTransport(deny_network)) as client:
        provider = FengchaoProvider(client)
        result = provider._parcel({"expressId": "SYNTHETIC001", **fields}, collected=False,
                                  credentials={"phone": "19900000000"})
    assert result.phone == expected
    assert result.phone_origin == origin
