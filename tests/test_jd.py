"""Synthetic fixtures only. No real customer accounts, phone or order data."""

import json
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.jd import JdProvider


CREDENTIALS = {"cookie": "pt_key=SYNTHETIC_NOT_A_TOKEN; pt_pin=SYNTHETIC_ACCOUNT", "owner": "合成测试家庭成员"}


def order(number="SYNTHETIC_ORDER_A", status="待收货"):
    return {
        "orderId": number,
        "orderType": "18",
        "stateInfo": {"stateName": status, "stateCode": "15"},
        "progressInfo": {"content": "合成测试：运输中", "tip": "2026-10-21 10:00:00"},
        "productList": [{"title": "合成测试商品"}],
    }


def detail(text="合成测试：已暂存菜鸟驿站，请凭取件码 A-1-999 领取", carrier="中通快递", tracking="SYNTHETIC_ZTO_0001"):
    return {
        "retcode": 0,
        "carrier": carrier,
        "carriageId": tracking,
        "recvMobile": "SYNTHETIC_VIRTUAL_PHONE",
        "orderWareList": [{"itemName": "合成测试商品"}],
        "dealLogList": [
            {"wlStateDesc": "合成测试：快件已揽收", "createTime": "2026-10-20 08:00:00", "groupType": "0001"},
            {"wlStateDesc": text, "createTime": "2026-10-21 10:00:00", "groupType": "0008"},
        ],
    }


def run(pages, traces=None, *, page_size=10, max_pages=100):
    calls = []
    traces = traces or {}

    def handle(request):
        calls.append(request)
        assert request.method == "GET"
        assert request.url.host == "wq.jd.com"
        assert "SYNTHETIC_NOT_A_TOKEN" in request.headers["cookie"]
        if request.url.path.endswith("orderlist/list"):
            data = pages[int(request.url.params["start_page"]) - 1]
        else:
            data = traces.get(request.url.params["deal_id"], detail())
        if isinstance(data, httpx.Response):
            return data
        return httpx.Response(200, json=data)

    provider = JdProvider(transport=httpx.MockTransport(handle), page_size=page_size, max_pages=max_pages, request_interval=0)
    return provider, calls


def test_buyer_order_survives_virtual_phone_and_other_carrier():
    provider, calls = run([{"retcode": 0, "totalNum": 1, "orderList": [order()]}])
    result = provider.sync(CREDENTIALS)
    parcel = result.parcels[0]
    assert result.complete
    assert parcel.tracking_number == "SYNTHETIC_ZTO_0001"
    assert parcel.tracking_number != "SYNTHETIC_ORDER_A"
    assert parcel.record_kind == "parcel" and parcel.order_id == "SYNTHETIC_ORDER_A"
    assert parcel.carrier == "中通快递"
    assert parcel.phone == "SYNTHETIC_VIRTUAL_PHONE"
    assert parcel.owner == "合成测试家庭成员"
    assert parcel.status == "pending"
    assert parcel.pickup_code == "A-1-999"
    assert calls[0].url.params["order_type"] == "0"
    assert not any("phone" in r.url.params for r in calls)


def test_transport_hint_without_waybill_remains_order_record():
    """A delivery hint does not supply a real shipment identifier."""
    provider, _ = run([{"retcode": 0, "totalNum": 1, "orderList": [order()]}], {
        "SYNTHETIC_ORDER_A": detail(text="合成测试：配送员正在派送", tracking=""),
    })
    result = provider.sync(CREDENTIALS)
    item = result.parcels[0]
    assert item.record_kind == "order" and item.order_id == "SYNTHETIC_ORDER_A"
    assert item.status == "in_transit" and item.events
    assert not item.tracking_number and result.warnings


def test_pagination_counts_all_orders_before_filtering_cancelled():
    provider, calls = run([
        {"retcode": 0, "totalNum": 3, "hasNext": True, "orderList": [order(), order("SYNTHETIC_CANCELLED", "已取消")]},
        {"retcode": 0, "totalNum": 3, "hasNext": False, "orderList": [order("SYNTHETIC_ORDER_B")]},
    ], page_size=2)
    result = provider.sync(CREDENTIALS)
    assert len(result.parcels) == 2
    assert [r.url.params["start_page"] for r in calls if r.url.path.endswith("orderlist/list")] == ["1", "2"]


def test_no_total_reads_until_explicit_success_empty_page():
    provider, calls = run([
        {"retcode": 0, "orderList": [order()]},
        {"retcode": 0, "orderList": []},
    ])
    assert len(provider.sync(CREDENTIALS).parcels) == 1
    assert sum(r.url.path.endswith("orderlist/list") for r in calls) == 2


def test_genuine_empty_account_requires_explicit_success():
    provider, _ = run([{"retcode": 0, "totalNum": 0, "orderList": []}])
    assert provider.sync(CREDENTIALS).parcels == []


@pytest.mark.parametrize("payload, kind", [
    ({"orderList": []}, "schema"),
    ({"retcode": 0, "data": {}}, "schema"),
    ({"retcode": 13, "orderList": []}, "auth"),
    ({"retcode": 0, "msg": "请先登录", "orderList": []}, "auth"),
    ({"retcode": 601, "msg": "h5st signature required"}, "verification"),
    ({"retcode": 0, "orderList": [{"productList": []}]}, "schema"),
])
def test_auth_and_false_empty_are_never_success(payload, kind):
    provider, _ = run([payload])
    with pytest.raises(ProviderError) as exc:
        provider.sync(CREDENTIALS)
    assert exc.value.kind == kind
    assert "SYNTHETIC_NOT_A_TOKEN" not in str(exc.value)


@pytest.mark.parametrize("pages", [
    [{"retcode": 0, "totalNum": 2, "hasNext": False, "orderList": [order()]}],
    [{"retcode": 0, "hasNext": True, "orderList": [order()]}, {"retcode": 0, "hasNext": True, "orderList": [order()]}],
    [{"retcode": 0, "totalNum": 2, "orderList": [order()]}, {"retcode": 0, "totalNum": 2, "orderList": []}],
    [{"retcode": 0, "totalNum": 2, "orderList": [order()]}, {"retcode": 0, "totalNum": 3, "orderList": [order("SYNTHETIC_ORDER_B")]}],
    [{"retcode": 0, "hasNext": True, "orderList": []}],
])
def test_incomplete_pagination_raises(pages):
    provider, _ = run(pages)
    with pytest.raises(ProviderError) as exc:
        provider.sync(CREDENTIALS)
    assert exc.value.kind == "incomplete"


def test_safety_limit_cannot_look_like_complete_snapshot():
    provider, _ = run([{"retcode": 0, "orderList": [order()]}], max_pages=1)
    with pytest.raises(ProviderError, match="分页上限"):
        provider.sync(CREDENTIALS)


@pytest.mark.parametrize("text, expected", [
    ("合成测试：已签收", "collected"),
    ("合成测试：订单完成", "unknown"),
    ("合成测试：已签收，暂存快递柜等待领取", "pending"),
    ("合成测试：收件人已取件", "collected"),
    ("合成测试：快件已取走", "collected"),
    ("合成测试：正在派送", "in_transit"),
    ("合成测试：物流异常，正在退回", "exception"),
])
def test_actual_transport_receipt_is_distinct_from_merchant_completion(text, expected):
    provider, _ = run([{"retcode": 0, "total": 1, "orderList": [order(status="已完成")]}], {"SYNTHETIC_ORDER_A": detail(text)})
    parcel = provider.sync(CREDENTIALS).parcels[0]
    assert parcel.status == expected
    assert bool(parcel.collected_at) == (expected == "collected")


@pytest.mark.parametrize("text,expected", [
    ("合成：快递员已取走包裹，正在运输","in_transit"),
    ("合成：配送员已领取快件，继续派送","in_transit"),
    ("合成：尚未完成取件，请等待","unknown"),
    ("合成：并非收件人已取件","unknown"),
    ("合成：已签收，驿站代收，取件码 TEST-123","pending"),
    ("合成：已经妥投，放在合成快递柜，请领取","pending"),
    ("合成：包裹已经妥投","collected"),
    ("合成：您的快件已由自提柜签收","collected"),
])
def test_jd_physical_nodes_reuse_shared_completion_and_pickup_boundaries(text,expected):
    provider,_=run([{"retcode":0,"totalNum":1,"orderList":[order()]}],{"SYNTHETIC_ORDER_A":detail(text)})
    item=provider.sync(CREDENTIALS).parcels[0]
    assert item.status==expected
    assert bool(item.collected_at)==(expected=="collected")
    if expected=="collected": assert not item.pickup_code
    if "TEST-123" in text: assert item.pickup_code=="TEST-123"


@pytest.mark.parametrize("summary",["已签收","已经妥投","已取走","交易成功","订单已完成"])
def test_jd_progress_without_a_physical_node_never_creates_completion(summary):
    item=order();item["progressInfo"]={"content":summary,"tip":"2026-05-03 08:00:00"}
    raw=detail();raw["dealLogList"]=[]
    provider,_=run([{"retcode":0,"totalNum":1,"orderList":[item]}],{"SYNTHETIC_ORDER_A":raw})
    parsed=provider.sync(CREDENTIALS).parcels[0]
    assert parsed.status=="unknown" and not parsed.events and not parsed.collected_at and not parsed.updated_at


def test_two_shipment_numbers_are_preserved_without_jd_carrier_substitution():
    provider, _ = run([{"retcode": 0, "total": 1, "orderList": [order()]}], {
        "SYNTHETIC_ORDER_A": {"retcode": 0, "packageList": [detail(), detail(carrier="申通快递", tracking="SYNTHETIC_STO_0002")]},
    })
    result = provider.sync(CREDENTIALS)
    assert len(result.parcels) == 2
    assert {p.carrier for p in result.parcels} == {"中通快递", "申通快递"}
    assert len({p.source_id for p in result.parcels}) == 2


