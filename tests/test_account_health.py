"""Synthetic cases for actionable status wording, separate from login storage."""
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.account_health import account_query_health
from app.mobile_feed import build_mobile_feed
from app.main import create_app
from app.providers.base import ProviderError, SyncResult
from app.providers.pinduoduo import parse_capture_bundle


ROUND_TIME = "2026-10-24T08:00:00+00:00"
PDD_SUMMARY = "本轮观察 300 单，取得详情 2 单、运输轨迹 1 件；旧记录和已有详情已保留。"
JD_MISSING = "京东订单响应缺少有效 orderList，不能确认本次同步完整。"
JD_FRIENDLY = "京东本次未取得可识别的订单列表，暂不能确认有无新订单；已有记录保留。"
JD_DIAGNOSTIC = "（阶段 pc_order_list；HTTP 200；列表结构 root=object/missing/missing/true）"


@pytest.mark.parametrize("status", ["schema", "protocol"])
@pytest.mark.parametrize("suffix", ["", JD_DIAGNOSTIC, JD_DIAGNOSTIC[:-10]])
def test_jd_query_reason_is_plain_while_original_diagnostic_stays_unchanged(status, suffix):
    account = {"provider": "jd", "status": status, "enabled": True, "has_credentials": True,
               "message": JD_MISSING + suffix}
    original = deepcopy(account)
    health = account_query_health(account)
    assert health["kind"] == "invalid_response" and health["reason"] == JD_FRIENDLY
    assert "保留当前登录" in health["action"] and "按计划重试" in health["action"]
    assert "需要修复订单查询兼容" in health["action"] and "无需因此重新登录" in health["action"]
    assert "orderList" not in health["reason"] and "HTTP" not in health["reason"]
    assert account == original


@pytest.mark.parametrize("provider", ["pdd", "fengchao", "cainiao", ""])
def test_jd_reason_cleanup_does_not_change_other_platform_messages(provider):
    message = JD_MISSING + JD_DIAGNOSTIC
    assert account_query_health({"provider": provider, "status": "schema", "message": message})["reason"] == message


@pytest.mark.parametrize("status,kind", [("auth_expired", "auth"), ("verification_required", "verification"), ("network_error", "network")])
def test_jd_diagnostic_cleanup_does_not_change_authentication_or_query_state(status, kind):
    message = "合成：需要本人完成对应操作。"
    result = account_query_health({"provider": "jd", "status": status, "message": message + JD_DIAGNOSTIC})
    assert result["kind"] == kind and result["reason"] == message
    if kind in {"auth", "verification"}:
        assert "保留当前登录，后台按计划重试" != result["action"]
        assert "官方" in result["action"]


def test_jd_ready_empty_and_explanatory_parentheses_are_not_errors_or_stripped():
    message = "京东官方确认本轮登录有效，近三个月没有相关订单；未查询范围外历史订单。"
    health = account_query_health({"provider": "jd", "status": "ready", "message": message})
    assert health["kind"] == "ready" and health["reason"] == message
    explanation = "合成：部分独立业务暂不支持（仍保留已取得的订单）。"
    health = account_query_health({"provider": "jd", "status": "partial", "message": explanation})
    assert health["kind"] == "partial" and health["reason"] == explanation


def test_jd_plain_reason_is_identical_in_dashboard_and_mobile_feed_without_editing_saved_message(tmp_path):
    app = create_app(tmp_path, {}, scheduler=False)
    store = app.state.store
    aid = store.add_account("jd", "合成京东账号")["id"]
    store.save_credentials(aid, {"cookie": "thor=SYNTHETIC_ONLY; pin=SYNTHETIC_ONLY"})
    message = JD_MISSING + JD_DIAGNOSTIC
    store.failure(aid, "schema", message)
    try:
        with TestClient(app) as client:
            assert client.post("/api/session", json={"code": store.access_code}).status_code == 200
            dashboard_response = client.get("/api/dashboard")
            feed_response = client.get("/api/mobile-feed")
            assert dashboard_response.status_code == feed_response.status_code == 200
            dashboard, feed = dashboard_response.json(), feed_response.json()
        public = next(a for a in dashboard["accounts"] if a["id"] == aid)
        mobile = next(a for a in feed["accounts"] if a["id"] == aid)
        assert public["query_health"] == mobile["query_health"]
        assert public["query_health"]["reason"] == JD_FRIENDLY
        assert public["status"] == mobile["status"] == "schema"
        assert store.account(aid)["message"] == message
    finally:
        store.db.close()


