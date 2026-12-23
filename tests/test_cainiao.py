"""Synthetic fixtures only: no production cookies, phones or tracking numbers."""
import hashlib
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.cainiao import CainiaoProvider, COUNT, PDS_LIST, RELATIONS, parse_parcel


CREDS = {"cookies": {"cookie2": "SYNTHETIC_SESSION", "_m_h5_tk": "synthetic_9999999999999"}}


def ok(data, headers=None):
    return httpx.Response(200, json={"ret": ["SUCCESS::调用成功"], "data": data}, headers=headers)


def parcel(**changes):
    item = {"packageId": "SYNTHETIC-ID-1", "mailNo": "SYNTHETIC-TRACK-1",
            "logisticsStatus": "TRANSPORT", "partnerName": "测试快递"}
    item.update(changes)
    return item


def provider(handler):
    return CainiaoProvider(transport=httpx.MockTransport(handler), now=lambda: 1000.0, sleep=lambda _: None)


def test_proxy_signature_is_pending_and_needsms_is_never_pickup_code():
    p, notes = parse_parcel(parcel(logisticsStatus="AGENT_SIGN", signedDate="2026-10-21 12:00:00",
                                  packageStation={"stationId": "synthetic-station", "authCode": "NEEDSMS"}))
    assert p.status == "pending"
    assert p.pickup_code == ""
    assert p.collected_at == ""
    assert any("NEEDSMS" in note for note in notes)


def test_needsms_fallback_is_real_code_but_zero_boolean_placeholders_are_not():
    p, _ = parse_parcel(parcel(logisticsStatus="SIGN", packageStation={"stationId": "test", "authCode": "needSms"},
                              feature={"stationOrderPickUpCode": "SYN-2-3"}))
    assert (p.status, p.pickup_code) == ("pending", "SYN-2-3")
    p, _ = parse_parcel(parcel(packageStation={"authCode": False, "showPickupCode": "true"}, signedDate=False))
    assert p.pickup_code == ""
    assert p.status == "in_transit"


def test_cainiao_alt_code_survives_missing_primary_and_empty_serialized_feature():
    parsed, _ = parse_parcel(parcel(
        logisticsStatus="AGENT_SIGN", packageStation={"stationId": "synthetic-station"},
        featureObj={"stationOrderPickUpCode": "SYN-4-51"},
        feature=json.dumps({"stationOrderPickUpCode": ""})))
    assert parsed.status == "pending" and parsed.pickup_code == "SYN-4-51"


def test_cainiao_conflicting_alt_codes_and_taken_codes_are_not_used():
    raw = parcel(
        logisticsStatus="AGENT_SIGN",
        packageStation={"stationId": "synthetic-station", "showPickupCode": "SYN-1"},
        feature={"stationOrderPickUpCode": "SYN-2"})
    parsed, _ = parse_parcel(raw)
    assert not parsed.pickup_code
    raw["isPickedUp"] = True
    parsed, _ = parse_parcel(raw)
    assert parsed.status == "collected" and not parsed.pickup_code


def test_actual_collected_overrides_old_code_and_proxy_sign_remains_pending():
    p, _ = parse_parcel(parcel(logisticsStatus="SIGN", isPickedUp=True,
                              packageStation={"stationId": "test", "authCode": "OLD-CODE"},
                              signedDate="2026-10-21 13:00:00"))
    assert p.status == "collected" and p.pickup_code == ""
    p, _ = parse_parcel(parcel(logisticsStatus="SIGN", isAgentSign=True,
                              packageStation={"stationId": "test"}))
    assert p.status == "pending"


def test_transport_signed_boolean_cannot_override_station_pickup_evidence():
    p, _ = parse_parcel(parcel(logisticsStatus="SIGN", isSigned=True,
                              packageStation={"stationId": "test", "authCode": "SYNTHETIC-PICKUP"}))
    assert p.status == "pending" and p.pickup_code == "SYNTHETIC-PICKUP"
    p, notes = parse_parcel(parcel(logisticsStatus="SIGN", isSigned=True,
                                  packageStation={"stationId": "test"}))
    assert p.status == "unknown" and not p.collected_at and notes


