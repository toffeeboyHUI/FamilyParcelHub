"""On-demand Cainiao traces: entirely synthetic responses and credentials."""
import copy
import hashlib
import json

import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.cainiao import ALL_TRACE, PID_TRACE, CainiaoProvider


TRACKING = "SYNTHETIC-TRACE-001"
CREDS = {"cookies": {"cookie2": "SYNTHETIC_SESSION", "_m_h5_tk": "synthetic_9999999999999"},
         "local_metadata": {"synthetic": True}}


def ok(data, headers=None):
    return httpx.Response(200, json={"ret": ["SUCCESS::调用成功"], "data": data}, headers=headers)


def trace_provider(handler):
    return CainiaoProvider(transport=httpx.MockTransport(handler), now=lambda: 1000.0, sleep=lambda _: None)


def node(**values):
    return {"ocurrTimeStr": "2026-10-22 12:00:00", "standerdDesc": "合成运输节点", **values}


def test_pid_query_is_one_fixed_read_only_request_with_normalized_events_and_no_extra_fields():
    calls = []
    original = copy.deepcopy(CREDS)

    def handler(request):
        calls.append(request)
        assert request.method == "GET" and request.url.host == "h5api.m.taobao.com"
        assert request.url.params["api"] == PID_TRACE
        assert json.loads(request.url.params["data"]) == {"mailNo": TRACKING}
        return ok({"result": [{"mailNo": TRACKING, "detailList": [
            node(secret="SYNTHETIC_RAW_BODY"), node(),
            {"occurTimeStr": "2026-10-21 10:00:00", "statusDesc": "合成揽收节点"},
        ], "phone": "SYNTHETIC_PRIVATE_PHONE", "address": "SYNTHETIC_PRIVATE_ADDRESS"}]})

    result = trace_provider(handler).query_trace(CREDS, TRACKING)
    assert len(calls) == 1 and CREDS == original
    assert result["events"] == [
        {"time": "2026-10-22 12:00:00", "text": "合成运输节点"},
        {"time": "2026-10-21 10:00:00", "text": "合成揽收节点"},
    ]
    assert result["complete"] is True and result["warnings"] == []
    assert result["credentials"]["local_metadata"] == {"synthetic": True}
    assert set(result) == {"events", "credentials", "complete", "warnings"}
    public = json.dumps({k: v for k, v in result.items() if k != "credentials"})
    assert "SYNTHETIC_" not in public


@pytest.mark.parametrize("time_key,text_key", [
    ("time", "standerdDesc"), ("timeStr", "standardDesc"), ("ocurrTimeStr", "statusDesc"),
    ("occurTimeStr", "desc"), ("gmtCreate", "content"), ("statusTime", "action"),
])
def test_verified_trace_time_and_description_field_variants(time_key, text_key):
    def handler(request):
        return ok({"result": [{"mailNo": TRACKING.lower(), "traceList": [
            {time_key: "2026-10-22 10:00:00", text_key: "合成运输轨迹"}
        ]}]})
    result = trace_provider(handler).query_trace(CREDS, TRACKING)
    assert result["events"] == [{"time": "2026-10-22 10:00:00", "text": "合成运输轨迹"}]


def test_order_code_is_only_sent_when_explicitly_provided():
    def handler(request):
        assert json.loads(request.url.params["data"]) == {"mailNo": TRACKING, "orderCode": "SYNTHETIC-ORDER-CODE"}
        return ok({"detailList": [node()]})
    assert trace_provider(handler).query_trace(CREDS, TRACKING, "SYNTHETIC-ORDER-CODE")["complete"]


def test_unavailable_pid_falls_back_once_to_verified_trace_flags_without_company_or_order_guessing():
    calls = []

    def handler(request):
        api = request.url.params["api"]
        calls.append(api)
        if api == PID_TRACE:
            return httpx.Response(200, json={"ret": ["FAIL_SYS_API_NOT_FOUNDED::合成测试"]})
        assert api == ALL_TRACE
        data = json.loads(request.url.params["data"])
        assert data["mailNo"] == TRACKING and data["actor"] == "RECEIVER"
        assert "orderCode" not in data and "cpCode" not in data
        assert set(data) == {"mailNo", "actor", "isShowAllDetail", "isShowExceptionDetail", "isShowExpressMan",
                             "isShowConsignDetail", "isShowDeliveryProgress", "isShowStationProxyOrder",
                             "isShowServiceProvider", "isStandard", "isUnique", "ignoreInvalidNode"}
        assert all(value is True for key, value in data.items() if key not in {"mailNo", "actor"})
        return ok({"mailNo": TRACKING, "transitList": [node()]})

    result = trace_provider(handler).query_trace(CREDS, TRACKING)
    assert calls == [PID_TRACE, ALL_TRACE]
    assert result["complete"] is True and result["warnings"]


@pytest.mark.parametrize("ret,kind", [
    ("FAIL_SYS_SESSION_EXPIRED::合成错误", "auth_expired"),
    ("FAIL_SYS_TRAFFIC_LIMIT::合成错误", "rate_limited"),
    ("FAIL_SYS_ILLEGAL_ACCESS::合成错误", "verification_required"),
])
def test_auth_verification_and_limits_do_not_trigger_a_fallback_or_successful_empty(ret, kind):
    calls = []

    def handler(request):
        calls.append(request.url.params["api"])
        return httpx.Response(200, json={"ret": [ret], "data": {"result": []}})

    with pytest.raises(ProviderError) as caught:
        trace_provider(handler).query_trace(CREDS, TRACKING)
    assert caught.value.kind == kind and calls == [PID_TRACE]
    assert "SYNTHETIC" not in caught.value.message