def pdd_partial(**changes):
    return {"provider": "pdd", "status": "partial", "enabled": True, "has_credentials": True,
            "last_attempt": ROUND_TIME, "last_success": ROUND_TIME,
            "message": PDD_SUMMARY + "；拼多多订单分页尚未完整结束。订单采集数量达到上限。；部分订单详情尚未取得。",
            **changes}


@pytest.mark.parametrize("status,kind", [
    ("ready", "ready"), ("success", "ready"), ("connected", "waiting"),
    ("syncing", "syncing"), ("partial", "partial"), ("pagination", "partial"),
    ("upstream", "upstream"), ("upstream_error", "upstream"), ("network", "network"),
    ("schema", "invalid_response"), ("protocol", "invalid_response"),
    ("auth", "auth"), ("auth_expired", "auth"), ("authentication", "auth"),
    ("verification", "verification"), ("rate_limit", "rate_limit"),
    ("unexpected-new-platform-state", "unknown"),
])
def test_saved_credentials_do_not_override_actual_query_result(status, kind):
    account = {"status": status, "has_credentials": True, "enabled": 1,
               "message": "合成受控查询说明", "credentials": {"token": "NEVER-PUBLIC"}}
    original = deepcopy(account)
    result = account_query_health(account)
    assert result["kind"] == kind
    assert result["reason"] == account["message"]
    assert set(result) == {"kind", "label", "tone", "reason", "action"}
    assert account == original and "NEVER-PUBLIC" not in str(result)


def test_partial_and_failed_queries_are_not_authentication_failures():
    partial = account_query_health({"status": "partial", "has_credentials": True,
                                    "message": "合成历史分页尚未结束，已保留旧记录。"})
    failure = account_query_health({"status": "upstream", "has_credentials": True,
                                    "message": "合成平台返回业务错误，保留上次数据。"})
    assert partial["label"] == "查询未完整" and partial["tone"] == "warning"
    assert failure["label"] == "查询失败" and failure["kind"] != "auth"
    assert "旧记录" in partial["reason"] and "业务错误" in failure["reason"]
    assert "重新登录" not in partial["label"] + failure["label"]


def test_authenticated_partial_round_explains_scope_and_preserves_the_full_controlled_reason():
    account = pdd_partial()
    before = deepcopy(account)
    health = account_query_health(account)
    assert health["kind"] == "partial" and health["tone"] == "warning"
    assert health["label"] == "范围未查全"
    assert health["reason"] == account["message"]
    assert health["action"].startswith("最近一轮登录验证通过")
    assert "无需因未查全而重新登录" in health["action"]
    assert "后续若明确提示失效或本人验证" in health["action"]
    assert account == before and set(health) == {"kind", "label", "tone", "reason", "action"}


def test_authenticated_terminal_list_with_missing_details_has_a_distinct_label():
    message = PDD_SUMMARY + "；列表分页已明确结束，本轮仍有信息待确认。；详情查询时间预算已用完，下一轮继续轮转。"
    health = account_query_health(pdd_partial(message=message))
    assert health["label"] == "详情待补齐" and health["kind"] == "partial"
    assert health["reason"] == message and "最近一轮" in health["action"]


@pytest.mark.parametrize("note", ["1 条运输详情待确认。", "2 条已取得详情的订单未返回运单、1 条运输详情待确认。"])
def test_concrete_shipping_gap_has_detail_label_without_repeating_generic_warning(note):
    message = PDD_SUMMARY + note
    health = account_query_health(pdd_partial(message=message))
    assert health["label"] == "详情待补齐" and health["reason"] == message
    assert "登录验证通过" in health["action"]
    stale = account_query_health(pdd_partial(message=message, last_attempt="2026-10-24T08:00:01+00:00"))
    assert stale["label"] == "查询未完整" and "登录验证通过" not in stale["action"]


@pytest.mark.parametrize("note", ["0 条运输详情待确认。", "-1 条运输详情待确认。", "1000000 条运输详情待确认。"])
def test_invalid_shipping_gap_count_does_not_create_detail_label(note):
    assert account_query_health(pdd_partial(message=PDD_SUMMARY + note))["label"] == "查询未完整"


def test_pagination_gap_remains_primary_over_concrete_shipping_gap():
    health = account_query_health(pdd_partial(message=PDD_SUMMARY + "1 条运输详情待确认。拼多多订单分页尚未完整结束。"))
    assert health["label"] == "范围未查全"


