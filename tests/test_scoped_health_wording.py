"""Controlled successful-round wording; never changes auth/completeness."""
from copy import deepcopy
import pytest
from app.account_health import account_query_health, account_login_state


STAMP = "2026-10-23T04:05:06+00:00"


def account(provider="jd"):
    return {"provider": provider, "status": "partial", "enabled": 1, "has_credentials": True,
        "credentials_version": 7, "auth_version": 7, "auth_state": "authenticated",
        "last_attempt": STAMP, "last_success": STAMP,
        "message": "京东已返回订单列表，其中 2 个独立业务详情暂不支持；其他可读订单已更新，旧记录已保留。"}


def assistant(count=10):
    value = account("pdd")
    value.update(source_scope_revision=3, message="已启用查询范围尚未全部取得完整结果", source_scopes=[
        {"source_scope": "", "enabled": 0, "status": "schema", "last_attempt": "", "last_success": "", "message": "旧购物范围停查"},
        {"source_scope": "assistant_pickup", "enabled": 1, "status": "ready", "last_attempt": STAMP, "last_success": STAMP, "message": "联网查询成功"},
        {"source_scope": "assistant_receive", "enabled": 1, "status": "partial", "last_attempt": STAMP, "last_success": STAMP,
         "message": f"收件清单本轮{count}条（首屏，非全量）。"}])
    return value


def test_controlled_jd_partial_list_keeps_warning_and_full_message_but_explains_updated_orders():
    value = account()
    before = deepcopy(value)
    health = account_query_health(value)
    assert health["kind"] == "partial" and health["tone"] == "warning"
    assert health["label"] == "订单已更新"
    assert health["reason"] == "2单详情暂不支持，其他可读订单/物流已更新；无需重新登录。"
    assert account_login_state(value)["label"] == "已登录" and value == before


@pytest.mark.parametrize("change", [{"last_attempt": "2026-10-24T04:05:06+00:00"},
    {"auth_version": 6}, {"message": "京东返回业务错误"}, {"message": "其他信息；京东已返回订单列表，其中 2 个独立业务详情暂不支持；"},
    {"last_success": None}])
def test_jd_positive_wording_requires_current_authenticated_controlled_success(change):
    value = account()
    value.update(change)
    assert account_query_health(value)["label"] != "订单已更新"


@pytest.mark.parametrize("count", [0, 10, 300])
def test_ready_pickup_and_same_round_partial_receive_have_specific_health(count):
    value = assistant(count)
    before = deepcopy(value)
    health = account_query_health(value)
    assert health["kind"] == "partial" and health["tone"] == "warning"
    assert health["label"] == "待取已更新"
    assert f"收件清单本轮{count}条（首屏，非全量）" in health["reason"]
    assert account_login_state(value)["label"] == "已登录" and value == before


@pytest.mark.parametrize("bad", ["old_pickup", "old_receive", "scope_error", "pickup_paused",
    "missing_scope", "auth_generation", "uncontrolled_count", "oversize_count", "legacy_failed", "missing_revision"])
def test_assistant_positive_wording_cannot_borrow_old_scope_auth_or_generic_messages(bad):
    value = assistant()
    pickup, receive = value["source_scopes"][1:]
    if bad in {"old_pickup", "old_receive"}:
        row = pickup if bad == "old_pickup" else receive
        row.update(last_attempt="2026-10-22T04:05:06+00:00", last_success="2026-10-22T04:05:06+00:00")
    elif bad == "scope_error":
        receive["status"] = "schema"
    elif bad == "pickup_paused":
        pickup["enabled"] = 0
    elif bad == "missing_scope":
        value["source_scopes"].pop()
    elif bad == "auth_generation":
        value["auth_version"] = 6
    elif bad == "uncontrolled_count":
        receive["message"] = "当前已取得10条详情"
    elif bad == "oversize_count":
        receive["message"] = "收件清单本轮301条（首屏，非全量）。"
    elif bad == "legacy_failed":
        value["source_scopes"][0]["enabled"] = 1
    else:
        value.pop("source_scope_revision")
    assert account_query_health(value)["label"] != "待取已更新"


@pytest.mark.parametrize("provider", ["jd", "pdd"])
@pytest.mark.parametrize("status,label", [("auth_expired", "需重新登录"), ("verification_required", "需要验证"),
    ("network_error", "网络失败"), ("schema", "解析失败"), ("rate_limited", "请求受限")])
def test_authentication_and_failed_query_always_take_precedence(provider, status, label):
    value = account() if provider == "jd" else assistant()
    value["status"] = status
    assert account_query_health(value)["label"] == label
