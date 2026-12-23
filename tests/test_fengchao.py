"""Synthetic fixtures only; no live accounts, SMS messages or network calls."""

import base64
import json
import unittest
from urllib.parse import parse_qs

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.providers.base import ProviderError
from app.providers.fengchao import FengchaoProvider


PHONE = "19900000000"  # Explicitly synthetic test input, never contacted.
TOKEN = "SYNTHETIC-SESSION-NOT-A-REAL-TOKEN"


def parcel(number, **extra):
    return {"expressId": f"TEST-{number}", "postId": f"FCSYNTHETICINTERNAL000000000{number}M",
            "companyName": "合成测试快递", "clientMobile": PHONE,
            "code": f"TEST-CODE-{number}", "sendTm": "2026-10-21T08:00:00+08:00", **extra}


def pending(packages=None):
    cabinets = [] if not packages else [{"address": "合成测试柜机位置", "boxes": [{"packages": packages}]}]
    return {"success": True, "data": {"cabinets": cabinets}}


def completed(rows, total=None):
    data = {"expressInfoDtos": rows}
    if total is not None:
        data["total"] = total
    return {"success": True, "data": data}


class FengchaoFixtures(unittest.TestCase):
    def provider(self, handler, **kwargs):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        return FengchaoProvider(client, **kwargs)

    def credentials(self):
        return {"authorization": TOKEN, "phone": PHONE, "device_id": "synthetic-owned-device"}

    def test_only_same_lifecycle_later_pickup_can_replace_current_waiting(self):
        current = parcel(1,companyName="中通快递",sendTm="2026-10-21T08:00:00+08:00")
        history = {**current,"companyName":"ZTO","sendTm":"2026-10-21T00:00:00Z",
                   "pickTm":"2026-10-21T09:00:00+08:00","pickStatusDesc":"已取出"}
        def handler(request):
            return httpx.Response(200,json=pending([current]) if request.method=="GET" else completed([history],1))
        result=self.provider(handler).sync(self.credentials())
        self.assertTrue(result.complete)
        self.assertEqual(len(result.parcels),1)
        self.assertEqual(result.parcels[0].status,"collected")
        self.assertEqual(result.parcels[0].collected_at,history["pickTm"])

    def test_unmatched_or_unproven_history_keeps_current_stock_and_separates_real_history(self):
        current=parcel(1,companyName="中通",sendTm="2026-10-21T08:00:00+08:00",pickStatusDesc="待取件")
        cases=[
            {"sendTm":"2026-08-01 08:00:00","pickTm":"2026-08-02 09:00:00"},
            {"sendTm":"2026-08-01 08:00:00","pickTm":"2026-10-22 09:00:00"},
            {"pickTm":None}, {"pickTm":"2026-02-30 09:00:00"},
            {"sendTm":None,"pickTm":"2026-10-21T09:00:00+08:00"},
            {"pickTm":"2026-10-21T08:00:00+08:00"},
            {"pickTm":"2026-10-21T07:59:59+08:00"},
            {"postId":"FCSYNTHETIC_OTHER_EPISODE","pickTm":"2026-10-21T09:00:00+08:00"},
            {"companyName":"顺丰","pickTm":"2026-10-21T09:00:00+08:00"},
        ]
        for change in cases:
            with self.subTest(fields=tuple(change)):
                history={**current,"pickStatusDesc":"已取件",**change}
                def handler(request):
                    return httpx.Response(200,json=pending([current]) if request.method=="GET" else completed([history],1))
                result=self.provider(handler).sync(self.credentials())
                self.assertFalse(result.complete)
                self.assertEqual(len(result.parcels),1)
                item=result.parcels[0]
                self.assertEqual(item.status,"pending")
                self.assertEqual(item.pickup_code,current["code"])
                self.assertEqual(item.updated_at,current["sendTm"])
                self.assertFalse(item.collected_at)
                self.assertTrue(any(e.get("state_scope")=="unmatched_lifecycle" for e in item.events))
                from app.providers.pinduoduo import transport_state_event
                self.assertNotEqual(transport_state_event(item.events)["status"],"collected")
                self.assertTrue(any("同一次入柜" in warning for warning in result.warnings))

    def test_a_different_waybill_history_remains_a_separate_parcel(self):
        def handler(request):
            body=pending([parcel(1)]) if request.method=="GET" else completed([parcel(2,pickTm="2026-10-21T09:00:00+08:00")],1)
            return httpx.Response(200,json=body)
        result=self.provider(handler).sync(self.credentials())
        self.assertTrue(result.complete)
        self.assertEqual({p.status for p in result.parcels},{"pending","collected"})

    def test_events_keep_storage_and_pickup_times_without_record_time_substitution(self):
        provider = self.provider(lambda request: self.fail("Synthetic parsing must not make HTTP requests"))
        item = parcel(1, sendTm="2026-08-20T08:00:00+08:00", pickTm="2026-08-21T09:00:00+08:00",
                      gmtModified="2026-10-22T10:00:00+08:00", updatedAt="2026-10-22T10:00:00+08:00")
        pending_item = provider._parcel(item, collected=False, credentials=self.credentials())
        self.assertEqual(pending_item.updated_at, item["sendTm"])
        self.assertEqual(pending_item.events, [{"time": item["sendTm"], "status": "pending", "description": "丰巢入柜"}])
        collected_item = provider._parcel(item, collected=True, credentials=self.credentials())
        self.assertEqual(collected_item.updated_at, item["pickTm"])
        self.assertEqual(collected_item.collected_at, item["pickTm"])
        self.assertEqual([event["time"] for event in collected_item.events], [item["sendTm"], item["pickTm"]])
        item.update(sendTm=None, pickTm=None)
        missing = provider._parcel(item, collected=True, credentials=self.credentials())
        self.assertEqual(missing.events, [])
        self.assertEqual((missing.updated_at, missing.collected_at), ("", ""))

    def test_online_pending_and_completed_pagination(self):
        pages = []

        def handler(request):
            self.assertEqual(request.headers["Authorization"], TOKEN)
            self.assertNotIn("FC_USER_AUTH", request.headers)
            self.assertNotIn("FC_USER_FLAG", request.headers)
            self.assertIn("synthetic-owned-device", request.headers["User-Agent"])
            if request.url.path.endswith("queryWaitPick"):
                self.assertEqual(request.url.params["channelCode"], "ANDROID_FC_APP")
                return httpx.Response(200, json=pending([parcel(1), parcel(2)]))
            form = parse_qs(request.content.decode())
            self.assertEqual(form["expressStatus"], ["2"])
            page = int(form["pageNo"][0])
            pages.append(page)
            rows = [parcel(2, pickTm="2026-10-21T09:00:00+08:00", pickStatusDesc="已取出"), parcel(3)] if page == 1 else [parcel(4)]
            return httpx.Response(200, json=completed(rows, 3))

        result = self.provider(handler, page_size=2).sync(self.credentials())
        self.assertEqual(pages, [1, 2])
        self.assertTrue(result.complete)
        by_id = {p.source_id: p for p in result.parcels}
        self.assertEqual(len(by_id), 4)
        self.assertEqual(by_id["TEST-1"].status, "pending")
        self.assertEqual(by_id["TEST-1"].tracking_number, "TEST-1")
        self.assertEqual(by_id["TEST-1"].location, "合成测试柜机位置")
        self.assertEqual(by_id["TEST-2"].status, "collected")
        self.assertEqual(by_id["TEST-2"].collected_at, "2026-10-21T09:00:00+08:00")
        self.assertEqual(by_id["TEST-2"].status_raw, "已取出")

    def test_only_explicit_empty_lists_are_successful_empty(self):
        def handler(request):
            return httpx.Response(200, json=pending() if request.method == "GET" else completed([], 0))
        result = self.provider(handler).sync(self.credentials())
        self.assertEqual(result.parcels, [])
        self.assertTrue(result.complete)

    def test_explicit_zero_history_null_is_successful_empty_for_both_list_keys(self):
        for field in ("expressInfoDtos", "data"):
            for extra in ({}, {"hasMore": False}):
                with self.subTest(list_field=field, has_more_present=bool(extra)):
                    calls = []
                    def handler(request):
                        calls.append(request.method)
                        if request.method == "GET":
                            return httpx.Response(200, json={"success": True, "data": {"cabinets": None, "total": 0}})
                        self.assertEqual(parse_qs(request.content.decode())["pageNo"], ["1"])
                        return httpx.Response(200, json={"success": True, "code": "030100000", "data": {field: None, "total": 0, **extra}})
                    result = self.provider(handler).sync(self.credentials())
                    self.assertEqual(calls, ["GET", "POST"])
                    self.assertTrue(result.complete)
                    self.assertEqual(result.parcels, [])

    def test_empty_history_null_keeps_real_pending_parcels_without_inventing_pickup(self):
        def handler(request):
            return httpx.Response(200, json=pending([parcel(1)]) if request.method == "GET" else {
                "success": True, "data": {"data": None, "total": 0},
            })
        result = self.provider(handler).sync(self.credentials())
        self.assertTrue(result.complete)
        self.assertEqual(len(result.parcels), 1)
        self.assertEqual(result.parcels[0].status, "pending")
        self.assertEqual(result.parcels[0].collected_at, "")

    def test_null_history_needs_explicit_success_list_key_zero_total_and_no_more(self):
        for body in [
            {"success": False, "data": {"data": None, "total": 0}},
            {"data": {"data": None, "total": 0}},
            {"success": True, "data": None},
            {"success": True, "data": {"total": 0}},
            {"success": True, "data": {"data": None}},
            {"success": True, "data": {"data": None, "total": None}},
            {"success": True, "data": {"data": None, "total": False}},
            {"success": True, "data": {"data": None, "total": 1}},
            {"success": True, "data": {"expressInfoDtos": None, "total": 2}},
            {"success": True, "data": {"data": None, "total": 0, "hasMore": True}},
            {"success": True, "data": {"data": None, "total": 0, "hasMore": "true"}},
            {"success": True, "data": {"data": None, "total": 0, "hasMore": "SYNTHETIC_UNKNOWN_FLAG"}},
        ]:
            with self.subTest(history_shape=body):
                def handler(request):
                    return httpx.Response(200, json=pending([parcel(1)]) if request.method == "GET" else body)
                with self.assertRaises(ProviderError) as caught:
                    self.provider(handler).sync(self.credentials())
                self.assertEqual(caught.exception.kind, "upstream_error")

    def test_later_null_zero_history_cannot_turn_changed_page_total_into_complete_empty(self):
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json=pending())
            page = int(parse_qs(request.content.decode())["pageNo"][0])
            return httpx.Response(200, json=completed([parcel(1)], 2) if page == 1 else {
                "success": True, "data": {"data": None, "total": 0},
            })
        result = self.provider(handler, page_size=1).sync(self.credentials())
        self.assertFalse(result.complete)
        self.assertEqual(len(result.parcels), 1)
        self.assertTrue(result.warnings)

    def test_explicit_zero_pending_with_null_cabinets_still_reads_all_history_pages(self):
        pages = []

        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json={"success": True, "code": "030100000", "data": {"cabinets": None, "total": 0}})
            page = int(parse_qs(request.content.decode())["pageNo"][0])
            pages.append(page)
            return httpx.Response(200, json=completed([parcel(page, pickTm="2026-10-21T09:00:00+08:00")], 2))

        result = self.provider(handler, page_size=1).sync(self.credentials())
        self.assertEqual(pages, [1, 2])
        self.assertTrue(result.complete)
        self.assertEqual({p.source_id for p in result.parcels}, {"TEST-1", "TEST-2"})
        self.assertTrue(all(p.status == "collected" for p in result.parcels))

    def test_explicit_zero_pending_null_does_not_invent_collected_records(self):
        def handler(request):
            body = {"success": True, "data": {"cabinets": None, "total": 0}} if request.method == "GET" else completed([], 0)
            return httpx.Response(200, json=body)

        result = self.provider(handler).sync(self.credentials())
        self.assertEqual(result.parcels, [])
        self.assertTrue(result.complete)

    def test_null_pending_needs_explicit_success_zero_total_and_no_more(self):
        for body in [
            {"success": False, "data": {"cabinets": None, "total": 0}},
            {"data": {"cabinets": None, "total": 0}},
            {"success": True, "data": {"cabinets": None, "total": 1}},
            {"success": True, "data": {"cabinets": None}},
            {"success": True, "data": {"cabinets": None, "total": None}},
            {"success": True, "data": {"cabinets": None, "total": False}},
            {"success": True, "data": {"cabinets": None, "total": 0, "hasMore": True}},
            {"success": True, "data": {"cabinets": None, "total": 0, "hasMore": "SYNTHETIC_INVALID"}},
            {"success": True, "data": {"total": 0}},
        ]:
            with self.subTest(body=body):
                def handler(request):
                    self.assertEqual(request.method, "GET")
                    return httpx.Response(200, json=body)

                with self.assertRaises(ProviderError) as caught:
                    self.provider(handler).sync(self.credentials())
                self.assertEqual(caught.exception.kind, "upstream_error")

    def test_history_failure_after_zero_pending_null_is_still_failure(self):
        def handler(request):
            body = {"success": True, "data": {"cabinets": None, "total": 0}} if request.method == "GET" else {"success": False, "message": "service temporarily unavailable"}
            return httpx.Response(200, json=body)

        with self.assertRaises(ProviderError) as caught:
            self.provider(handler).sync(self.credentials())
        self.assertEqual(caught.exception.kind, "upstream_error")

    def test_upstream_false_and_missing_success_never_become_empty(self):
        for payload, expected in [
            ({"success": False, "message": "登录已过期"}, "auth_expired"),
            ({"success": False, "message": "service temporarily unavailable"}, "upstream_error"),
            ({"data": {"cabinets": []}}, "upstream_error"),
            ({"success": True, "data": {}}, "upstream_error"),
        ]:
            with self.subTest(payload=payload):
                provider = self.provider(lambda req: httpx.Response(200, json=payload))
                with self.assertRaises(ProviderError) as caught:
                    provider.sync(self.credentials())
                self.assertEqual(caught.exception.kind, expected)

    def test_completed_failure_does_not_return_partial_success(self):
        def handler(request):
            return httpx.Response(200, json=pending([parcel(1)]) if request.method == "GET" else {"success": False, "message": "token expired"})
        with self.assertRaises(ProviderError) as caught:
            self.provider(handler).sync(self.credentials())
        self.assertEqual(caught.exception.kind, "auth_expired")

    def test_malformed_parcel_fails_whole_sync(self):
        provider = self.provider(lambda req: httpx.Response(200, json=pending([{"code": "TEST-CODE"}])))
        with self.assertRaises(ProviderError) as caught:
            provider.sync(self.credentials())
        self.assertEqual(caught.exception.kind, "upstream_error")

    def test_express_id_maps_waybill_and_post_id_never_does(self):
        provider = self.provider(lambda req: self.fail("Parser fixture must not use network"))
        package = parcel(1, expressId="SYNTHETIC-WAYBILL-01", postId="FCSYNTHETICINTERNAL0000000001M")
        parsed = provider._parcel(package, collected=False, credentials=self.credentials())
        self.assertEqual(parsed.tracking_number, "SYNTHETIC-WAYBILL-01")
        self.assertEqual(parsed.source_id, "SYNTHETIC-WAYBILL-01")
        self.assertNotEqual(parsed.tracking_number, package["postId"])

    def test_internal_id_only_stays_visible_without_fabricating_waybill(self):
        provider = self.provider(lambda req: self.fail("Parser fixture must not use network"))
        for package in [
            {"postId": "FCSYNTHETICINTERNAL0000000001M"},
            {"expressId": "FCSYNTHETICINTERNAL0000000002M", "postId": "FCSYNTHETICINTERNAL0000000002M"},
            {"expressId": "FCSYNTHETICINTERNAL0000000003M", "postId": "FCSYNTHETICINTERNAL0000000004M"},
        ]:
            with self.subTest(fields=list(package)):
                parsed = provider._parcel(package, collected=False, credentials=self.credentials())
                self.assertEqual(parsed.tracking_number, "")
                self.assertTrue(parsed.source_id)
                self.assertEqual(parsed.status, "pending")

    def test_partial_history_and_page_cap_are_incomplete(self):
        for rows, total, max_pages in [([parcel(1)], 4, 20), ([parcel(1), parcel(2)], None, 1)]:
            with self.subTest(total=total):
                def handler(request):
                    return httpx.Response(200, json=pending() if request.method == "GET" else completed(rows, total))
                result = self.provider(handler, page_size=2, max_pages=max_pages).sync(self.credentials())
                self.assertFalse(result.complete)
                self.assertTrue(result.warnings)
                self.assertEqual(len(result.parcels), len(rows))

    def test_repeated_page_is_incomplete(self):
        def handler(request):
            return httpx.Response(200, json=pending() if request.method == "GET" else completed([parcel(1), parcel(2)], 4))
        result = self.provider(handler, page_size=2).sync(self.credentials())
        self.assertFalse(result.complete)
        self.assertEqual(len(result.parcels), 2)

    def test_explicit_more_flag_prevents_premature_end_on_short_page(self):
        pages = []

        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json=pending())
            page = int(parse_qs(request.content.decode())["pageNo"][0])
            pages.append(page)
            body = completed([parcel(page)])
            body["data"]["hasMore"] = page == 1
            return httpx.Response(200, json=body)

        result = self.provider(handler, page_size=50).sync(self.credentials())
        self.assertEqual(pages, [1, 2])
        self.assertTrue(result.complete)

    def test_empty_page_with_has_more_is_incomplete(self):
        def handler(request):
            body = pending() if request.method == "GET" else completed([], 0)
            if request.method == "POST":
                body["data"]["hasMore"] = True
            return httpx.Response(200, json=body)

        self.assertFalse(self.provider(handler).sync(self.credentials()).complete)

    def test_network_error_on_later_page_fails_explicitly(self):
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json=pending([parcel(8)]))
            if parse_qs(request.content.decode())["pageNo"] == ["2"]:
                raise httpx.ReadTimeout("synthetic timeout", request=request)
            return httpx.Response(200, json=completed([parcel(1), parcel(2)], 4))
        with self.assertRaises(ProviderError) as caught:
            self.provider(handler, page_size=2).sync(self.credentials())
        self.assertEqual(caught.exception.kind, "network_error")

    def test_non_json_401_is_auth_expired(self):
        with self.assertRaises(ProviderError) as caught:
            self.provider(lambda req: httpx.Response(401, text="synthetic unauthorized")).sync(self.credentials())
        self.assertEqual(caught.exception.kind, "auth_expired")

    def test_http_429_is_rate_limited_for_json_and_non_json_responses(self):
        for response in (httpx.Response(429, json={"success": False, "message": "验证码请求过于频繁"}),
                         httpx.Response(429, text="Synthetic gateway response")):
            with self.subTest(is_json=response.headers.get("content-type") == "application/json"):
                with self.assertRaises(ProviderError) as caught:
                    self.provider(lambda req: response).sync(self.credentials())
                self.assertEqual(caught.exception.kind, "rate_limited")
                self.assertNotIn(TOKEN, caught.exception.message)

    def test_explicit_platform_rate_messages_are_not_auth_or_empty_success(self):
        for message in ("请求过于频繁", "频繁请求", "请求限流", "验证码发送过于频繁", "too many requests"):
            with self.subTest(frequency_message=message):
                provider = self.provider(lambda req: httpx.Response(200, json={
                    "success": False, "msg": message, "data": {"cabinets": []},
                }))
                with self.assertRaises(ProviderError) as caught:
                    provider.sync(self.credentials())
                self.assertEqual(caught.exception.kind, "rate_limited")

    def test_http_403_requires_explicit_auth_or_verification_evidence(self):
        for message, kind in (("Synthetic permission denied", "upstream_error"),
                              ("token expired", "auth_expired"), ("captcha required", "verification_required")):
            with self.subTest(expected_kind=kind):
                with self.assertRaises(ProviderError) as caught:
                    self.provider(lambda req: httpx.Response(403, json={"success": False, "message": message})).sync(self.credentials())
                self.assertEqual(caught.exception.kind, kind)

    def test_missing_token_makes_no_network_request(self):
        def handler(request):
            self.fail("Missing token must not reach network")
        with self.assertRaises(ProviderError) as caught:
            self.provider(handler).sync({})
        self.assertEqual(caught.exception.kind, "auth_expired")

    def test_shared_transport_never_reuses_another_accounts_cookies(self):
        tokens = []

        def handler(request):
            self.assertNotIn("cookie", request.headers)
            tokens.append(request.headers["Authorization"])
            return httpx.Response(200, json=pending() if request.method == "GET" else completed([], 0),
                                  headers={"Set-Cookie": "synthetic_session=not-for-next-account; Path=/"})

        provider = self.provider(handler)
        provider.sync(self.credentials())
        provider.sync({**self.credentials(), "authorization": "SYNTHETIC-SECOND-ACCOUNT"})
        self.assertEqual(tokens, [TOKEN, TOKEN, "SYNTHETIC-SECOND-ACCOUNT", "SYNTHETIC-SECOND-ACCOUNT"])

    def login_handler(self, *, slider=False, login_success=True, auth_header=True, code_envelope=False, login_data=None):
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        encoded = base64.b64encode(private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )).decode()
        parts = [encoded[i * len(encoded) // 5:(i + 1) * len(encoded) // 5] for i in range(5)]
        requests = []

        def success(data):
            return {"code": 150100000, "msg": "操作成功", "data": data} if code_envelope else {"success": True, "data": data}

        def handler(request):
            requests.append(request)
            self.assertNotIn("FC_USER_AUTH", request.headers)
            self.assertNotIn("FC_USER_FLAG", request.headers)
            if request.url.path.endswith("secureCheckMobile"):
                self.assertEqual(request.url.params["mobile"], PHONE)
                return httpx.Response(200, json=success({
                    "keyOrder": "1,2,3,4,5", **{f"key{i + 1}": part for i, part in enumerate(parts)},
                    "clientIp": "192.0.2.100", "requestCode": "SYNTHETIC-REQUEST",
                    "timestamp": "1792531200000", "needSliderCode": "true" if slider else "false",
                }))
            plaintext = private.decrypt(base64.b64decode(request.url.params["sign"]), padding.PKCS1v15()).decode()
            self.assertTrue(plaintext.startswith("86" + PHONE))
            self.assertEqual(len(plaintext), len("86" + PHONE) + 32)
            if request.url.path.endswith("secureSendCode"):
                return httpx.Response(200, json=success({}))
            self.assertTrue(request.url.path.endswith("secureLoginByPhone"))
            self.assertEqual(request.url.params["verifyCode"], "123456")
            if not login_success:
                return httpx.Response(200, json={"success": False, "message": "验证码错误"})
            return httpx.Response(200, json=success({"userId": "SYNTHETIC-USER"} if login_data is None else login_data),
                                  headers={"Authorization": TOKEN} if auth_header else {})
        return handler, requests

    def test_login_is_explicit_and_challenge_is_one_use(self):
        handler, requests = self.login_handler()
        provider = self.provider(handler)
        self.assertEqual(requests, [])
        challenge = provider.start_sms(PHONE)
        self.assertEqual(challenge["status"], "code_sent")
        credentials = provider.complete_sms(challenge["challenge_id"], "123456")
        self.assertEqual(credentials["authorization"], TOKEN)
        self.assertEqual(credentials["phone"], PHONE)
        self.assertEqual(credentials["user_id"], "SYNTHETIC-USER")
        self.assertEqual(len(credentials["device_id"]), 32)
        self.assertEqual(len(requests), 3)
        with self.assertRaises(ProviderError) as caught:
            provider.complete_sms(challenge["challenge_id"], "123456")
        self.assertEqual(caught.exception.kind, "verification_required")

    def test_slider_requirement_does_not_send_sms(self):
        handler, requests = self.login_handler(slider=True)
        with self.assertRaises(ProviderError) as caught:
            self.provider(handler).start_sms(PHONE)
        self.assertEqual(caught.exception.kind, "verification_required")
        self.assertEqual(len(requests), 1)

    def test_reauthorization_and_resend_keep_owned_device_identifier(self):
        handler, requests = self.login_handler()
        provider = self.provider(handler)
        device = "0123456789abcdef0123456789abcdef"
        first = provider.start_sms(PHONE, device_id=device)
        second = provider.start_sms(PHONE)
        self.assertEqual(provider._challenges[first["challenge_id"]].device_id, device)
        self.assertEqual(provider._challenges[second["challenge_id"]].device_id, device)
        self.assertTrue(all(f"deviceId={device}" in request.headers["User-Agent"] for request in requests))
        self.assertEqual(len(requests), 4)

    def test_current_v1_business_success_envelope_completes_login(self):
        handler, requests = self.login_handler(code_envelope=True)
        provider = self.provider(handler)
        challenge = provider.start_sms(PHONE)
        credentials = provider.complete_sms(challenge["challenge_id"], "123456")
        self.assertEqual(credentials["authorization"], TOKEN)
        self.assertEqual(len(requests), 3)

    def test_v1_failure_code_remains_failure_and_reports_safe_stage(self):
        provider = self.provider(lambda req: httpx.Response(200, json={
            "code": 150300001, "msg": "手机号错误", "data": None,
        }))
        with self.assertRaises(ProviderError) as caught:
            provider.start_sms(PHONE)
        self.assertEqual(caught.exception.kind, "upstream_error")
        self.assertIn("获取登录校验参数", caught.exception.message)
        self.assertIn("150300001", caught.exception.message)
        self.assertNotIn(PHONE, caught.exception.message)

    def test_v1_success_code_is_not_accepted_as_a_parcel_list(self):
        provider = self.provider(lambda req: httpx.Response(200, json={
            "code": 150100000, "msg": "操作成功", "data": {"cabinets": []},
        }))
        with self.assertRaises(ProviderError):
            provider.sync(self.credentials())

    def test_login_failure_and_missing_authorization_are_explicit(self):
        for success, header, expected in [(False, True, "verification_required"), (True, False, "upstream_error")]:
            with self.subTest(success=success):
                handler, _ = self.login_handler(login_success=success, auth_header=header)
                provider = self.provider(handler)
                challenge = provider.start_sms(PHONE)
                with self.assertRaises(ProviderError) as caught:
                    provider.complete_sms(challenge["challenge_id"], "123456")
                self.assertEqual(caught.exception.kind, expected)

    def test_successful_sms_identity_verifies_challenge_phone_and_not_other_payload_numbers(self):
        handler, requests = self.login_handler(login_data={"userId": "SYNTHETIC-USER", "mobile": "19900000001",
            "phone": "19900000002", "nickName": "合成非约定昵称", "clientMobile": "19900000003",
            "token": "SYNTHETIC_PRIVATE_TOKEN", "relatives": [{"phone": "19900000004"}]})
        provider = self.provider(handler)
        start = provider.start_sms(PHONE)
        self.assertNotIn("account_identity", start)
        result = provider.complete_sms_with_identity(start["challenge_id"], "123456")
        self.assertEqual(result["account_identity"], {"provider_account_id": "SYNTHETIC-USER", "alias": "",
            "phone_verified_full": PHONE, "phone_masked": "199****0000", "evidence": "sms_verified"})
        self.assertEqual(set(result["credentials"]), {"authorization", "user_id", "phone", "device_id"})
        self.assertEqual(result["credentials"]["authorization"], TOKEN)
        self.assertNotIn(TOKEN, json.dumps(result["account_identity"]))
        self.assertNotIn("SYNTHETIC_PRIVATE_TOKEN", json.dumps(result["account_identity"]))
        self.assertEqual(len(requests), 3)  # Check, explicit send, OTP login; no profile lookup.
        with self.assertRaises(ProviderError):
            provider.complete_sms_with_identity(start["challenge_id"], "123456")
        self.assertEqual(len(requests), 3)

    def test_identity_and_compatibility_methods_use_one_successful_login_each(self):
        for method in ("complete_sms", "complete_sms_with_identity"):
            handler, requests = self.login_handler()
            provider = self.provider(handler)
            challenge = provider.start_sms(PHONE)
            result = getattr(provider, method)(challenge["challenge_id"], "123456")
            credentials = result if method == "complete_sms" else result["credentials"]
            self.assertEqual(set(credentials), {"authorization", "user_id", "phone", "device_id"})
            self.assertEqual(credentials["phone"], PHONE)
            self.assertEqual(len(requests), 3)

    def test_malformed_or_missing_user_id_does_not_leak_into_public_identity(self):
        for value in (None, True, 0, "0", "null", {"token": "SYNTHETIC_PRIVATE_TOKEN"}, ["SYNTHETIC_PRIVATE_TOKEN"], "x" * 101, "bad\nvalue"):
            with self.subTest(field_type=type(value).__name__):
                handler, _ = self.login_handler(login_data={"userId": value})
                provider = self.provider(handler)
                challenge = provider.start_sms(PHONE)
                result = provider.complete_sms_with_identity(challenge["challenge_id"], "123456")
                self.assertEqual(result["account_identity"]["provider_account_id"], "")
                self.assertEqual(result["account_identity"]["phone_verified_full"], PHONE)
                self.assertNotIn("SYNTHETIC_PRIVATE_TOKEN", json.dumps(result["account_identity"]))

    def test_failed_sms_does_not_deliver_identity_or_turn_input_into_verified_phone(self):
        for login_success, auth_header in ((False, True), (True, False)):
            handler, requests = self.login_handler(login_success=login_success, auth_header=auth_header)
            provider = self.provider(handler)
            challenge = provider.start_sms(PHONE)
            with self.assertRaises(ProviderError):
                provider.complete_sms_with_identity(challenge["challenge_id"], "123456")
            self.assertEqual(len(requests), 3)

    def test_normal_query_does_not_authenticate_imported_user_id_or_phone(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=pending() if request.method == "GET" else completed([], 0))
        result = self.provider(handler).sync({**self.credentials(), "user_id": "SYNTHETIC_UNVERIFIED_IMPORT",
                                              "phone": "19900000001"})
        self.assertIsNone(result.account_identity)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