def parsed_pdd_partial_with_scope_notes():
    """Use the parser's actual controlled warning, not a hand-written prefix."""
    credentials = {"account_id": "synthetic-scope-account", "generation": 2}
    rows = [
        {"order_sn": "SYNTHETIC_SHIPPING_A", "tracking_number": "SYNTHETIC_WAYBILL_A",
         "order_status_prompt": "待收货"},
        {"order_sn": "SYNTHETIC_NO_TRACK_A", "order_status_prompt": "交易成功"},
        {"order_sn": "SYNTHETIC_NO_TRACK_B", "order_status_prompt": "交易成功"},
    ]
    bundle = {
        "schema_version": 1, "provider": "pdd", **credentials, "captured_at": ROUND_TIME,
        "authenticated": True, "status": "partial", "complete": False, "orders": rows,
        "pages": [
            {"endpoint": "order_list_v4", "page": 1, "request_page": 1, "observation_page": 1,
             "offset": 0, "next_offset": "SYNTHETIC_CURSOR", "next_offset_source": "orders[-1].offset",
             "count": 3, "terminal": False, "success": True},
            {"endpoint": "order_list_v4", "page": 1, "request_page": 1, "observation_page": 2,
             "offset": "SYNTHETIC_CURSOR", "next_offset": "", "count": 0,
             "terminal": True, "success": True},
        ],
        "details": [{"order_sn": row["order_sn"], "raw": {
            "orderSn": row["order_sn"], "shippingStatus": 0}} for row in rows],
        "shipments": [], "warnings": [],
        "coverage": {"pagination_stop": "explicit_end", "detail_stop": "missing_responses",
                     "shipping_unconfirmed_orders": 1},
    }
    result = parse_capture_bundle(bundle, credentials)
    assert not result.complete and len(result.parcels) == 3
    assert "2 条已取得详情的订单未返回运单" in result.warnings[0]
    assert "1 条运输详情待确认" in result.warnings[0]
    assert all(item.status == "unknown" for item in result.parcels)
    return "；".join(result.warnings)


def test_parser_scope_notes_preserve_authenticated_partial_health_contract():
    message = parsed_pdd_partial_with_scope_notes()
    account = pdd_partial(message=message)
    before = deepcopy(account)
    health = account_query_health(account)
    assert health["kind"] == "partial" and health["tone"] == "warning"
    assert health["label"] == "详情待补齐"
    assert health["action"].startswith("最近一轮登录验证通过")
    assert "无需因未查全而重新登录" in health["action"]
    assert health["reason"] == message and account == before


@pytest.mark.parametrize("changes,kind", [
    ({"last_attempt": "2026-10-24T08:00:01+00:00"}, "partial"),
    ({"status": "auth_expired", "last_attempt": "2026-10-24T08:00:01+00:00"}, "auth"),
    ({"status": "verification_required", "last_attempt": "2026-10-24T08:00:01+00:00"}, "verification"),
])
def test_parser_scope_notes_cannot_override_stale_success_or_later_auth_failure(changes, kind):
    message = parsed_pdd_partial_with_scope_notes()
    health = account_query_health(pdd_partial(message=message, **changes))
    assert health["kind"] == kind and health["reason"] == message
    assert "登录验证通过" not in health["action"]
    if kind == "partial":
        assert health["label"] == "查询未完整"


def test_authenticated_but_unclassified_partial_does_not_guess_scope_or_risk():
    health = account_query_health(pdd_partial(message=PDD_SUMMARY + "；部分物流节点的先后无法确认。"))
    assert health["label"] == "查询未完整" and "最近一轮登录验证通过" in health["action"]
    assert "风控" not in health["label"] and "掉线" not in health["label"]


@pytest.mark.parametrize("changes", [
    {"provider": "jd"}, {"provider": None}, {"status": "pagination"}, {"status": "incomplete"},
    {"last_attempt": None}, {"last_success": None}, {"last_attempt": "yesterday", "last_success": "yesterday"},
    {"last_attempt": "2026-10-24T08:00:01+00:00"}, {"last_attempt": "2026-02-30T08:00:00+00:00", "last_success": "2026-02-30T08:00:00+00:00"},
    {"last_attempt": "2026-10-24 08:00:00", "last_success": "2026-10-24 08:00:00"},
    {"message": "合成分页未完成，账号只是保存过授权。"},
    {"message": "本轮观察 1 单，取得详情 2 单、运输轨迹 1 件；旧记录和已有详情已保留。；拼多多订单分页尚未完整结束。"},
    {"message": PDD_SUMMARY + "；当前官方页面的登录状态需要核对，本轮未覆盖原有加密会话。"},
])
def test_incomplete_evidence_or_a_later_attempt_never_proves_login_from_saved_credentials(changes):
    health = account_query_health(pdd_partial(**changes))
    assert health["kind"] == "partial" and health["label"] == "查询未完整"
    assert "登录验证通过" not in health["action"]