def test_real_final_signature_is_independent_of_needsms_code_visibility():
    p, notes = parse_parcel(parcel(logisticsStatus="SIGN", signedDate="2026-10-20 10:00:00",
                                  lastLogisticDetail="[自提柜]已签收，签收人凭取货码签收",
                                  packageStation={"stationId": "synthetic-station", "authCode": "NEEDSMS"}))
    assert p.status == "collected" and not p.pickup_code and p.collected_at == "2026-10-20 10:00:00"
    assert not any("取走证据" in note for note in notes)


def test_courier_origin_pickup_text_is_not_recipient_collection():
    p, _ = parse_parcel(parcel(logisticsStatus="TRANSPORT", lastLogisticDetail="合成快递员已取件，运输中"))
    assert p.status == "in_transit"
    p, _ = parse_parcel(parcel(logisticsStatus="AGENT_SIGN", lastLogisticDetail="快递员已取件",
                              packageStation={"stationId": "test", "authCode": "SYNTHETIC-CODE"}))
    assert p.status == "pending"


def test_ambiguous_station_sign_is_unknown_without_claiming_collection():
    p, warnings = parse_parcel(parcel(logisticsStatus="SIGN", signedDate="2026-10-21 10:00:00",
                                     packageStation={"stationId": "synthetic-station"}))
    assert p.status == "unknown" and not p.collected_at
    assert warnings


def test_mapping_preserves_family_title_location_and_last_trace():
    p, _ = parse_parcel(parcel(receiverTel="SYNTHETIC-PHONE", packageItem=[{"itemTitle": "测试商品"}],
                              packageStation={"stationName": "测试驿站", "authCode": "SYN-1"},
                              lastLogisticDetail="合成测试轨迹"), {"SYNTHETIC-PHONE": "测试家人"})
    assert (p.owner, p.title, p.location) == ("测试家人", "测试商品", "测试驿站")
    assert p.events[-1]["description"] == "合成测试轨迹"


def test_real_schema_shape_serialized_feature_featureobj_and_timestamps():
    p, _ = parse_parcel(parcel(logisticsStatus="AGENT_SIGN", receiverName="合成收件人",
                              feature=json.dumps({"stationOrderPickUpCode": "SYNTHETIC-CODE"}),
                              featureObj={"bindingRemark": "合成家人备注"},
                              packageStation={"stationId": "test", "authCode": "NEEDSMS", "guiAddrR": "合成柜机位置"},
                              logisticsGmtModified="2026-10-21 16:00:00", lastLogisticDetail="合成轨迹"))
    assert p.status == "pending" and p.pickup_code == "SYNTHETIC-CODE"
    assert p.owner == "合成家人备注" and p.location == "合成柜机位置"
    assert p.updated_at == "2026-10-21 16:00:00"
    assert p.events[-1]["time"] == p.updated_at


def test_generic_record_edit_time_does_not_date_a_logistics_summary():
    p, _ = parse_parcel(parcel(
        lastLogisticDetail="合成测试：历史物流摘要，没有对应事件时间",
        gmtModified="2026-10-22 10:00:00",
        traceList=[{"time": "2026-08-20 08:00:00", "desc": "合成测试：八月揽收事件"}],
    ))
    assert p.events[0]["time"] == "2026-08-20 08:00:00"
    assert p.events[-1]["time"] == ""
    assert p.updated_at == ""


def test_summary_uses_its_logistics_time_even_when_record_was_edited_later():
    p, _ = parse_parcel(parcel(
        lastLogisticDetail="合成测试：八月物流事件",
        lastLogisticTime="2026-08-21 09:00:00", gmtModified="2026-10-22 10:00:00",
    ))
    assert p.events[-1]["time"] == p.updated_at == "2026-08-21 09:00:00"


@pytest.mark.parametrize("text", [
    "合成：代收点已投递，收件人凭取件码在合成驿站领取",
    "合成：快件已签收，驿站代收，请领取", "合成：快件已签收，暂存合成柜机",
])
def test_explicit_waiting_does_not_require_a_visible_pickup_code(text):
    p, _ = parse_parcel(parcel(logisticsStatus="SIGN", lastLogisticDetail=text,
                              lastLogisticTime="2026-05-03 08:00:00", signedDate="2026-05-03 08:00:00",
                              packageStation={"stationId":"SYNTHETIC_STATION","authCode":"NEEDSMS"}))
    assert p.status == "pending" and not p.pickup_code and not p.collected_at
    assert p.events[-1]["time"] == p.updated_at == "2026-05-03 08:00:00"