def test_unshipped_order_keeps_empty_tracking_number():
    provider, calls = run([{"retcode": 0, "total": 1, "orderList": [order(status="待发货")]}])
    result = provider.sync(CREDENTIALS)
    assert result.parcels[0].tracking_number == ""
    assert result.parcels[0].carrier == ""
    assert len(calls) == 1
    assert result.warnings


def test_missing_trace_is_an_error_instead_of_fake_empty_status():
    provider, _ = run([{"retcode": 0, "total": 1, "orderList": [order()]}], {"SYNTHETIC_ORDER_A": {"retcode": 0}})
    with pytest.raises(ProviderError) as exc:
        provider.sync(CREDENTIALS)
    assert exc.value.kind == "schema"


def test_order_progress_hint_without_transport_event_is_not_logistics_time():
    item = order()
    item["progressInfo"] = {"content": "合成测试：运输状态摘要", "tip": "2026-10-22 10:00:00"}
    raw = detail()
    raw["dealLogList"] = []
    provider, _ = run([{"retcode": 0, "total": 1, "orderList": [item]}], {"SYNTHETIC_ORDER_A": raw})
    parcel = provider.sync(CREDENTIALS).parcels[0]
    assert not parcel.events and not parcel.updated_at and not parcel.collected_at


@pytest.mark.parametrize("response, kind", [
    (httpx.Response(302, headers={"Location": "https://plogin.m.jd.com/login/login"}), "auth"),
    (httpx.Response(401), "auth"),
    (httpx.Response(403), "verification"),
    (httpx.Response(429), "rate_limit"),
    (httpx.Response(503), "network"),
    (httpx.Response(200, text="<html>请登录</html>"), "verification"),
])
def test_http_failures_are_health_errors(response, kind):
    provider, _ = run([response])
    with pytest.raises(ProviderError) as exc:
        provider.sync(CREDENTIALS)
    assert exc.value.kind == kind


def test_jsonp_response_is_data_only():
    payload = {"retcode": 0, "total": 0, "orderList": []}
    provider, _ = run([httpx.Response(200, text="jdCallback(" + json.dumps(payload) + ");")])
    assert provider.sync(CREDENTIALS).parcels == []


def test_cookie_rotation_is_returned_without_mutating_input():
    provider, _ = run([httpx.Response(200, json={"retcode": 0, "total": 0, "orderList": []}, headers={"Set-Cookie": "pt_key=SYNTHETIC_ROTATED; Domain=.jd.com; Path=/; Secure; HttpOnly"})])
    result = provider.sync(CREDENTIALS)
    assert "SYNTHETIC_ROTATED" in result.credentials["cookie"]
    assert "SYNTHETIC_NOT_A_TOKEN" in CREDENTIALS["cookie"]


def test_no_cookie_is_explicit_auth_error():
    provider = JdProvider(request_interval=0)
    with pytest.raises(ProviderError) as exc:
        provider.sync({})
    assert exc.value.kind == "auth"


def test_timeout_does_not_return_empty():
    def timeout(request):
        raise httpx.ReadTimeout("SYNTHETIC_TIMEOUT", request=request)
    provider = JdProvider(transport=httpx.MockTransport(timeout), request_interval=0)
    with pytest.raises(ProviderError) as exc:
        provider.sync(CREDENTIALS)
    assert exc.value.kind == "network"


def qr_provider(statuses=None, *, redirect="https://www.jd.com/", qr_valid=True, ticket_cookies=True, pin_cookie=True, session_authenticated=None):
    """Entirely synthetic official-route fixtures; no live login tickets."""
    statuses = list(statuses or [{"code": 201}])
    calls = []

    def handle(request):
        calls.append(request)
        assert request.method == "GET"
        if request.url.path == "/new/login.aspx":
            return httpx.Response(200, text="<html>SYNTHETIC_LOGIN</html>")
        if request.url.path == "/show":
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nSYNTHETIC_PNG_FIXTURE" if qr_valid else b"<html>verify</html>", headers={"Set-Cookie": "wlfstk_smdl=SYNTHETIC_QR_TOKEN; Domain=.jd.com; Path=/; Secure"})
        if request.url.path == "/check":
            assert request.url.params["token"] == "SYNTHETIC_QR_TOKEN"
            assert "SYNTHETIC_QR_TOKEN" in request.headers["cookie"]
            return httpx.Response(200, text="familyParcelQr(" + json.dumps(statuses.pop(0)) + ")")
        if request.url.path == "/uc/qrCodeTicketValidation":
            assert request.url.params["t"] == "SYNTHETIC_TICKET"
            headers = []
            if ticket_cookies:
                headers = [("Set-Cookie", "thor=SYNTHETIC_DESKTOP_TOKEN; Domain=.jd.com; Path=/; Secure; HttpOnly")]
                if pin_cookie:
                    headers.append(("Set-Cookie", "pin=SYNTHETIC_DESKTOP_USER; Domain=.jd.com; Path=/; Secure"))
            return httpx.Response(200, json={"returnCode": 0, "url": redirect}, headers=headers)
        if request.url.path == "/loginservice.aspx":
            alive = ticket_cookies if session_authenticated is None else session_authenticated
            return httpx.Response(200, text="familyParcelSession(" + json.dumps({"Identity": {"IsAuthenticated": alive}}) + ")")
        if request.url == httpx.URL("https://www.jd.com/"):
            return httpx.Response(200, text="<html>SYNTHETIC_HOME</html>")
        raise AssertionError("Unexpected external request")

    return JdProvider(transport=httpx.MockTransport(handle), request_interval=0, enable_legacy_qr=True), calls


def test_qr_generation_and_poll_return_no_session_tokens_to_frontend():
    provider, _ = qr_provider()
    challenge = provider.start_qr()
    assert challenge["qr_content"].startswith("data:image/png;base64,")
    assert challenge["status"] == "pending"
    assert "SYNTHETIC_QR_TOKEN" not in repr(challenge)
    response = provider.poll_qr(challenge["challenge_id"])
    assert response["status"] == "pending"
    assert "credentials" not in response


def test_qr_confirmation_requires_ticket_validation_and_genuine_desktop_cookie():
    provider, calls = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}])
    challenge = provider.start_qr()
    result = provider.poll_qr(challenge["challenge_id"])
    assert result["status"] == "confirmed"
    assert "thor=SYNTHETIC_DESKTOP_TOKEN" in result["credentials"]["cookie"]
    assert "pt_key=" not in result["credentials"]["cookie"]
    assert any(r.url.path == "/uc/qrCodeTicketValidation" for r in calls)
    assert challenge["challenge_id"] not in provider._qr_sessions


def test_qr_success_http_jd_finish_url_does_not_reject_already_issued_cookie():
    provider, calls = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}], redirect="http://www.jd.com/")
    challenge = provider.start_qr()
    result = provider.poll_qr(challenge["challenge_id"])
    assert result["status"] == "confirmed"
    assert all(request.url.scheme == "https" for request in calls)
    assert not any(request.url.host == "www.jd.com" for request in calls)


def test_qr_http_jd_finish_is_upgraded_when_sso_cookies_are_not_ready():
    provider, calls = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}], redirect="http://www.jd.com:80/", ticket_cookies=False)
    challenge = provider.start_qr()
    with pytest.raises(ProviderError) as exc:
        provider.poll_qr(challenge["challenge_id"])
    # The synthetic homepage deliberately issues no login cookie: reaching it
    # is insufficient proof of auth, but the protocol was safely upgraded.
    assert exc.value.kind == "auth"
    assert any(request.url == httpx.URL("https://www.jd.com/") for request in calls)
    assert all(request.url.scheme == "https" for request in calls)


@pytest.mark.parametrize("redirect", ["http://jd.com.SYNTHETIC-ATTACK.invalid/", "http://user@www.jd.com/", "http://www.jd.com:8080/", "javascript:alert(1)"])
def test_qr_http_compatibility_never_relaxes_destination_validation(redirect):
    provider, calls = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}], redirect=redirect)
    challenge = provider.start_qr()
    with pytest.raises(ProviderError) as exc:
        provider.poll_qr(challenge["challenge_id"])
    assert exc.value.kind == "verification"
    assert all(request.url.scheme == "https" for request in calls)


def test_qr_expired_token_is_not_confirmed():
    provider, _ = qr_provider([{"code": 203}])
    challenge = provider.start_qr()
    result = provider.poll_qr(challenge["challenge_id"])
    assert result["status"] == "expired"
    assert "credentials" not in result


def test_qr_local_expiry_does_not_query_upstream():
    provider, calls = qr_provider()
    challenge = provider.start_qr()
    provider._qr_sessions[challenge["challenge_id"]]["expires"] = 0
    before = len(calls)
    assert provider.poll_qr(challenge["challenge_id"])["status"] == "expired"
    assert len(calls) == before


def test_qr_scanned_is_not_confirmed():
    provider, _ = qr_provider([{"code": 202}])
    challenge = provider.start_qr()
    result = provider.poll_qr(challenge["challenge_id"])
    assert result["status"] == "scanned"
    assert "credentials" not in result


def test_qr_untrusted_redirect_is_rejected_without_requesting_it():
    provider, calls = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}], redirect="https://jd.com.SYNTHETIC-ATTACK.invalid/")
    challenge = provider.start_qr()
    with pytest.raises(ProviderError) as exc:
        provider.poll_qr(challenge["challenge_id"])
    assert exc.value.kind == "verification"
    assert all("SYNTHETIC-ATTACK" not in r.url.host for r in calls)


def test_qr_confirmed_without_login_cookie_is_not_saved():
    provider, _ = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}], ticket_cookies=False)
    challenge = provider.start_qr()
    with pytest.raises(ProviderError) as exc:
        provider.poll_qr(challenge["challenge_id"])
    assert exc.value.kind == "auth"