def test_same_absolute_round_can_be_rendered_in_another_explicit_timezone():
    assert "最近一轮登录验证通过" in account_query_health(
        pdd_partial(last_attempt="2026-10-24T16:00:00+08:00"))["action"]


@pytest.mark.parametrize("status,kind", [("auth_expired", "auth"), ("verification_required", "verification"),
                                          ("network_error", "network"), ("upstream_error", "upstream"),
                                          ("rate_limited", "rate_limit"), ("syncing", "syncing")])
def test_later_real_failure_or_running_state_always_wins_over_old_capture_summary(status, kind):
    health = account_query_health(pdd_partial(status=status))
    assert health["kind"] == kind and "登录验证通过" not in health["action"]


@pytest.mark.parametrize("changes,kind", [({"has_credentials": False}, "unconnected"), ({"enabled": False}, "paused")])
def test_saved_capture_summary_does_not_override_disconnect_or_pause(changes, kind):
    health = account_query_health(pdd_partial(**changes))
    assert health["kind"] == kind and "登录验证通过" not in health["action"]


def test_ready_account_coverage_note_does_not_become_query_failure():
    result = account_query_health({"status": "ready", "has_credentials": True,
                                   "message": "合成来源仅覆盖近三个月的订单，部分只有订单流程。"})
    assert result["kind"] == "ready" and result["tone"] == "success"
    assert "近三个月" in result["reason"]


@pytest.mark.parametrize("changes,kind", [
    ({"enabled": False}, "paused"), ({"enabled": 0}, "paused"),
    ({"has_credentials": False}, "unconnected"),
    ({"has_credentials": 0}, "unconnected"),
])
def test_paused_or_disconnected_accounts_do_not_reuse_stale_success(changes, kind):
    result = account_query_health({"status": "ready", "message": "STALE-SUCCESS", **changes})
    assert result["kind"] == kind and "STALE-SUCCESS" not in result["reason"]


def test_mobile_health_recomputed_and_conflict_evidence_allowlisted():
    account = {"id": "SYNTHETIC-A", "provider": "pdd", "status": "partial",
               "has_credentials": True, "enabled": True, "message": "合成分页未齐",
               "credentials": "NEVER-PUBLIC", "query_health": {"token": "NEVER-PUBLIC", "kind": "ready"}}
    parcel = {"id": "SYNTHETIC-P", "status": "pending", "needs_review": True,
              "status_conflict": True, "owner_conflict": False, "carrier_conflict": "false",
              "manual_override_needs_review": True, "pickup_code_conflict": False,
              "pickup_code_sources": [{"health": "ready", "eligible": True,
                                       "pickup_code": "SYNTHETIC-CODE", "cookies": "NEVER-PUBLIC"}]}
    snapshot = {"accounts": [account], "phones": [], "parcels": [parcel]}
    original = deepcopy(snapshot)
    feed = build_mobile_feed(snapshot)
    assert feed["accounts"][0]["query_health"] == account_query_health(account)
    actual = feed["parcels"][0]
    assert actual["status_conflict"] and actual["manual_override_needs_review"]
    assert not actual["owner_conflict"] and not actual["carrier_conflict"]
    assert actual["pickup_code_sources"][0]["health"] == "ready"
    assert actual["pickup_code_sources"][0]["eligible"] is True
    assert snapshot == original and "NEVER-PUBLIC" not in str(feed)


def test_invalid_message_and_unknown_status_have_readable_safe_fallback():
    value = account_query_health({"status": {"raw": "NEVER-PUBLIC"}, "message": ["NEVER-PUBLIC"]})
    assert value["kind"] == "unknown" and value["reason"] and value["action"]
    assert "NEVER-PUBLIC" not in str(value)


@pytest.mark.parametrize("outcome,kind", [("ready", "ready"), ("partial", "partial"),
                                         ("upstream", "upstream"), ("auth_expired", "auth")])
