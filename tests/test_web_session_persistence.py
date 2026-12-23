import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.cainiao import CainiaoProvider
from app.providers.jd import JdProvider
from app.storage import Store


def test_jd_reopens_encrypted_scoped_cookies_after_restart(tmp_path):
    def first(request):
        assert request.headers["cookie"] == "thor=SYNTH_LEGACY"
        return httpx.Response(200, json={"success": True, "data": {"orderList": [], "totalNum": 0}},
                              headers=[
                                  ("set-cookie", "thor=SYNTH_ROTATED; Domain=.jd.com; Path=/; Max-Age=3600; Secure"),
                                  ("set-cookie", "thor=SYNTH_SCOPED; Path=/api; Max-Age=1800; Secure"),
                              ])

    store = Store(tmp_path)
    account = store.add_account("jd", "合成账号")["id"]
    old = {"cookie": "thor=SYNTH_LEGACY"}
    store.save_credentials(account, old)
    provider = JdProvider(transport=httpx.MockTransport(first), request_interval=0)
    assert store.success(account, provider.sync(old))
    store.db.close()

    calls = []

    def second(request):
        calls.append(request)
        if request.url.host == "passport.jd.com":
            assert request.headers["cookie"] == "thor=SYNTH_ROTATED"
            return httpx.Response(200, json={"Identity": {"IsAuthenticated": True}})
        assert request.headers["cookie"] == "thor=SYNTH_SCOPED; thor=SYNTH_ROTATED"
        return httpx.Response(200, json={"success": True, "data": {"orderList": [], "totalNum": 0}})

    reopened = Store(tmp_path)
    try:
        saved = reopened.account(account, secret=True)["credentials"]
        assert len(saved["cookie_jar"]) == 2
        assert all(type(cookie["expires"]) is int and cookie["secure"] for cookie in saved["cookie_jar"])
        provider = JdProvider(transport=httpx.MockTransport(second), request_interval=0)
        assert provider.sync(saved).complete
        assert provider.check_session(saved)["authenticated"]
        for cookie in saved["cookie_jar"]:
            cookie["expires"] = 1
        with pytest.raises(ProviderError, match="网页 Cookie"):
            provider.sync(saved)
        assert len(calls) == 2
    finally:
        reopened.db.close()


def test_cainiao_round_trip_keeps_expiry_and_host_only_scope():
    p = CainiaoProvider(sleep=lambda _: None, transport=httpx.MockTransport(lambda request: httpx.Response(
        200, headers=[
            ("set-cookie", "cookie2=SYNTH_ROOT; Domain=.taobao.com; Path=/; Max-Age=3600; Secure"),
            ("set-cookie", "local=SYNTH_HOST; Path=/; Max-Age=1800; Secure"),
        ])))
    with p._client() as client:
        client.get("https://taobao.com/")
        snapshot = p._export(client)
    request_headers = []

    def capture(request):
        request_headers.append(request.headers.get("cookie", ""))
        return httpx.Response(200)

    restarted = CainiaoProvider(transport=httpx.MockTransport(capture))
    with restarted._client(snapshot) as client:
        client.get("https://api.taobao.com/")
        client.get("https://taobao.com/")
    assert request_headers == ["cookie2=SYNTH_ROOT", "cookie2=SYNTH_ROOT; local=SYNTH_HOST"]
    for cookie in snapshot["cookie_jar"]:
        cookie["expires"] = 1
    with restarted._client(snapshot) as client:
        client.get("https://taobao.com/")
    assert request_headers[-1] == ""