def test_qr_html_challenge_cannot_be_shown_as_working_qr():
    provider, _ = qr_provider(qr_valid=False)
    with pytest.raises(ProviderError) as exc:
        provider.start_qr()
    assert exc.value.kind == "schema"
    assert not provider._qr_sessions


def test_production_qr_is_disabled_before_any_upstream_request():
    def forbidden(request):
        raise AssertionError("Production must not create a legacy QR")
    provider = JdProvider(transport=httpx.MockTransport(forbidden), request_interval=0)
    with pytest.raises(ProviderError) as exc:
        provider.start_qr()
    assert exc.value.kind == "unsupported"
    assert "官方登录页" in exc.value.message


def test_legacy_qr_accepts_thor_without_pin_only_after_official_session_confirms():
    provider, calls = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}], pin_cookie=False)
    challenge = provider.start_qr()
    result = provider.poll_qr(challenge["challenge_id"])
    assert result["status"] == "confirmed"
    assert "thor=SYNTHETIC_DESKTOP_TOKEN" in result["credentials"]["cookie"]
    assert "; pin=" not in result["credentials"]["cookie"]
    assert any(request.url.path == "/loginservice.aspx" for request in calls)


def test_cookie_shape_is_not_proof_of_auth_and_failed_finish_keeps_safe_diagnostics():
    provider, calls = qr_provider([{"code": 200, "ticket": "SYNTHETIC_TICKET"}], pin_cookie=False, session_authenticated=False)
    challenge = provider.start_qr()
    with pytest.raises(ProviderError) as exc:
        provider.poll_qr(challenge["challenge_id"])
    assert exc.value.kind == "auth"
    assert "SYNTHETIC_DESKTOP_TOKEN" not in exc.value.message
    diagnostic = provider.qr_diagnostics(challenge["challenge_id"])
    assert diagnostic["authenticated"] is False
    assert "thor" in diagnostic["cookie_names"]
    assert "SYNTHETIC_TICKET" not in repr(diagnostic)
    assert "SYNTHETIC_DESKTOP_TOKEN" not in repr(diagnostic)
    provider._qr_sessions[challenge["challenge_id"]]["last_poll"] = 0
    with pytest.raises(ProviderError):
        provider.poll_qr(challenge["challenge_id"])
    assert sum(request.url.path == "/check" for request in calls) == 1
    assert sum(request.url.path == "/uc/qrCodeTicketValidation" for request in calls) == 1


def test_desktop_qr_cookie_can_be_submitted_without_token_fabrication():
    provider, _ = run([{"retcode": 0, "total": 0, "orderList": []}])
    # This test's generic run helper checks mobile fixture cookies; use a
    # dedicated fixture to verify the real cookie names are not rewritten.
    def handle(request):
        assert "thor=SYNTHETIC_DESKTOP_TOKEN" in request.headers["cookie"]
        assert "pt_key=" not in request.headers["cookie"]
        return httpx.Response(200, json={"retcode": 0, "total": 0, "orderList": []})
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    assert provider.sync({"cookie": "thor=SYNTHETIC_DESKTOP_TOKEN; pin=SYNTHETIC_USER", "query_mode": "wq"}).complete


DESKTOP_CREDENTIALS = {"cookie": "thor=SYNTHETIC_DESKTOP_TOKEN; pin=SYNTHETIC_USER", "owner": "合成测试家庭成员", "query_mode": "pc_html"}


def pc_list(ids=("SYNTHETIC_PC_A",), *, last=True, empty=False):
    if empty:
        return '<html><title>我的订单</title><div class="empty-box">合成测试：暂无订单</div></html>'
    rows = "".join(
        '<tbody id="tb-' + number + '"><tr><td><a name="orderIdLinks" href="https://details.jd.com/normal/item.action?orderid=' + number + '">' + number + '</a></td>'
        '<td><span class="order-status ftx-01">待收货</span><div class="p-name"><a>合成测试商品</a></div></td></tr></tbody>'
        for number in ids
    )
    return '<html><title>我的订单</title><table class="td-void">' + rows + '</table><div class="pagin"><a class="' + ('next-disabled' if last else 'next') + '">下一页</a></div></html>'


def pc_trace(*, timeline=True):
    return '<html><div class="order-state">等待收货</div><div>承运人： 中通快递 快递咨询 货运单号： SYNTHETIC_ZTO_PC_01</div>' + (
        '<div class="track-list"><ul><li><span>2026-10-21 10:00:00</span><span>合成测试：暂存驿站，取件码 A-1-999</span></li>'
        '<li>2026-10-20 10:00:00 合成测试：已揽收</li></ul></div>' if timeline else ''
    ) + '</html>'


def pc_provider(pages, trace=None, *, max_pages=100):
    calls = []

    def handle(request):
        calls.append(request)
        assert "thor=SYNTHETIC_DESKTOP_TOKEN" in request.headers["cookie"]
        assert request.method == "GET"
        if request.url.host == "order.jd.com":
            content = pages[int(request.url.params["page"]) - 1]
        else:
            content = trace or pc_trace()
        return content if isinstance(content, httpx.Response) else httpx.Response(200, text=content)

    return JdProvider(transport=httpx.MockTransport(handle), max_pages=max_pages, request_interval=0), calls


def test_desktop_qr_cookie_uses_pc_ssr_order_center_without_wq_or_h5st():
    provider, calls = pc_provider([pc_list()])
    result = provider.sync(DESKTOP_CREDENTIALS)
    assert len(result.parcels) == 1
    parcel = result.parcels[0]
    assert parcel.tracking_number == "SYNTHETIC_ZTO_PC_01"
    assert parcel.carrier == "中通快递"
    assert parcel.status == "pending"
    assert parcel.pickup_code == "A-1-999"
    assert parcel.updated_at == "2026-10-21 10:00:00"
    assert calls[0].url.host == "order.jd.com"
    assert calls[0].url.params["s"] == "4096"
    assert all(r.url.host != "wq.jd.com" for r in calls)
    assert any("三个月" in warning for warning in result.warnings)


def test_legacy_html_route_also_accepts_imported_thor_without_pin():
    provider, calls = pc_provider([pc_list()])
    result = provider.sync({"cookies": {"thor": "SYNTHETIC_DESKTOP_TOKEN"}, "query_mode": "pc_html"})
    assert result.complete
    assert result.parcels[0].tracking_number == "SYNTHETIC_ZTO_PC_01"
    assert calls[0].url.host == "order.jd.com"


def test_desktop_pagination_follows_explicit_next_until_disabled():
    provider, calls = pc_provider([pc_list(last=False), pc_list(("SYNTHETIC_PC_B",), last=True)])
    result = provider.sync(DESKTOP_CREDENTIALS)
    assert len(result.parcels) == 2
    assert [r.url.params["page"] for r in calls if r.url.host == "order.jd.com"] == ["1", "2"]


def test_desktop_repeated_page_does_not_become_complete():
    provider, _ = pc_provider([pc_list(last=False), pc_list(last=False)])
    with pytest.raises(ProviderError) as exc:
        provider.sync(DESKTOP_CREDENTIALS)
    assert exc.value.kind == "incomplete"


def test_desktop_unknown_html_is_not_empty_success():
    provider, _ = pc_provider(['<html><title>京东</title><div>合成测试：未知结构</div></html>'])
    with pytest.raises(ProviderError) as exc:
        provider.sync(DESKTOP_CREDENTIALS)
    assert exc.value.kind == "schema"


def test_desktop_explicit_empty_and_login_response_are_distinct():
    provider, _ = pc_provider([pc_list(empty=True)])
    assert provider.sync(DESKTOP_CREDENTIALS).parcels == []
    provider, _ = pc_provider(['<html><title>京东-欢迎登录</title><input id="loginname"></html>'])
    with pytest.raises(ProviderError) as exc:
        provider.sync(DESKTOP_CREDENTIALS)
    assert exc.value.kind == "auth"


def test_desktop_missing_timeline_keeps_actual_waybill_and_warns():
    provider, _ = pc_provider([pc_list()], pc_trace(timeline=False))
    result = provider.sync(DESKTOP_CREDENTIALS)
    assert result.parcels[0].tracking_number == "SYNTHETIC_ZTO_PC_01"
    assert result.parcels[0].status == "unknown"
    assert any("时间轴" in note for note in result.warnings)


def test_desktop_multiple_waybills_fail_instead_of_silently_discarding_split():
    provider, _ = pc_provider([pc_list()], pc_trace() + '<div>快递单号： SYNTHETIC_SECOND_WAYBILL</div>')
    with pytest.raises(ProviderError) as exc:
        provider.sync(DESKTOP_CREDENTIALS)
    assert exc.value.kind == "incomplete"


def test_desktop_does_not_request_untrusted_detail_link():
    provider, calls = pc_provider([pc_list().replace("https://details.jd.com/normal/item.action", "https://SYNTHETIC-ATTACK.invalid/normal/item.action")])
    with pytest.raises(ProviderError) as exc:
        provider.sync(DESKTOP_CREDENTIALS)
    assert exc.value.kind == "schema"
    assert len(calls) == 1