def test_dashboard_and_mobile_endpoint_use_identical_health_after_query(tmp_path, outcome, kind):
    class SyntheticProvider:
        def sync(self, credentials):
            if outcome in {"upstream", "auth_expired"}:
                raise ProviderError(outcome, "合成平台受控失败说明")
            return SyncResult([], complete=outcome == "ready",
                              warnings=["合成分页未结束"] if outcome == "partial" else [])

    app = create_app(tmp_path, {"pdd": SyntheticProvider()}, scheduler=False)
    with TestClient(app) as client:
        assert client.post("/api/session", json={"code": app.state.store.access_code}).status_code == 200
        account = client.post("/api/accounts", json={"provider": "pdd", "label": "合成测试账号"}).json()
        app.state.store.save_credentials(account["id"], {"cookie": "NEVER-PUBLIC"})
        app.state.sync_one(account["id"])
        dashboard = client.get("/api/dashboard")
        mobile = client.get("/api/mobile-feed")
        assert dashboard.status_code == mobile.status_code == 200
        public = dashboard.json()["accounts"][0]["query_health"]
        assert public == mobile.json()["accounts"][0]["query_health"]
        assert public["kind"] == kind
        assert "NEVER-PUBLIC" not in dashboard.text + mobile.text


@pytest.mark.parametrize("terminal,label", [(False, "范围未查全"), (True, "详情待补齐")])
def test_real_authenticated_pdd_parser_to_store_dashboard_and_feed_has_the_same_bounded_explanation(tmp_path, terminal, label):
    class CaptureProvider:
        calls = 0

        def sync(self, credentials):
            self.calls += 1
            orders = [{"order_sn": identity, "order_goods": [{"goods_name": "合成商品"}],
                       "order_status_prompt": "待收货"} for identity in ("SYNTHETIC_A", "SYNTHETIC_B")]
            pages = [{"endpoint": "order_list_v4", "page": 1, "request_page": 1, "observation_page": 1,
                      "offset": 0, "next_offset": "SYNTHETIC_CURSOR", "next_offset_source": "orders[-1].offset",
                      "count": 2, "terminal": False, "success": True}]
            if terminal:
                pages.append({"endpoint": "order_list_v4", "page": 1, "request_page": 1, "observation_page": 2,
                              "offset": "SYNTHETIC_CURSOR", "next_offset": "", "count": 0, "terminal": True, "success": True})
            bundle = {"schema_version": 1, "provider": "pdd", "account_id": credentials["account_id"],
                      "generation": credentials["generation"], "captured_at": ROUND_TIME,
                      "authenticated": True, "status": "partial", "complete": False,
                      "orders": orders, "pages": pages, "details": [], "shipments": [], "warnings": [],
                      "coverage": {"pagination_stop": "explicit_end" if terminal else "order_limit", "detail_stop": "time_budget"}}
            result = parse_capture_bundle(bundle, credentials)
            assert not result.complete
            invalid = {**bundle, "authenticated": False}
            with pytest.raises(ProviderError) as error:
                parse_capture_bundle(invalid, credentials)
            assert error.value.kind == "auth_expired"
            return result

    provider = CaptureProvider()
    app = create_app(tmp_path, {"pdd": provider}, scheduler=False)
    with TestClient(app) as client:
        client.post("/api/session", json={"code": app.state.store.access_code})
        account = client.post("/api/accounts", json={"provider": "pdd", "label": "合成本轮认证"}).json()
        app.state.store.save_credentials(account["id"], {"account_id": account["id"], "generation": 1,
                                                       "synthetic_private": "NEVER-PUBLIC"})
        app.state.sync_one(account["id"])
        original = app.state.store.account(account["id"])
        assert original["status"] == "partial" and original["last_attempt"] == original["last_success"]
        dashboard, feed = client.get("/api/dashboard").json(), client.get("/api/mobile-feed").json()
        health = dashboard["accounts"][0]["query_health"]
        assert health == feed["accounts"][0]["query_health"]
        assert health["kind"] == "partial" and health["tone"] == "warning" and health["label"] == label
        assert health["reason"] == original["message"] and "本轮观察 2 单，取得详情 0 单" in health["reason"]
        assert health["action"].startswith("最近一轮登录验证通过")
        assert provider.calls == 1 and "NEVER-PUBLIC" not in str(dashboard) + str(feed)