@pytest.mark.parametrize("text,expected", [
    ("合成：快递员已取走包裹，正在运输","in_transit"),
    ("合成：配送员已领取包裹，继续派送","in_transit"),
    ("合成：尚未本人签收，请等待","unknown"),
    ("合成：等待本人取走","unknown"),
    ("合成：交易成功，订单已完成","unknown"),
])
def test_courier_negation_and_order_completion_never_become_cainiao_collection(text,expected):
    p, _ = parse_parcel(parcel(logisticsStatus="SIGN", lastLogisticDetail=text,lastLogisticTime="2026-05-03 08:00:00"))
    assert p.status == expected and not p.collected_at


def test_unqualified_carrier_pickup_keeps_its_transport_scope_without_faking_a_stage():
    from app.providers.cainiao import carrier_event_status
    from app.providers.pinduoduo import transport_state_event
    p, _ = parse_parcel(parcel(logisticsStatus="TRANSPORT",lastLogisticDetail="合成：快件已取件",lastLogisticTime="2026-05-03 08:00:00"))
    assert p.status == "in_transit" and p.events[-1]["state_scope"] == "courier_collection"
    assert "stage_origin" not in p.events[-1]
    assert transport_state_event(p.events)["status"] == "in_transit"
    assert carrier_event_status({"text":"合成：本人已取件"},"TRANSPORT",False) == "collected"
    assert carrier_event_status({"text":"合成：快件已取件"},"SIGN",True) == "collected"


@pytest.mark.parametrize('field', ['isCollected','isPickedUp','station.isPickedUp'])
def test_current_native_pickup_keeps_a_typed_basis_without_inventing_a_pickup_time(field):
    raw=parcel(logisticsStatus='AGENT_SIGN',lastLogisticDetail='合成：驿站代收，待取件',
               lastLogisticTime='2026-05-03 08:00:00',signedDate='2026-05-03 07:00:00',
               packageStation={'stationId':'SYNTHETIC_STATION','authCode':'SYNTHETIC-OLD-CODE'})
    if field.startswith('station.'): raw['packageStation']['isPickedUp']=True
    else: raw[field]=True
    p,_=parse_parcel(raw)
    assert p.status=='collected' and p.completion_basis=='native_pickup' and not p.pickup_code
    assert p.collected_at=='' and p.updated_at=='2026-05-03 08:00:00'
    assert len(p.events)==1 and p.events[0]['description']==raw['lastLogisticDetail']


def test_no_native_basis_is_inferred_from_old_status_or_a_carrier_signature():
    p,_=parse_parcel(parcel(logisticsStatus='SIGN',lastLogisticDetail='合成：包裹已签收',lastLogisticTime='2026-05-03 08:00:00'))
    assert p.status=='collected' and not p.completion_basis


def test_failed_logistics_status_is_exception_not_in_transit():
    p, _ = parse_parcel(parcel(logisticsStatus="FAILED"))
    assert p.status == "exception"


def test_mtop_refreshes_token_resigns_and_exports_refreshed_cookie():
    count_requests = []

    def handler(request):
        api = request.url.params["api"]
        if api == COUNT:
            count_requests.append(request)
            if len(count_requests) == 1:
                return httpx.Response(200, json={"ret": ["FAIL_SYS_TOKEN_EXOIRED::令牌过期"]},
                                      headers={"Set-Cookie": "_m_h5_tk=refreshed_9999999999999; Domain=.taobao.com; Path=/"})
            data = request.url.params["data"]
            expected = hashlib.md5(f"refreshed&1000000&12574478&{data}".encode()).hexdigest()
            assert request.url.params["sign"] == expected
            return ok({"result": {"totalCount": 0}})
        return ok({"packages": [], "currentPage": 1, "totalPage": 0, "totalCount": 0})

    result = provider(handler).sync(CREDS)
    assert result.complete and result.parcels == []
    assert len(count_requests) == 2
    assert result.credentials["cookies"]["_m_h5_tk"].startswith("refreshed_")
    assert any(c["name"] == "_m_h5_tk" for c in result.credentials["cookie_jar"])