@pytest.mark.parametrize("url,scheme,host,path,port,userinfo", [
    ("http://details.jd.com/normal/item.action?orderid=SYNTHETIC_PRIVATE_ORDER&PassKey=SYNTHETIC_PRIVATE_KEY", "http", "known_detail", "normal_item", "default", False),
    ("https://order.jd.com/SYNTHETIC_PRIVATE_PATH?orderid=SYNTHETIC_PRIVATE_ORDER", "https", "order_center", "other", "default", False),
    ("https://SYNTHETIC_PRIVATE_HOST.jd.com/normal/item.action?secret=SYNTHETIC_PRIVATE_KEY", "https", "other_jd", "normal_item", "default", False),
    ("https://SYNTHETIC_PRIVATE_HOST.invalid/normal/item.action", "https", "foreign", "normal_item", "default", False),
    ("https://SYNTHETIC_PRIVATE_USER:SYNTHETIC_PRIVATE_PASSWORD@details.jd.com/normal/item.action", "https", "known_detail", "normal_item", "default", True),
    ("https://details.jd.com:444/normal/item.action", "https", "known_detail", "normal_item", "other", False),
    ("https://details.jd.com:bad/normal/item.action", "https", "known_detail", "normal_item", "invalid", False),
    ("https://details.jd.com/SYNTHETIC_PRIVATE_ORDER/receipt.action", "https", "known_detail", "mutation_path", "default", False),
    ("https://[SYNTHETIC_PRIVATE_MALFORMED", "invalid", "invalid", "invalid", "invalid", False),
])
def test_rejected_detail_link_diagnostic_uses_fixed_buckets_without_sending_the_link(url, scheme, host, path, port, userinfo):
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order(url=url)], "totalNum": 1}}])
    try:
        result = provider.sync(MODERN_CREDENTIALS)
    except ProviderError as error:
        assert error.kind == "schema"
        diagnostic, message = error.jd_diagnostic, error.message
    else:
        from app.providers.jd import _read_link_shape
        assert not result.complete and len(result.parcels) == 1
        assert result.parcels[0].record_kind == "order" and not result.parcels[0].tracking_number
        diagnostic, message = _read_link_shape(url), "；".join(result.warnings)
    assert len(calls) == 1
    assert diagnostic["link_scheme"] == scheme
    assert diagnostic["link_host"] == host
    assert diagnostic["link_path"] == path
    assert diagnostic["link_port"] == port
    assert diagnostic["link_userinfo"] is userinfo
    assert "SYNTHETIC_PRIVATE" not in message + repr(diagnostic)
    assert "orderid" not in message


def test_unsupported_canonical_jd_business_detail_is_skipped_without_request_and_keeps_other_orders():
    private = "SYNTHETIC_PRIVATE_URL_VALUE"
    unsupported = modern_order("SYNTHETIC_UNREAD", url=f"https://business.jd.com/order/777777777777/{private}?PassKey={private}#{private}")
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [unsupported, modern_order()], "totalNum": 2}}])
    result = provider.sync(MODERN_CREDENTIALS)
    assert not result.complete and len(result.parcels) == 2
    physical = next(p for p in result.parcels if p.record_kind == "parcel")
    ledger = next(p for p in result.parcels if p.record_kind == "order")
    assert physical.order_id == "SYNTHETIC_MODERN_A" and physical.tracking_number
    assert ledger.order_id == "SYNTHETIC_UNREAD" and not ledger.tracking_number
    assert all(request.url.host != "business.jd.com" for request in calls)
    warning = "；".join(result.warnings)
    assert "1 个独立业务详情暂不支持" in warning
    assert "其他可读订单已更新" in warning and "旧记录已保留" in warning
    assert "无需因此重新登录" in warning
    assert "business.jd.com" not in warning and "read_request" not in warning and ":segment" not in warning
    assert private not in warning and "777777777777" not in warning and "PassKey" not in warning


@pytest.mark.parametrize("url", [
    "http://business.jd.com:444/order/detail", "https://business.jd.com:444/order/detail",
    "https://user:password@business.jd.com/order/detail", "https://business.jd.com.attacker.invalid/order/detail",
    "https://passport.jd.com/new/login.aspx", "https://business.jd.com/order/cancel.action",
    "https://business.jd.com/order\\detail", "https://business.jd.com/order/\tSYNTHETIC",
])
def test_untrusted_or_auth_or_mutation_links_cannot_be_softened_into_partial_success(url):
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order(url=url)], "totalNum": 1}}])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == "schema" and len(calls) == 1


@pytest.mark.parametrize("status,kind", [(401, "auth"), (403, "verification"), (429, "rate_limit"), (500, "network")])
def test_actual_supported_detail_failures_are_never_softened(status, kind):
    calls = []
    def handle(request):
        calls.append(request)
        if request.url.host == "api.m.jd.com":
            return httpx.Response(200, json={"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}})
        return httpx.Response(status, text="SYNTHETIC_PRIVATE_PLATFORM_RESPONSE")
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == kind and len(calls) == 2
    assert "SYNTHETIC_PRIVATE" not in raised.value.message


def test_partial_unsupported_jd_order_does_not_overwrite_old_physical_payload_or_mark_history_absent(tmp_path):
    from app.providers.base import Parcel, SyncResult
    from app.storage import Store
    store = Store(tmp_path)
    try:
        aid = store.add_account("jd", "合成测试账号")["id"]
        old = Parcel(source_id="SYNTHETIC_UNREAD", order_id="SYNTHETIC_UNREAD", tracking_number="SYNTHETIC_OLD_REAL_WAYBILL",
                     carrier="中通", status="pending", pickup_code="SYNTHETIC-OLD-CODE", updated_at="2026-10-21 10:00:00",
                     events=[{"time": "2026-10-21 10:00:00", "text": "合成当前待取件"}])
        history = Parcel(source_id="SYNTHETIC_HISTORY", order_id="SYNTHETIC_HISTORY", tracking_number="SYNTHETIC_HISTORY_WAYBILL",
                         carrier="韵达", status="collected", collected_at="2026-10-20 09:00:00",
                         events=[{"time": "2026-10-20 09:00:00", "text": "合成本人已领取"}])
        assert store.success(aid, SyncResult([old, history]))
        before = {row["source_id"]: dict(row) for row in store.query("SELECT * FROM source_parcels WHERE account_id=?", (aid,))}
        unsupported = modern_order("SYNTHETIC_UNREAD", url="https://business.jd.com/order/detail?orderId=SYNTHETIC_UNREAD")
        provider, _ = modern_provider([{"success": True, "data": {"orderList": [unsupported, modern_order()], "totalNum": 2}}])
        result = provider.sync(MODERN_CREDENTIALS)
        assert not result.complete and {p.source_id for p in result.parcels} == {"SYNTHETIC_MODERN_A", "order:unread-detail:SYNTHETIC_UNREAD"}
        assert store.success(aid, result)
        after = {row["source_id"]: dict(row) for row in store.query("SELECT * FROM source_parcels WHERE account_id=?", (aid,))}
        assert after[old.source_id] == before[old.source_id]
        assert after[history.source_id] == before[history.source_id]
        parcels = {p["tracking_number"]: p for p in store.parcels()}
        assert parcels[old.tracking_number]["pickup_code"] == old.pickup_code
        assert parcels[old.tracking_number]["status"] == "pending"
        assert parcels[history.tracking_number]["status"] == "collected"
        assert not any(p["absent"] for p in parcels.values())
        assert store.account(aid)["status"] == "partial"
    finally:
        store.db.close()


def test_rejected_read_link_diagnostic_is_context_local_and_does_not_weaken_url_permissions():
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order(url="https://foreign.invalid:444/SYNTHETIC_PRIVATE")], "totalNum": 1}}])
    with pytest.raises(ProviderError) as first:
        provider.sync(MODERN_CREDENTIALS)
    assert first.value.jd_diagnostic["link_host"] == "foreign" and len(calls) == 1
    with pytest.raises(ProviderError) as second:
        provider.sync({})
    assert second.value.jd_diagnostic == {"stage": "session_fields"}


def test_desktop_requires_explicit_pagination_end_not_safety_cap():
    provider, _ = pc_provider([pc_list(last=False)], max_pages=1)
    with pytest.raises(ProviderError) as exc:
        provider.sync(DESKTOP_CREDENTIALS)
    assert exc.value.kind == "incomplete"


@pytest.mark.parametrize("alive", [True, False])
def test_official_unsigned_session_probe_is_private(alive):
    def handle(request):
        assert request.url.host == "passport.jd.com"
        assert request.url.params["method"] == "Login"
        return httpx.Response(200, text='familyParcelSession(' + json.dumps({"Identity": {"Name": "SYNTHETIC_PRIVATE_NICKNAME", "IsAuthenticated": alive}}) + ');')
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    result = provider.check_session(DESKTOP_CREDENTIALS)
    assert result["authenticated"] is alive
    assert "SYNTHETIC_PRIVATE_NICKNAME" not in repr(result)
    assert "cookie" not in result


def test_session_probe_cannot_infer_authentication_from_unknown_response():
    provider = JdProvider(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})), request_interval=0)
    with pytest.raises(ProviderError) as exc:
        provider.check_session(DESKTOP_CREDENTIALS)
    assert exc.value.kind == "schema"


def modern_order(number="SYNTHETIC_MODERN_A", *, status="待收货", show_track=True, url=None):
    return {
        "orderId": number, "orderType": 0, "showOrderTrack": show_track,
        "statusInfo": {"orderState": 15, "orderStateName": status},
        "wareList": [{"name": "合成测试实物商品"}],
        "consigneeInfo": {"mobile": "SYNTHETIC_MASKED_VIRTUAL_PHONE"},
        "itemDetail": {"itemUrl": url or "https://details.jd.com/normal/item.action?orderid=" + number + "&PassKey=SYNTHETIC_PASSKEY"},
    }


def modern_detail(*, carrier="极兔速递", tracking="SYNTHETIC_JT_001", text="合成测试：暂存驿站，待领取"):
    return {"multiPackageTrackInfoList": [{
        "trackGroupInfo": {"shipId": None, "thirdName": None, "orderTrackShowList": [
            {"CreationTime": "2026-10-21 10:00:00", "Content": text, "Status": "0006", "StatusName": "派送中"},
            {"CreationTime": "2026-10-20 10:00:00", "Content": "合成测试：已揽收", "Status": "0004", "StatusName": "已揽收"},
            {"CreationTime": "2026-10-19 10:00:00", "Content": "合成测试：等待仓库处理", "Status": "0002", "StatusName": "仓库处理中"},
            {"CreationTime": "2026-10-18 10:00:00", "Content": "合成测试：您提交了订单", "Status": "0001", "StatusName": "已下单"},
        ]},
        "carriageInfo": {"carrier": carrier, "carriageId": tracking},
    }]}


