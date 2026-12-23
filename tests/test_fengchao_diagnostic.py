"""The optional NAS diagnostic exposes structure, never synthetic secrets."""

import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from app.storage import Store


def load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "fengchao_safe_diagnostic.py"
    spec = importlib.util.spec_from_file_location("synthetic_fc_diagnostic", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_summary_does_not_reflect_messages_rows_headers_or_unknown_keys():
    script = load_script()
    secret = "SYNTHETIC_PRIVATE_VALUE_NEVER_RETURNED"
    result = script.summary(httpx.Response(200, json={
        "success": False, "code": 150300001, "msg": secret, secret: secret,
        "data": {"total": 0, "cabinets": [{"address": secret, "boxes": [{"packages": [{"code": secret}]}]}]},
    }, headers={"authorization": secret}))
    assert secret not in json.dumps(result)
    assert result["code"] == "150300001" and result["packages_count"] == 1
    assert result["top"]["other_key_count"] == 1


@pytest.mark.parametrize("history_only", [False, True])
def test_diagnostic_reads_owned_credentials_and_makes_exactly_one_selected_query(tmp_path, monkeypatch, history_only):
    script = load_script()
    store = Store(tmp_path)
    account_id = store.add_account("fengchao", "合成诊断账号", phone="19900000000")["id"]
    token, device = "SYNTHETIC_OWNED_TOKEN", "SYNTHETIC_OWNED_DEVICE"
    store.save_credentials(account_id, {"authorization": token, "device_id": device})
    store.failure(account_id, "upstream_error", "合成只读诊断")
    before = store.account(account_id)
    calls = []

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["verify"] is True and kwargs["follow_redirects"] is False
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url, **kwargs):
            assert not history_only
            calls.append(url)
            assert url.endswith("/post/mobilePick/queryWaitPick")
            assert kwargs["headers"]["Authorization"] == token
            assert device in kwargs["headers"]["User-Agent"]
            return httpx.Response(200, json={"success": True, "data": {"cabinets": None, "total": 0}})
        def post(self, url, **kwargs):
            assert history_only
            calls.append(url)
            assert url.endswith("/post/express/pageQuery4App")
            assert kwargs["headers"]["Authorization"] == token
            assert kwargs["data"] == {"expressStatus": "2", "pageNo": "1", "pageSize": "50"}
            return httpx.Response(200, json={"success": True, "data": {"expressInfoDtos": [], "total": 0}})

    monkeypatch.setenv("HUB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(script.httpx, "Client", Client)
    try:
        result = script.run(history_only=history_only)
        assert len(calls) == 1
        if history_only:
            assert result["stage"] == "history" and result["history_list_count"] == 0
            assert "cabinets_type" not in result
        else:
            assert result["stage"] == "pending" and result["cabinets_type"] == "NoneType"
        assert result["total"] == 0
        assert token not in json.dumps(result) and device not in json.dumps(result)
        assert store.account(account_id) == before
    finally:
        store.db.close()


@pytest.mark.parametrize("field", ["expressInfoDtos", "data"])
@pytest.mark.parametrize("rows", [None, []])
def test_history_summary_distinguishes_explicit_empty_list_from_null_without_values(field, rows):
    script = load_script()
    secret = "SYNTHETIC_HISTORY_MESSAGE_NEVER_RETURNED"
    result = script.summary(httpx.Response(200, json={
        "success": True, "code": "030100000", "msg": secret, "data": {field: rows, "total": 0},
    }), history_only=True)
    assert result["history_list_key"] == field
    assert result["history_list_type"] == ("NoneType" if rows is None else "list")
    assert result["history_list_count"] == (None if rows is None else 0)
    assert secret not in json.dumps(result)