@pytest.mark.parametrize("ret, kind", [
    ("FAIL_SYS_SESSION_EXPIRED::session失效", "auth_expired"),
    ("FAIL_SYS_TRAFFIC_LIMIT::限流", "rate_limited"),
    ("FAIL_SYS_ILLEGAL_ACCESS::验证", "verification_required"),
])
def test_errors_never_become_successful_empty_lists(ret, kind):
    def handler(request):
        return httpx.Response(200, json={"ret": [ret], "data": {}})
    with pytest.raises(ProviderError) as caught:
        provider(handler).sync(CREDS)
    assert caught.value.kind == kind
    assert "SYNTHETIC_SESSION" not in caught.value.message


def test_network_failure_is_classified_without_exposing_request_url_or_secrets():
    def handler(request):
        raise httpx.ConnectTimeout("Synthetic connection failure", request=request)
    with pytest.raises(ProviderError) as caught:
        provider(handler).sync(CREDS)
    assert caught.value.kind == "network_error"
    assert "SYNTHETIC_SESSION" not in caught.value.message


def test_success_without_package_list_is_not_valid_empty_result():
    def handler(request):
        return ok({})
    with pytest.raises(ProviderError) as caught:
        provider(handler).sync(CREDS)
    assert caught.value.kind == "upstream_error"


def test_positive_count_with_explicit_empty_list_is_rejected():
    def handler(request):
        if request.url.params["api"] == COUNT:
            return ok({"result": {"totalCount": 1}})
        return ok({"packages": [], "currentPage": 1, "totalPage": 0})
    with pytest.raises(ProviderError) as caught:
        provider(handler).sync(CREDS)
    assert caught.value.kind == "pagination"


def test_real_numeric_result_count_with_empty_list_is_rejected():
    def handler(request):
        if request.url.params["api"] == COUNT:
            return ok({"result": 1})
        return ok({"packages": [], "currentPage": 1, "totalPage": 0})
    with pytest.raises(ProviderError) as caught:
        provider(handler).sync(CREDS)
    assert caught.value.kind == "pagination"


def test_cookie_domain_metadata_prevents_wrong_host_token_and_duplicate_broad_cookie():
    credentials = {"cookies": {"_m_h5_tk": "wrong_flat_9999999999999"}, "cookie_jar": [
        {"name": "_m_h5_tk", "value": "wrong_login_9999999999999", "domain": "login.taobao.com", "path": "/"},
        {"name": "_m_h5_tk", "value": "correct_9999999999999", "domain": ".taobao.com", "path": "/"},
    ]}
    p = provider(lambda request: ok({}))
    with p._client(credentials) as client:
        assert p._token(client) == "correct"
        assert sum(c.name == "_m_h5_tk" for c in client.cookies.jar) == 2


def test_full_pagination_and_family_remarks():
    pages = []

    def handler(request):
        api = request.url.params["api"]
        if api == COUNT:
            return ok({"result": {"totalCount": 2}})
        if api == RELATIONS:
            return ok({"result": [{"mobile": "SYNTHETIC-PHONE", "remark": "测试家人"}]})
        assert api == PDS_LIST
        page = json.loads(request.url.params["data"])["currentPage"]
        pages.append(page)
        return ok({"packages": [parcel(packageId=f"SYNTHETIC-ID-{page}", mailNo=f"SYNTHETIC-TRACK-{page}",
                                       receiverTel="SYNTHETIC-PHONE")],
                   "currentPage": page, "totalPage": 2, "totalCount": 2})

    result = provider(handler).sync(CREDS)
    assert pages == [1, 2]
    assert len(result.parcels) == 2
    assert all(p.owner == "测试家人" for p in result.parcels)


@pytest.mark.parametrize("mode", ["missing_page", "repeated_page", "count_mismatch", "too_many_pages", "changed_pages", "bad_metadata"])
def test_incomplete_or_changing_pagination_fails_instead_of_partial_success(mode):
    def handler(request):
        api = request.url.params["api"]
        if api == COUNT:
            return ok({})
        page = json.loads(request.url.params["data"])["currentPage"]
        rows = [parcel(packageId=f"SYNTHETIC-ID-{page}")]
        data = {"packages": rows, "currentPage": page, "totalPage": 2}
        if mode == "missing_page" and page == 2:
            data["packages"] = []
        if mode == "repeated_page" and page == 2:
            data["packages"] = [parcel(packageId="SYNTHETIC-ID-1")]
        if mode == "count_mismatch":
            data["totalCount"] = 9
        if mode == "too_many_pages":
            data["totalPage"] = 21
        if mode == "changed_pages" and page == 2:
            data["totalPage"] = 3
        if mode == "bad_metadata":
            del data["totalPage"]
        return ok(data)
    with pytest.raises(ProviderError) as caught:
        provider(handler).sync(CREDS)
    assert caught.value.kind == "pagination"