def modern_provider(pages, trace=None, *, html=None, max_pages=100):
    calls = []
    detail_html = html if html is not None else '<html>' + ''.join(
        '<input type="hidden" id="' + key + '" value="SYNTHETIC_VALUE">'
        for key in ("orderStatus", "orderType", "orderStoreId", "pickDate")
    ) + '</html>'

    def handle(request):
        calls.append(request)
        assert "thor=SYNTHETIC_DESKTOP_TOKEN" in request.headers["cookie"]
        if request.url.host == "details.jd.com":
            assert request.method == "GET"
            return httpx.Response(200, text=detail_html)
        assert request.url.host == "api.m.jd.com"
        assert request.method == "POST"
        assert "h5st" not in request.url.params
        if request.url.params["functionId"] == "pcorder_center_list":
            assert request.url.params["appid"] == "order-jd-com"
            body = json.loads(parse_qs(request.content.decode())["body"][0])
            assert body["s"] == 4096 and body["d"] == 1
            response = pages[body["page"] - 1]
        else:
            assert request.url.params["functionId"] == "pcdetail_traceMultiPackage"
            assert request.url.params["appid"] == "details-jd-com"
            assert set(json.loads(request.url.params["body"])) == {"orderId", "orderType", "orderStatus", "orderStoreId", "pickDate"}
            response = trace if trace is not None else modern_detail()
        return httpx.Response(200, json=response)

    return JdProvider(transport=httpx.MockTransport(handle), request_interval=0, max_pages=max_pages), calls


MODERN_CREDENTIALS = {"cookies": {"thor": "SYNTHETIC_DESKTOP_TOKEN"}, "owner": "合成家庭成员"}


@pytest.mark.parametrize("code,kind,safe_code", [
    (9001, "upstream", "9001"), ("-777", "upstream", "-777"),
    (13, "auth", "13"), (601, "verification", "601"), (429, "rate_limit", "429"),
    (True, "upstream", None), ("SYNTHETIC_COOKIE_VALUE", "upstream", None),
    ("123456789", "upstream", None), ("9001\nSYNTHETIC_SECRET", "upstream", None),
])
def test_query_diagnostic_only_exposes_bounded_numeric_business_code(code, kind, safe_code):
    provider, calls = modern_provider([{"code": code, "message": "SYNTHETIC_PRIVATE_RESPONSE_VALUE"}])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    error = raised.value
    assert error.kind == kind and len(calls) == 1
    expected = {"stage": "pc_order_list", "http_status": 200}
    if safe_code is not None:
        expected["business_code"] = safe_code
        assert "业务码 " + safe_code in error.message
    assert error.jd_diagnostic == expected
    assert "SYNTHETIC" not in error.message
    assert "http" not in error.message.lower() or "HTTP 200" in error.message
    assert "Cookie=" not in error.message and "orderId" not in error.message


def test_nested_order_error_keeps_real_request_stage_without_exporting_order_or_cookie():
    provider, calls = modern_provider([{"success": True, "data": {"code": 77, "orderList": [], "raw": "SYNTHETIC_PRIVATE"}}])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.jd_diagnostic == {"stage": "pc_order_list", "http_status": 200, "business_code": "77"}
    assert raised.value.kind == "upstream" and len(calls) == 1
    assert "SYNTHETIC" not in raised.value.message


@pytest.mark.parametrize("wrapper", [None, "body", "data"])
def test_explicit_successful_empty_order_array_remains_supported_in_known_wrappers(wrapper):
    page = {"success": True, "orderList": [], "totalNum": 0, "hasMore": False}
    raw = {"success": True, wrapper: page} if wrapper else page
    provider, calls = modern_provider([raw])
    result = provider.sync(MODERN_CREDENTIALS)
    assert result.complete and result.parcels == [] and len(calls) == 1


@pytest.mark.parametrize("wrapper", [None, "body", "data"])
@pytest.mark.parametrize("missing_or_bad", ["missing", None, {}, "SYNTHETIC_PRIVATE_VALUE", ["SYNTHETIC_PRIVATE_VALUE"]])
def test_missing_null_and_invalid_order_lists_keep_schema_failure_and_safe_fixed_shape(wrapper, missing_or_bad):
    page = {"success": True, "totalNum": 0, "hasMore": False,
            "SYNTHETIC_SECRET_IN_OBJECT_KEY": "SYNTHETIC_PRIVATE_VALUE"}
    if missing_or_bad != "missing":
        page["orderList"] = missing_or_bad
    raw = {"success": True, wrapper: page} if wrapper else page
    provider, calls = modern_provider([raw])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    failure = raised.value
    assert failure.kind == "schema" and len(calls) == 1
    diagnostic = failure.jd_diagnostic
    assert diagnostic["stage"] == "pc_order_list" and diagnostic["http_status"] == 200
    shape = diagnostic["order_shape"]
    assert set(shape) == {"root", "body", "data", "result"}
    row = shape[wrapper or "root"]
    assert row["total"] == "zero" and row["success"] == "true"
    assert row["order_list"] == ("missing" if missing_or_bad == "missing" else "null" if missing_or_bad is None
                                  else "invalid_rows" if isinstance(missing_or_bad, list) else "invalid")
    assert "SYNTHETIC" not in json.dumps(diagnostic) and "SYNTHETIC" not in failure.message
    assert "orderId" not in failure.message and "Cookie" not in failure.message


def test_order_shape_reports_unknown_wrapper_structurally_without_accepting_its_order_data():
    raw = {"success": True, "result": {"orderList": [], "total": 0},
           "SYNTHETIC_PRIVATE_ORDER_KEY": {"orderList": []}}
    provider, calls = modern_provider([raw])
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    shape = raised.value.jd_diagnostic["order_shape"]
    assert shape["result"] == {"container": "object", "order_list": "empty_array", "total": "zero", "success": "missing"}
    assert shape["root"]["order_list"] == "missing"
    assert "SYNTHETIC" not in json.dumps(shape) and len(calls) == 1


@pytest.mark.parametrize("total,category", [(0, "zero"), ("0", "zero"), (12, "positive"), ("2", "positive"),
                                             (True, "invalid"), (-1, "invalid"), ("SYNTHETIC", "invalid"), (0.0, "invalid")])
def test_safe_order_shape_keeps_only_total_category_not_actual_values(total, category):
    from app.providers.jd import _order_list_shape
    shape = _order_list_shape({"success": True, "data": {"orderList": None, "totalCount": total}})
    assert shape["data"]["total"] == category
    assert "SYNTHETIC" not in json.dumps(shape)


def test_order_shape_diagnostic_filters_injected_keys_and_enum_values_again():
    from app.providers.jd import _diagnosed_error
    error = ProviderError("schema", "合成受控错误")
    error.jd_order_shape = {"root": {"container": "object", "order_list": "SYNTHETIC_SECRET", "total": "zero",
                                            "success": "true", "SYNTHETIC_PRIVATE_KEY": "SYNTHETIC_SECRET"},
                            "SYNTHETIC_DYNAMIC_ORDER_KEY": {"container": "object"}}
    result = _diagnosed_error(error, {"stage": "pc_order_list", "http_status": 200})
    assert result.jd_diagnostic["order_shape"] == {"root": {"container": "object", "total": "zero", "success": "true"}}
    assert "SYNTHETIC" not in json.dumps(result.jd_diagnostic) + result.message