@pytest.mark.parametrize("mode,kind", [("timeout", "network_error"), ("html", "verification_required"),
                                       ("403", "verification_required"), ("429", "rate_limited")])
def test_network_http_and_verification_failures_preserve_error_classification(mode, kind):
    calls = []

    def handler(request):
        calls.append(request.url.params["api"])
        if mode == "timeout":
            raise httpx.ConnectTimeout("SYNTHETIC_PRIVATE_URL", request=request)
        if mode == "html":
            return httpx.Response(200, text="<html>SYNTHETIC_PRIVATE_VERIFY</html>")
        return httpx.Response(int(mode))

    with pytest.raises(ProviderError) as caught:
        trace_provider(handler).query_trace(CREDS, TRACKING)
    assert caught.value.kind == kind and calls == [PID_TRACE]
    assert "SYNTHETIC" not in caught.value.message


@pytest.mark.parametrize("data", [
    {}, {"result": None}, {"result": {}}, {"result": [None]},
    {"result": [{}, {}]}, {"result": [{"detailList": None}]},
    {"detailList": {}}, {"detailList": [None]},
    {"detailList": [{"time": "2026-10-22"}]},
    {"detailList": [{"desc": "合成描述"}]},
    {"detailList": [{"time": True, "desc": "合成描述"}]},
    {"detailList": [{"time": "2026-10-22", "desc": 7}]},
    {"mailNo": {"unsafe": "SYNTHETIC-RAW"}, "detailList": [node()]},
    {"mailNo": "SYNTHETIC-DIFFERENT-TRACKING", "detailList": [node()]},
    {"detailList": [node()] * 2001},
    {"detailList": [node(standerdDesc="测" * 4001)]},
])
def test_successful_but_malformed_trace_never_becomes_empty_or_partial_success(data):
    calls = []

    def handler(request):
        calls.append(request.url.params["api"])
        return ok(data)

    with pytest.raises(ProviderError) as caught:
        trace_provider(handler).query_trace(CREDS, TRACKING)
    assert caught.value.kind == "schema" and calls == [PID_TRACE]


@pytest.mark.parametrize("data", [{"result": []}, {"result": [{"detailList": []}]},
                                  {"traceList": []}, {"transitList": []}])
def test_only_explicit_successful_empty_lists_are_incomplete_with_a_visible_warning(data):
    result = trace_provider(lambda request: ok(data)).query_trace(CREDS, TRACKING)
    assert result["events"] == [] and result["complete"] is False
    assert any("不能据此清空" in warning for warning in result["warnings"])


@pytest.mark.parametrize("data", [{"success": False, "result": []},
                                  {"result": [{"success": False, "detailList": []}]}])
def test_outer_success_does_not_hide_an_explicit_business_failure(data):
    with pytest.raises(ProviderError) as caught:
        trace_provider(lambda request: ok(data)).query_trace(CREDS, TRACKING)
    assert caught.value.kind == "upstream_error"


def test_fallback_failure_is_not_hidden_as_a_successful_empty_result():
    def handler(request):
        return httpx.Response(200, json={"ret": ["FAIL_SYS_API_NOT_FOUNDED::合成错误"]})
    with pytest.raises(ProviderError) as caught:
        trace_provider(handler).query_trace(CREDS, TRACKING)
    assert caught.value.kind == "upstream_error"


def test_refresh_resigns_and_returns_final_cookie_jar_without_resurrecting_deleted_values():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(200, json={"ret": ["FAIL_SYS_TOKEN_EXOIRED::合成令牌刷新"]}, headers={
                "Set-Cookie": "_m_h5_tk=refreshed_9999999999999; Domain=.taobao.com; Path=/"})
        encoded = request.url.params["data"]
        expected = hashlib.md5(f"refreshed&1000000&12574478&{encoded}".encode()).hexdigest()
        assert request.url.params["sign"] == expected
        return ok({"result": [{"detailList": [node()]}]}, headers={
            "Set-Cookie": "cookie2=; Max-Age=0; Domain=.taobao.com; Path=/"})

    result = trace_provider(handler).query_trace(CREDS, TRACKING)
    assert len(calls) == 2 and result["complete"]
    assert "cookie2" not in result["credentials"]["cookies"]
    assert result["credentials"]["cookies"]["_m_h5_tk"].startswith("refreshed_")
    assert not any(cookie["name"] == "cookie2" for cookie in result["credentials"]["cookie_jar"])
    assert result["credentials"]["local_metadata"] == CREDS["local_metadata"]


@pytest.mark.parametrize("tracking,order_code", [("", ""), (None, ""), ("https://evil.invalid", ""),
                                               ("SYNTHETIC\nTRACK", ""), (TRACKING, None),
                                               (TRACKING, "SYNTHETIC\nORDER"), (TRACKING, "x" * 257)])
def test_bad_inputs_do_not_send_upstream_requests(tracking, order_code):
    def handler(request):
        raise AssertionError("Invalid inputs must not reach upstream")
    with pytest.raises(ProviderError) as caught:
        trace_provider(handler).query_trace(CREDS, tracking, order_code)
    assert caught.value.kind == "invalid_input"