def test_qr_login_uses_post_completion_cookies_and_auth_verification():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.host, request.url.path))
        if request.url.path.endswith("generate.do"):
            return httpx.Response(200, json={"content": {"data": {"t": 123, "ck": "SYNTHETIC-CK", "codeContent": "https://synthetic-qr.invalid/token"}}},
                                  headers={"Set-Cookie": "cookie2=SYNTHETIC-PRELOGIN; Domain=.taobao.com; Path=/"})
        if request.url.path.endswith("query.do"):
            assert request.method == "POST"
            form = parse_qs(request.content.decode())
            assert form["t"] == ["123"] and form["ck"] == ["SYNTHETIC-CK"]
            assert "cookie2=SYNTHETIC-PRELOGIN" in request.headers["cookie"]
            return httpx.Response(200, json={"content": {"data": {"qrCodeStatus": "CONFIRMED",
                                                                 "asyncUrls": ["https://login.taobao.com/synthetic-complete"]}}})
        if request.url.path == "/synthetic-complete":
            return httpx.Response(302, headers={"Location": "/synthetic-finish", "Set-Cookie": "unb=SYNTHETIC-USER; Domain=.taobao.com; Path=/"})
        if request.url.path == "/synthetic-finish":
            return httpx.Response(200, headers={"Set-Cookie": "sgcookie=SYNTHETIC-SG; Domain=.taobao.com; Path=/"})
        assert request.url.params["api"] == COUNT
        assert "sgcookie=SYNTHETIC-SG" in request.headers["cookie"]
        return ok({})

    p = provider(handler)
    generated = p.start_qr()
    assert "credentials" not in generated
    result = p.poll_qr(generated["challenge_id"])
    assert result["status"] == "confirmed"
    assert result["credentials"]["cookies"]["sgcookie"] == "SYNTHETIC-SG"
    assert ("GET", "login.taobao.com", "/synthetic-finish") in calls
    assert p.poll_qr(generated["challenge_id"])["status"] == "confirmed"


def test_qr_confirmed_without_working_session_requires_verification():
    def handler(request):
        if request.url.path.endswith("generate.do"):
            return httpx.Response(200, json={"content": {"data": {"t": 1, "ck": "SYN", "codeContent": "SYN"}}})
        if request.url.path.endswith("query.do"):
            return httpx.Response(200, json={"content": {"data": {"qrCodeStatus": "CONFIRMED"}}})
        if request.url.host == "login.taobao.com":
            return httpx.Response(200)
        return httpx.Response(200, json={"ret": ["FAIL_SYS_SESSION_EXPIRED::synthetic"]})
    p = provider(handler)
    result = p.poll_qr(p.start_qr()["challenge_id"])
    assert result["status"] == "verification_required"
    assert "credentials" not in result


def test_qr_untrusted_completion_hosts_and_redirects_are_never_requested():
    called = []
    def handler(request):
        called.append(request.url.host)
        if request.url.path.endswith("generate.do"):
            return httpx.Response(200, json={"content": {"data": {"t": 1, "ck": "SYN", "codeContent": "SYN"}}})
        if request.url.path.endswith("query.do"):
            return httpx.Response(200, json={"content": {"data": {"qrCodeStatus": "CONFIRMED", "asyncUrls": [
                "http://127.0.0.1/private", "https://evil.invalid/exfiltrate", "https://login.taobao.com/safe"]}}})
        if request.url.path == "/safe":
            return httpx.Response(302, headers={"Location": "https://evil.invalid/redirect"})
        return ok({})
    p = provider(handler)
    result = p.poll_qr(p.start_qr()["challenge_id"])
    assert result["status"] == "confirmed"
    assert "evil.invalid" not in called and "127.0.0.1" not in called