def test_detail_error_diagnostic_distinguishes_successful_list_from_failed_trace():
    provider, calls = modern_provider(
        [{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], {"code": 9002})
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.jd_diagnostic == {"stage": "pc_detail_trace", "http_status": 200, "business_code": "9002"}
    assert len(calls) == 3 and raised.value.kind == "upstream"
    assert "SYNTHETIC" not in raised.value.message and "details.jd.com" not in raised.value.message


@pytest.mark.parametrize("status,kind", [(401, "auth"), (403, "verification"), (429, "rate_limit"), (500, "network")])
def test_http_failure_diagnostic_preserves_classification_and_never_reads_raw_body(status, kind):
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(status, text="SYNTHETIC_PRIVATE_BODY")
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == kind
    assert raised.value.jd_diagnostic == {"stage": "pc_order_list", "http_status": status}
    assert "SYNTHETIC" not in raised.value.message and len(calls) == 1


def test_query_diagnostic_context_clears_after_failure_and_does_not_invent_http_for_next_call():
    from app.providers.jd import _QUERY_DIAGNOSTIC
    provider, calls = modern_provider([{"code": 9003}])
    with pytest.raises(ProviderError):
        provider.sync(MODERN_CREDENTIALS)
    assert _QUERY_DIAGNOSTIC.get() is None
    with pytest.raises(ProviderError) as raised:
        provider.sync({})
    assert raised.value.kind == "auth" and raised.value.jd_diagnostic == {"stage": "session_fields"}
    assert "9003" not in raised.value.message and "HTTP" not in raised.value.message and len(calls) == 1
    assert _QUERY_DIAGNOSTIC.get() is None


@pytest.mark.parametrize("code", [3, "3"])
@pytest.mark.parametrize("authenticated,kind", [(False, "auth"), (True, "upstream")])
def test_list_code_three_uses_one_same_client_official_check_and_preserves_failed_request_evidence(code, authenticated, kind):
    from app.providers.jd import _QUERY_DIAGNOSTIC
    calls = []
    def handle(request):
        calls.append(request)
        assert "thor=SYNTHETIC_DESKTOP_TOKEN" in request.headers["cookie"]
        if request.url.host == "api.m.jd.com":
            assert request.url.params["functionId"] == "pcorder_center_list"
            return httpx.Response(200, json={"code": code, "message": "SYNTHETIC_PRIVATE_BUSINESS_MESSAGE"},
                                  headers={"Set-Cookie": "probe_marker=SYNTHETIC_SAME_CLIENT; Domain=.jd.com; Path=/; Secure"})
        assert request.url.host == "passport.jd.com" and request.url.path == "/loginservice.aspx"
        assert request.method == "GET" and request.url.params["method"] == "Login"
        assert "probe_marker=SYNTHETIC_SAME_CLIENT" in request.headers["cookie"]
        return httpx.Response(200, json={"Identity": {"IsAuthenticated": authenticated, "Name": "SYNTHETIC_PRIVATE_NAME"}})
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    error = raised.value
    assert error.kind == kind and len(calls) == 2
    assert error.jd_diagnostic == {"stage": "pc_order_list", "http_status": 200, "business_code": "3"}
    assert "官方" in error.message
    assert ("重新扫码" in error.message) is (authenticated is False)
    assert ("仍有效" in error.message) is authenticated
    assert "SYNTHETIC" not in error.message and "official_session" not in error.message
    assert _QUERY_DIAGNOSTIC.get() is None


@pytest.mark.parametrize("session_result", [
    httpx.Response(200, json={}),
    httpx.Response(200, json={"Identity": {"IsAuthenticated": "false"}}),
    httpx.Response(200, json={"Identity": {"IsAuthenticated": 0}}),
    httpx.Response(200, text="SYNTHETIC_INVALID_JSON"),
    httpx.Response(401, text="SYNTHETIC_PRIVATE_AUTH_RESPONSE"),
    httpx.Response(403, text="SYNTHETIC_PRIVATE_VERIFICATION_RESPONSE"),
    httpx.Response(429, text="SYNTHETIC_PRIVATE_RATE_RESPONSE"),
    httpx.Response(500, text="SYNTHETIC_PRIVATE_NETWORK_RESPONSE"),
    httpx.ConnectError("SYNTHETIC_PRIVATE_NETWORK_ERROR"),
])
def test_failed_or_unknown_code_three_session_check_keeps_original_upstream_error(session_result):
    calls = []
    def handle(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(200, json={"code": 3})
        assert request.url.host == "passport.jd.com"
        if isinstance(session_result, Exception):
            raise session_result
        return session_result
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    error = raised.value
    assert error.kind == "upstream" and len(calls) == 2
    assert error.jd_diagnostic == {"stage": "pc_order_list", "http_status": 200, "business_code": "3"}
    assert "重新扫码" not in error.message and "仍有效" not in error.message
    assert "SYNTHETIC" not in error.message


@pytest.mark.parametrize("response", [
    httpx.Response(200, json={"code": 13}),
    httpx.Response(200, json={"code": 601}),
    httpx.Response(200, json={"code": 429}),
    httpx.Response(200, json={"code": 77}),
    httpx.Response(200, json={}),
    httpx.Response(403, text="SYNTHETIC_VERIFICATION"),
    httpx.Response(429, text="SYNTHETIC_RATE_LIMIT"),
])
def test_other_list_errors_never_trigger_extra_session_request(response):
    calls = []
    def handle(request):
        calls.append(request)
        assert request.url.host == "api.m.jd.com"
        return response
    provider = JdProvider(transport=httpx.MockTransport(handle), request_interval=0)
    with pytest.raises(ProviderError):
        provider.sync(MODERN_CREDENTIALS)
    assert len(calls) == 1


def test_detail_code_three_does_not_trigger_session_check_or_extra_queries():
    provider, calls = modern_provider(
        [{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], {"code": 3})
    with pytest.raises(ProviderError) as raised:
        provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind == "upstream" and len(calls) == 3
    assert raised.value.jd_diagnostic == {"stage": "pc_detail_trace", "http_status": 200, "business_code": "3"}
    assert all(request.url.host != "passport.jd.com" for request in calls)


def test_modern_thor_only_defaults_to_real_pc_api_and_actual_third_party_tracking():
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}])
    result = provider.sync(MODERN_CREDENTIALS)
    parcel = result.parcels[0]
    assert result.complete and parcel.carrier == "极兔速递"
    assert parcel.tracking_number == "SYNTHETIC_JT_001"
    assert parcel.phone == "SYNTHETIC_MASKED_VIRTUAL_PHONE"
    assert parcel.status == "pending" and parcel.updated_at == "2026-10-21 10:00:00"
    assert len(parcel.events) == 2 and len(parcel.order_events) == 2
    assert parcel.order_events[-1]["time"] == "2026-10-19 10:00:00"
    assert calls[0].url.host == "api.m.jd.com"
    assert all(c.url.host != "wq.jd.com" for c in calls)


def test_successful_sync_returns_final_first_party_identity_without_using_consignee_phone():
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}])
    original_transport = provider.transport
    def handle(request):
        response = original_transport.handle_request(request)
        if request.url.params.get("functionId") == "pcorder_center_list":
            response.headers = httpx.Headers(list(response.headers.multi_items()) + [
                ("set-cookie", "pin=19000000123; Domain=.jd.com; Path=/; Secure"),
                ("set-cookie", "unick=SYNTHETIC_NEW_ALIAS; Domain=.jd.com; Path=/; Secure"),
            ])
        return response
    provider.transport = httpx.MockTransport(handle)
    result = provider.sync(MODERN_CREDENTIALS)
    assert result.account_identity == {"provider_account_id": "19000000123", "alias": "SYNTHETIC_NEW_ALIAS",
                                       "phone_verified_full": "", "phone_masked": "", "evidence": "account_cookie"}
    assert result.parcels[0].phone == "SYNTHETIC_MASKED_VIRTUAL_PHONE"
    assert len(calls) == 3 and all(request.url.host != "passport.jd.com" for request in calls)


def test_completed_order_hidden_trace_button_still_reads_third_party_details():
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order(status="已完成", show_track=False)], "totalNum": 1}}], modern_detail(text="合成测试：已签收，放在快递柜"))
    parcel = provider.sync(MODERN_CREDENTIALS).parcels[0]
    assert len(calls) == 3
    assert parcel.tracking_number == "SYNTHETIC_JT_001"
    assert parcel.status == "pending"


def test_modern_pagination_uses_total_and_preserves_cancelled_in_page_count():
    provider, calls = modern_provider([
        {"success": True, "data": {"orderList": [modern_order()], "totalNum": 2}},
        {"success": True, "data": {"orderList": [modern_order("SYNTHETIC_CANCELLED", status="已取消")], "totalNum": 2}},
    ])
    assert len(provider.sync(MODERN_CREDENTIALS).parcels) == 1
    assert sum(c.url.params.get("functionId") == "pcorder_center_list" for c in calls) == 2


@pytest.mark.parametrize("second", [
    {"success": True, "data": {"orderList": [], "totalNum": 2}},
    {"success": True, "data": {"orderList": [modern_order()], "totalNum": 2}},
    {"success": True, "data": {"orderList": [modern_order("SYNTHETIC_B")], "totalNum": 3}},
])
def test_modern_incomplete_pages_fail_instead_of_clearing_previous_records(second):
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 2}}, second])
    with pytest.raises(ProviderError) as exc:
        provider.sync(MODERN_CREDENTIALS)
    assert exc.value.kind == "incomplete"


@pytest.mark.parametrize("bad_state", [None, "SYNTHETIC_INVALID", {}, {"orderState": 15, "orderStateName": None}])
def test_modern_missing_order_status_is_schema_error(bad_state):
    item = modern_order(); item["statusInfo"] = bad_state
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [item], "totalNum": 1}}])
    with pytest.raises(ProviderError) as exc:
        provider.sync(MODERN_CREDENTIALS)
    assert exc.value.kind == "schema"


def test_modern_virtual_business_stays_unknown_without_contacting_separate_site():
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order(url="https://m-xnzy.jd.com/SYNTHETIC_SERVICE", status="已完成", show_track=False)], "totalNum": 1}}])
    result = provider.sync(MODERN_CREDENTIALS)
    assert len(calls) == 1 and len(result.parcels) == 1
    assert result.parcels[0].status == "unknown" and not result.parcels[0].tracking_number
    assert result.parcels[0].record_kind == "order" and result.parcels[0].order_id == "SYNTHETIC_MODERN_A"
    assert any("虚拟业务" in warning for warning in result.warnings)


@pytest.mark.parametrize("trace", [{}, {"multiPackageTrackInfoList": None}, {"multiPackageTrackInfoList": [{"trackGroupInfo": {}, "carriageInfo": {}}]}])
def test_modern_detail_schema_error_cannot_be_empty_success(trace):
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], trace)
    with pytest.raises(ProviderError) as exc:
        provider.sync(MODERN_CREDENTIALS)
    assert exc.value.kind == "schema"


def test_modern_detail_missing_read_parameters_preserves_order():
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], html="<html>合成测试：未知详情页</html>")
    result = provider.sync(MODERN_CREDENTIALS)
    assert not result.complete
    assert all(p.record_kind == "order" and not p.tracking_number for p in result.parcels)
    assert any("物流详情解析失败" in note for note in result.warnings)


def test_modern_empty_package_array_preserves_unknown_order_with_warning():
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], {"multiPackageTrackInfoList": []})
    result = provider.sync(MODERN_CREDENTIALS)
    assert len(result.parcels) == 1 and not result.parcels[0].tracking_number
    assert result.parcels[0].record_kind == "order"
    assert result.warnings


def test_modern_duplicate_package_identity_fails_to_prevent_storage_overwrite():
    trace = modern_detail(); trace["multiPackageTrackInfoList"].append(trace["multiPackageTrackInfoList"][0])
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], trace)
    with pytest.raises(ProviderError) as exc:
        provider.sync(MODERN_CREDENTIALS)
    assert exc.value.kind == "incomplete"


@pytest.mark.parametrize("text", [
    "合成测试：配送失败，退回驿站",
    "合成测试：已签收，放在快递柜",
    "合成测试：您的订单已完成，配送服务结束",
    "合成测试：您已领取订单赠送的优惠券",
])
def test_modern_order_workflow_never_becomes_carrier_or_pickup_evidence(text):
    trace = modern_detail()
    trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"] = [
        {"Content": text, "CreationTime": "2026-10-22 10:00:00", "Status": "0001", "StatusName": "已下单"},
    ]
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], trace)
    parcel = provider.sync(MODERN_CREDENTIALS).parcels[0]
    assert parcel.status == "unknown" and not parcel.events
    assert parcel.order_events[-1]["text"] == text
    assert not parcel.collected_at and not parcel.pickup_code


def test_later_order_completion_does_not_hide_real_delivery_history():
    trace = modern_detail(text="合成测试：快递员正在派送")
    trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"].insert(0, {
        "Content": "合成测试：您的订单已完成", "CreationTime": "2026-10-22 10:00:00", "Status": "", "StatusName": "已完成",
    })
    provider, calls = modern_provider([{"success": True, "data": {"orderList": [modern_order(status="已完成")], "totalNum": 1}}], trace)
    parcel = provider.sync(MODERN_CREDENTIALS).parcels[0]
    assert parcel.status == "in_transit" and parcel.updated_at == "2026-10-21 10:00:00"
    assert parcel.events[-1]["text"] == "合成测试：快递员正在派送"
    assert parcel.order_events[-1]["text"] == "合成测试：您的订单已完成"
    assert len(calls) == 3  # No redundant second logistics query per order.


def test_blank_status_transport_nodes_are_preserved_by_physical_description():
    trace = modern_detail()
    trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"] = [
        {"content": "合成测试：快件到达分拣中心", "creationTime": "2026-10-21 08:00:00", "status": "", "statusName": ""},
        {"content": "合成测试：支付成功", "creationTime": "2026-10-20 08:00:00", "status": "", "statusName": ""},
    ]
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], trace)
    parcel = provider.sync(MODERN_CREDENTIALS).parcels[0]
    assert parcel.status == "in_transit" and len(parcel.events) == len(parcel.order_events) == 1
    assert "分拣中心" in parcel.events[0]["text"]
    assert "支付成功" in parcel.order_events[0]["text"]


@pytest.mark.parametrize("text,expected", [
    ("合成测试：配送失败，退回驿站", "exception"),
    ("合成测试：已签收，放在快递柜", "pending"),
    ("合成测试：收件人已领取包裹", "collected"),
])
def test_real_transport_nodes_keep_exception_and_explicit_pickup_distinct(text, expected):
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], modern_detail(text=text))
    parcel = provider.sync(MODERN_CREDENTIALS).parcels[0]
    assert parcel.status == expected and parcel.events[-1]["text"] == text
    assert bool(parcel.collected_at) is (expected == "collected")


def test_warehouse_processing_does_not_turn_delivery_promise_into_transport():
    trace = modern_detail()
    trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"] = [{
        "Content": "合成测试：仓库处理中，预计今日配送", "CreationTime": "2026-10-21 10:00:00", "Status": "0002", "StatusName": "仓库处理中",
    }]
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], trace)
    parcel = provider.sync(MODERN_CREDENTIALS).parcels[0]
    assert parcel.status == "unknown" and not parcel.events
    assert len(parcel.order_events) == 1


@pytest.mark.parametrize("mode", ["pc", "pc_html", "wq"])
@pytest.mark.parametrize("deletion", ["Max-Age=0", "Expires=Thu, 01 Jan 1970 00:00:00 GMT"])
def test_sync_persists_final_jar_without_reviving_deleted_cookies(mode, deletion):
    """Exercise real HTTPX CookieJar response handling on each sync route."""
    credentials = {
        "cookies": {"thor": "SYNTHETIC_OLD_TOKEN", "pin": "SYNTHETIC_USER", "retired": "SYNTHETIC_RETIRED", "keep": "SYNTHETIC_KEEP"},
        "owner": "合成家庭成员", "query_mode": mode, "date_range": "1",
        "pc_mode": True, "metadata": {"synthetic": True},
    }

    def handle(request):
        assert "retired=SYNTHETIC_RETIRED" in request.headers["cookie"]
        headers = [
            ("set-cookie", "retired=; Domain=.jd.com; Path=/; " + deletion),
            ("set-cookie", "thor=SYNTHETIC_REFRESHED_TOKEN; Domain=.jd.com; Path=/; Max-Age=3600; Secure; HttpOnly"),
        ]
        if mode == "pc_html":
            assert request.url.host == "order.jd.com"
            return httpx.Response(200, text=pc_list(empty=True), headers=headers)
        if mode == "pc":
            assert request.url.params["functionId"] == "pcorder_center_list"
            return httpx.Response(200, json={"success": True, "data": {"orderList": [], "totalNum": 0}}, headers=headers)
        assert request.url.host == "wq.jd.com"
        return httpx.Response(200, json={"retcode": 0, "orderList": [], "totalNum": 0}, headers=headers)

    result = JdProvider(transport=httpx.MockTransport(handle), request_interval=0).sync(credentials)
    final = SimpleCookie(); final.load(result.credentials["cookie"])
    assert "retired" not in final
    assert final["thor"].value == "SYNTHETIC_REFRESHED_TOKEN"
    assert final["keep"].value == "SYNTHETIC_KEEP"
    assert "cookies" not in result.credentials
    assert {key: result.credentials[key] for key in ("owner", "query_mode", "date_range", "pc_mode", "metadata")} == {
        key: credentials[key] for key in ("owner", "query_mode", "date_range", "pc_mode", "metadata")
    }
    assert credentials["cookies"]["retired"] == "SYNTHETIC_RETIRED"


def test_delivery_request_to_prepare_signing_is_still_in_transit():
    from app.providers.jd import _status
    assert _status("合成测试：您的订单正在派送中，请您准备签收") == "in_transit"
    assert _status("合成测试：已签收，放在快递柜") == "pending"


@pytest.mark.parametrize("text", [
    "合成测试：您的快件已在代收点取出签收，如遇问题请联系合成客服。",
    "合成测试：您的订单已由【本人签收】。如有疑问请联系合成客服。",
])
def test_latest_explicit_pickup_beats_old_transport_and_survives_storage(tmp_path, text):
    from app.storage import Store

    trace = modern_detail()
    trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"] = [
        {"Content": text, "CreationTime": "2026-10-22 18:00:00", "Status": "", "StatusName": ""},
        {"Content": "合成测试：配送提示，保留无时间节点", "CreationTime": "", "Status": "", "StatusName": ""},
        {"Content": "合成测试：正在派送，请准备签收", "CreationTime": "2026-10-22 12:00:00", "Status": "0006", "StatusName": "派送中"},
        {"Content": "合成测试：已揽收", "CreationTime": "2026-10-21 12:00:00", "Status": "0004", "StatusName": "已揽收"},
        {"Content": "合成测试：您的订单已完成", "CreationTime": "2026-10-22 19:00:00", "Status": "", "StatusName": "已完成"},
    ]
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order(status="已完成")], "totalNum": 1}}], trace)
    result = provider.sync(MODERN_CREDENTIALS)
    parcel = result.parcels[0]
    assert parcel.status == "collected" and parcel.collected_at == "2026-10-22 18:00:00"
    assert parcel.events[-1]["text"] == text
    assert parcel.order_events[-1]["text"] == "合成测试：您的订单已完成"
    store = Store(tmp_path / "synthetic-store")
    try:
        account_id = store.add_account("jd", "合成京东账号")["id"]
        assert store.success(account_id, result)
        merged = store.parcels()[0]
        assert merged["status"] == "collected" and merged["collected_at"] == parcel.collected_at
        assert merged["events"][0]["text"] == text
    finally:
        store.db.close()


@pytest.mark.parametrize("text", [
    "合成测试：您的快件已在代收点签收。",
    "合成测试：您的订单已由【代收点代收签收】。",
    "合成测试：您的订单已由【非本人签收】。",
    "合成测试：快件尚未在代收点取出签收。",
    "合成测试：请到代收点取出签收。",
    "合成测试：正在派送，请准备本人签收。",
    "合成测试：等待本人签收。",
])
def test_station_signature_or_unfinished_personal_signature_is_not_pickup(text):
    from app.providers.jd import _status

    assert _status(text) != "collected"


def test_latest_event_uses_actual_time_instead_of_iso_lexical_order():
    trace = modern_detail()
    trace["multiPackageTrackInfoList"][0]["trackGroupInfo"]["orderTrackShowList"] = [
        {"Content": "合成测试：已由【本人签收】", "CreationTime": "2026-10-22T05:00:00+00:00", "Status": "", "StatusName": ""},
        {"Content": "合成测试：正在派送，请准备签收", "CreationTime": "2026-10-22T12:30:00+08:00", "Status": "0006", "StatusName": "派送中"},
    ]
    provider, _ = modern_provider([{"success": True, "data": {"orderList": [modern_order()], "totalNum": 1}}], trace)
    parcel = provider.sync(MODERN_CREDENTIALS).parcels[0]
    assert parcel.status == "collected" and parcel.collected_at == "2026-10-22T05:00:00+00:00"