def test_qr_expiration_uses_local_clock():
    now = [1000.0]
    def handler(request):
        return httpx.Response(200, json={"content": {"data": {"t": 1, "ck": "SYN", "codeContent": "SYN"}}})
    p = CainiaoProvider(transport=httpx.MockTransport(handler), now=lambda: now[0], sleep=lambda _: None)
    generated = p.start_qr()
    now[0] += 301
    assert p.poll_qr(generated["challenge_id"])["status"] == "expired"


def identity_login_handler(cookie_headers, *, authenticated=True):
    calls = []
    def handler(request):
        calls.append((request.method, request.url.host, request.url.path))
        if request.url.path.endswith("generate.do"):
            return httpx.Response(200, json={"content": {"data": {"t": 1, "ck": "SYNTHETIC_CK", "codeContent": "SYNTHETIC_QR"}}})
        if request.url.path.endswith("query.do"):
            # Names/numbers elsewhere in a login envelope are not an invented
            # bound-mobile or recipient identity contract.
            return httpx.Response(200, json={"content": {"data": {"qrCodeStatus": "CONFIRMED",
                "phone": "19900000000", "nick": "合成不受支持字段", "receiverTel": "19900000001"}}})
        if request.url.host == "login.taobao.com":
            return httpx.Response(200, headers=[("set-cookie", value) for value in cookie_headers])
        assert request.url.params["api"] == COUNT
        if not authenticated:
            return httpx.Response(200, json={"ret": ["FAIL_SYS_SESSION_EXPIRED::synthetic"]})
        return ok({"mobile": "19900000000", "relatives": [{"phone": "19900000001"}]})
    return handler, calls


def test_confirmed_qr_identity_is_separate_cached_and_never_promotes_uid_to_phone():
    from urllib.parse import quote
    handler, calls = identity_login_handler([
        "unb=19900000000; Domain=.taobao.com; Path=/",
        "tracknick=" + quote("合成淘宝昵称") + "; Domain=.taobao.com; Path=/",
        "cookie2=SYNTHETIC_PRIVATE_SESSION; Domain=.taobao.com; Path=/",
    ])
    p = provider(handler)
    generated = p.start_qr()
    assert "account_identity" not in generated
    result = p.poll_qr(generated["challenge_id"])
    expected = {"provider_account_id": "19900000000", "alias": "合成淘宝昵称", "phone_verified_full": "",
        "phone_masked": "", "evidence": "authenticated_session"}
    assert result["account_identity"] == expected
    assert set(result["credentials"]) == {"cookies", "cookie_jar"}
    assert "account_identity" not in result["credentials"]
    assert "SYNTHETIC_PRIVATE_SESSION" not in json.dumps(expected)
    assert len(calls) == 4  # Generate, query, normal completion and existing COUNT.
    result["account_identity"]["alias"] = "合成调用方修改"
    repeated = p.poll_qr(generated["challenge_id"])
    assert repeated["account_identity"] == expected and len(calls) == 4


def test_qr_without_identity_fields_does_not_guess_from_phone_relatives_or_user_input():
    handler, _ = identity_login_handler([])
    p = provider(handler)
    result = p.poll_qr(p.start_qr()["challenge_id"])
    assert result["status"] == "confirmed"
    assert result["account_identity"] == {"provider_account_id": "", "alias": "", "phone_verified_full": "",
        "phone_masked": "", "evidence": "authenticated_session"}


def test_identity_is_not_delivered_when_count_authentication_fails():
    handler, _ = identity_login_handler(["unb=123456789; Domain=.taobao.com; Path=/"], authenticated=False)
    p = provider(handler)
    result = p.poll_qr(p.start_qr()["challenge_id"])
    assert result["status"] == "verification_required"
    assert "account_identity" not in result and "credentials" not in result


@pytest.mark.parametrize("unb,alias", [
    ("SYNTHETIC_PRIVATE_TOKEN", "%0Asecret"), ("true", "%3Cscript%3Esecret%3C/script%3E"),
    ("123.456", "%FF"), ("-123", "x" * 121), ("0", "%E2%80%8Bhidden"),
])
def test_malformed_identity_cookie_values_are_not_exposed(unb, alias):
    with httpx.Client() as client:
        client.cookies.set("unb", unb, domain=".taobao.com", path="/")
        client.cookies.set("tracknick", alias, domain=".taobao.com", path="/")
        result = CainiaoProvider._login_identity(client)
    assert result["provider_account_id"] == result["alias"] == result["phone_verified_full"] == ""