@pytest.mark.parametrize('failure', [503, 'schema', 'timeout'])
def test_pc_trusted_rotation_survives_later_query_error_without_failed_response_cookie(failure):
    from app.providers.jd import _QUERY_RENEWAL
    calls=[]
    original={**MODERN_CREDENTIALS, 'owner':'合成测试家人', 'phone':'SYNTHETIC_NOT_A_REAL_PHONE'}
    def handle(request):
        calls.append(request)
        if len(calls)==1:
            return httpx.Response(200,json={'success':True,'data':{'orderList':[modern_order()],'totalNum':1}},headers={'Set-Cookie':'thor=SYNTHETIC_TRUSTED_ROTATION; Domain=.jd.com; Path=/; Secure; HttpOnly'})
        assert 'thor=SYNTHETIC_TRUSTED_ROTATION' in request.headers['cookie']
        if failure=='timeout':raise httpx.ReadTimeout('SYNTHETIC_PRIVATE_ERROR',request=request)
        if failure=='schema':return httpx.Response(200,text='<html>SYNTHETIC_UNKNOWN_DETAIL</html>')
        return httpx.Response(failure,text='SYNTHETIC_PRIVATE_ERROR',headers={'Set-Cookie':'thor=SYNTHETIC_FAILED_RESPONSE_COOKIE; Domain=.jd.com; Path=/; Secure'})
    provider=JdProvider(transport=httpx.MockTransport(handle),request_interval=0)
    if failure == 'schema':
        result = provider.sync(original)
        assert not result.complete and len(calls) == 2
        assert 'SYNTHETIC_TRUSTED_ROTATION' in result.credentials['cookie']
        assert result.credentials['owner'] == original['owner']
        assert _QUERY_RENEWAL.get() is None
        return
    with pytest.raises(ProviderError) as raised:provider.sync(original)
    error=raised.value
    assert error.kind in {'network','schema'} and len(calls)==2
    assert 'SYNTHETIC_TRUSTED_ROTATION' in error.credentials_update['cookie']
    assert 'SYNTHETIC_FAILED_RESPONSE_COOKIE' not in error.credentials_update['cookie']
    assert error.credentials_update['owner']==original['owner'] and error.credentials_update['phone']==original['phone']
    assert 'SYNTHETIC_TRUSTED_ROTATION' not in repr(original)
    assert 'SYNTHETIC' not in error.message and 'cookie' not in error.jd_diagnostic
    assert _QUERY_RENEWAL.get() is None


@pytest.mark.parametrize('failure,kind', [(401,'auth'),(403,'verification'),('json_auth','auth'),('json_verify','verification')])
def test_pc_does_not_force_rotated_session_through_explicit_auth_or_verification(failure,kind):
    calls=[]
    def handle(request):
        calls.append(request)
        if len(calls)==1:
            return httpx.Response(200,json={'success':True,'data':{'orderList':[modern_order()],'totalNum':1}},headers={'Set-Cookie':'thor=SYNTHETIC_TRUSTED_ROTATION; Domain=.jd.com; Path=/; Secure'})
        if isinstance(failure,int):return httpx.Response(failure,text='SYNTHETIC_PRIVATE_BODY')
        return httpx.Response(200,text='<html><title>'+('欢迎登录京东' if failure=='json_auth' else '京东验证')+'</title></html>')
    provider=JdProvider(transport=httpx.MockTransport(handle),request_interval=0)
    with pytest.raises(ProviderError) as raised:provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind==kind and not hasattr(raised.value,'credentials_update')


@pytest.mark.parametrize('header', [
    'thor=SYNTHETIC_FOREIGN; Domain=.attacker.invalid; Path=/; Secure',
    'thor=; Domain=.jd.com; Path=/; Secure',
    'thor=deleted; Domain=.jd.com; Path=/; Max-Age=0; Secure',
    'thor=SYNTHETIC_NARROW_PATH; Domain=.jd.com; Path=/private; Secure',
])
def test_pc_failure_rotation_rejects_foreign_empty_deleted_and_narrow_path_ticket(header):
    provider=JdProvider(transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'success':True},headers={'Set-Cookie':header})),request_interval=0)
    with pytest.raises(ProviderError) as raised:provider.sync(MODERN_CREDENTIALS)
    assert raised.value.kind=='schema' and not hasattr(raised.value,'credentials_update')


def test_pc_failure_rotation_can_be_saved_by_existing_store_cas_without_touching_parcels(tmp_path):
    from app.storage import Store
    from app.providers.base import Parcel,SyncResult
    provider=JdProvider(transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'success':True},headers={'Set-Cookie':'thor=SYNTHETIC_TRUSTED_ROTATION; Domain=.jd.com; Path=/; Secure'})),request_interval=0)
    store=Store(tmp_path)
    try:
        aid=store.add_account('jd','合成测试账号')['id'];store.save_credentials(aid,MODERN_CREDENTIALS)
        version=store.account(aid)['credentials_version']
        store.success(aid,SyncResult([Parcel(source_id='SYNTHETIC_SOURCE',tracking_number='SYNTHETIC_WAYBILL',status='pending',pickup_code='SYNTHETIC_CODE')]),expected_version=version)
        before=store.query('SELECT payload FROM source_parcels WHERE account_id=?',(aid,))[0]['payload']
        with pytest.raises(ProviderError) as raised:provider.sync(MODERN_CREDENTIALS)
        error=raised.value
        assert store.failure(aid,error.kind,error.message,expected_version=version,credentials_update=error.credentials_update)
        assert 'SYNTHETIC_TRUSTED_ROTATION' in store.account(aid,secret=True)['credentials']['cookie']
        assert store.account(aid)['credentials_version']==version
        assert store.query('SELECT payload FROM source_parcels WHERE account_id=?',(aid,))[0]['payload']==before
        store.save_credentials(aid,{**MODERN_CREDENTIALS,'cookie':'thor=SYNTHETIC_NEW_USER_AUTHORIZATION'})
        assert not store.failure(aid,error.kind,error.message,expected_version=version,credentials_update=error.credentials_update)
        assert 'SYNTHETIC_NEW_USER_AUTHORIZATION' in store.account(aid,secret=True)['credentials']['cookie']
    finally:store.db.close()

@pytest.mark.parametrize('status', ['待收货','等待收货','已发货','配送中','派送中','待取件','待自提','出库中'])
def test_explicit_active_orders_are_read_first_but_completed_and_unknown_still_read(status):
    completed=modern_order('SYNTHETIC_OLD_COMPLETED',status='已完成',show_track=False)
    unknown=modern_order('SYNTHETIC_UNKNOWN_ORDER',status='状态待核对')
    first=modern_order('SYNTHETIC_ACTIVE_FIRST',status=status)
    second=modern_order('SYNTHETIC_ACTIVE_SECOND',status='待收货')
    rows=[completed,first,unknown,second]
    original=json.dumps(rows,ensure_ascii=False,sort_keys=True)
    provider,calls=modern_provider([{'success':True,'data':{'orderList':rows,'totalNum':4}}])
    result=provider.sync(MODERN_CREDENTIALS)
    read=[q.url.params['orderid'] for q in calls if q.url.host=='details.jd.com']
    assert read==['SYNTHETIC_ACTIVE_FIRST','SYNTHETIC_ACTIVE_SECOND','SYNTHETIC_OLD_COMPLETED','SYNTHETIC_UNKNOWN_ORDER']
    assert result.complete and len(result.parcels)==4
    assert {p.order_id for p in result.parcels}=={r['orderId'] for r in rows}
    assert json.dumps(rows,ensure_ascii=False,sort_keys=True)==original


def test_business_completion_with_past_active_phrase_does_not_jump_read_priority():
    from app.providers.jd import _active_orders_first, _modern_order
    rows={'old':_modern_order(modern_order('SYNTHETIC_OLD',status='已发货后订单已完成')),
          'new':_modern_order(modern_order('SYNTHETIC_NEW',status='配送中')),
          'other':_modern_order(modern_order('SYNTHETIC_OTHER',status='订单已完成'))}
    assert [r['orderId'] for r in _active_orders_first(rows)]==['SYNTHETIC_NEW','SYNTHETIC_OLD','SYNTHETIC_OTHER']


@pytest.mark.parametrize('header,expected', [
    ('__jda=SYNTHETIC.111.222.333.444.5; Domain=.jd.com; Path=/; Secure','SYNTHETIC.111.222.333.444.5'),
    ('__jda=deleted; Domain=.jd.com; Path=/; Max-Age=0; Secure',''),
    ('__jda=SYNTHETIC_FOREIGN; Domain=.attacker.invalid; Path=/; Secure','SYNTHETIC.OLD.FULL.UUID'),
])
def test_later_pc_api_request_uses_current_full_uuid_and_honors_server_deletion(header,expected):
    calls=[];html='<html>'+''.join('<input type="hidden" id="'+key+'" value="SYNTHETIC_VALUE">' for key in ('orderStatus','orderType','orderStoreId','pickDate'))+'</html>'
    def handle(request):
        calls.append(request)
        if request.url.host=='details.jd.com':return httpx.Response(200,text=html)
        function=request.url.params['functionId']
        if function=='pcorder_center_list':
            body=json.loads(parse_qs(request.content.decode())['body'][0])
            if body['page']==1:
                assert request.url.params['uuid']=='SYNTHETIC.OLD.FULL.UUID'
                return httpx.Response(200,json={'success':True,'data':{'orderList':[modern_order('SYNTHETIC_PAGE_ONE')],'totalNum':2,'hasNext':True}},headers={'Set-Cookie':header})
            assert request.url.params['uuid']==expected
            return httpx.Response(200,json={'success':True,'data':{'orderList':[modern_order('SYNTHETIC_PAGE_TWO')],'totalNum':2,'hasNext':False}})
        assert request.url.params['uuid']==expected
        return httpx.Response(200,json=modern_detail())
    credentials={**MODERN_CREDENTIALS,'cookies':{**MODERN_CREDENTIALS['cookies'],'__jda':'SYNTHETIC.OLD.FULL.UUID'}}
    result=JdProvider(transport=httpx.MockTransport(handle),request_interval=0).sync(credentials)
    assert result.complete and len(result.parcels)==2
    assert credentials['cookies']['__jda']=='SYNTHETIC.OLD.FULL.UUID'