def test_identity_ignores_other_domains_paths_and_conflicting_taobao_accounts():
    with httpx.Client() as client:
        client.cookies.set("unb", "111111", domain="evil.invalid", path="/")
        client.cookies.set("unb", "222222", domain=".tmall.com", path="/")
        client.cookies.set("tracknick", "合成外域昵称", domain=".cainiao.com", path="/")
        client.cookies.set("unb", "333333", domain=".taobao.com", path="/other")
        result = CainiaoProvider._login_identity(client)
        assert result["provider_account_id"] == result["alias"] == ""
        client.cookies.set("unb", "444444", domain=".taobao.com", path="/")
        client.cookies.set("unb", "555555", domain="login.taobao.com", path="/")
        client.cookies.set("tracknick", "合成不能挑选的账号", domain=".taobao.com", path="/")
        conflict = CainiaoProvider._login_identity(client)
        assert conflict["provider_account_id"] == conflict["alias"] == ""
        assert conflict["phone_verified_full"] == conflict["phone_masked"] == ""


def test_two_qr_clients_keep_actual_identity_isolated_when_confirmed_in_reverse_order():
    generated = 0
    def handler(request):
        nonlocal generated
        if request.url.path.endswith("generate.do"):
            generated += 1
            return httpx.Response(200, json={"content": {"data": {"t": generated,
                "ck": f"SYNTHETIC_{generated}", "codeContent": "SYNTHETIC_QR"}}})
        if request.url.path.endswith("query.do"):
            ck = parse_qs(request.content.decode())["ck"][0]
            uid = "111111" if ck == "SYNTHETIC_1" else "222222"
            return httpx.Response(200, json={"content": {"data": {"qrCodeStatus": "CONFIRMED"}}},
                headers={"set-cookie": f"unb={uid}; Domain=.taobao.com; Path=/"})
        if request.url.host == "login.taobao.com":
            return httpx.Response(200)
        return ok({})
    p = provider(handler)
    first, second = p.start_qr(), p.start_qr()
    second_result = p.poll_qr(second["challenge_id"])
    first_result = p.poll_qr(first["challenge_id"])
    assert first_result["account_identity"]["provider_account_id"] == "111111"
    assert second_result["account_identity"]["provider_account_id"] == "222222"
    assert p.poll_qr(second["challenge_id"])["account_identity"] == second_result["account_identity"]
    assert all(result["account_identity"]["phone_verified_full"] == "" for result in (first_result, second_result))


@pytest.mark.parametrize("reissue", [True, False])
def test_normal_sync_identity_requires_this_round_first_party_set_cookie(reissue):
    from urllib.parse import quote
    calls = []
    credentials = {"cookies": {**CREDS["cookies"], "unb": "999999", "tracknick": "SYNTHETIC_UNVERIFIED_IMPORT"}}
    def handler(request):
        api = request.url.params["api"]
        calls.append(api)
        if api == COUNT:
            headers = ([ ("set-cookie", "unb=123456; Domain=.taobao.com; Path=/"),
                         ("set-cookie", "tracknick=" + quote("合成本轮平台昵称") + "; Domain=.taobao.com; Path=/") ]
                       if reissue else None)
            return ok({"result": 0, "mobile": "19900000000"}, headers=headers)
        assert api == PDS_LIST
        return ok({"packages": [], "currentPage": 1, "totalPage": 0})
    result = provider(handler).sync(credentials)
    assert calls == [COUNT, PDS_LIST]
    if reissue:
        assert result.account_identity == {"provider_account_id": "123456", "alias": "合成本轮平台昵称",
            "phone_verified_full": "", "phone_masked": "", "evidence": "authenticated_session"}
        assert "SYNTHETIC_UNVERIFIED_IMPORT" not in json.dumps(result.account_identity)
    else:
        assert result.account_identity is None


def test_normal_sync_ignores_identity_looking_headers_from_wrong_cookie_scope():
    def handler(request):
        if request.url.params["api"] == COUNT:
            return ok({"result": 0}, headers=[
                ("set-cookie", "unb=123456; Domain=.evil.invalid; Path=/"),
                ("set-cookie", "tracknick=SYNTHETIC_PATH_ALIAS; Domain=.taobao.com; Path=/other")])
        return ok({"packages": [], "currentPage": 1, "totalPage": 0})
    assert provider(handler).sync(CREDS).account_identity is None
