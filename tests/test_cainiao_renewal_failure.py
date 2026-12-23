"""Synthetic MTOP renewal survives later ordinary failure, never failed cookies."""
import httpx
import pytest
from app.providers.cainiao import CainiaoProvider, COUNT, PDS_LIST, RELATIONS
from app.providers.base import ProviderError

@pytest.mark.parametrize('failure,kind',[(500,'upstream_error'),(403,'verification_required'),(429,'rate_limited')])
def test_verified_renewal_only_on_ordinary_failure(failure,kind):
    calls=[]
    def handle(r):
        calls.append(r)
        if COUNT in str(r.url):
            return httpx.Response(200,json={'ret':['SUCCESS'],'data':{'result':0}},headers={'Set-Cookie':'_m_h5_tk=SYNTH_REFRESH_9999999999999; Domain=.taobao.com; Path=/'})
        return httpx.Response(failure,headers={'Set-Cookie':'_m_h5_tk=SYNTH_FAILED_9999999999999; Domain=.taobao.com; Path=/'})
    p=CainiaoProvider(transport=httpx.MockTransport(handle),sleep=lambda _:None)
    with pytest.raises(ProviderError) as e:p.sync({'cookies':{'_m_h5_tk':'SYNTH_OLD_9999999999999'}})
    assert e.value.kind==kind
    if failure==500:
        update=e.value.credentials_update
        assert update['cookies']['_m_h5_tk']=='SYNTH_REFRESH_9999999999999'
        assert 'SYNTH_FAILED' not in repr(update)
    else:assert not hasattr(e.value,'credentials_update')

@pytest.mark.parametrize("failure", [401, 403, 500, 200])
def test_optional_relation_failure_keeps_verified_list_and_successful_cookie(failure):
    def handle(request):
        if COUNT in request.url.path:
            return httpx.Response(200, json={"ret": ["SUCCESS"], "data": {"result": 1}})
        if PDS_LIST.lower() in request.url.path:
            return httpx.Response(200, json={"ret": ["SUCCESS"], "data": {
                "packages": [{"packageId": "SYNTH_PACKAGE", "mailNo": "SYNTH_TRACK",
                              "logisticsStatus": "TRANSPORT"}], "currentPage": 1, "totalPage": 1}},
                headers={"Set-Cookie": "cookie2=SYNTH_SAFE; Domain=.taobao.com; Path=/"})
        assert RELATIONS in request.url.path
        return httpx.Response(failure, json={"ret": ["FAIL_SYS_SESSION_EXPIRED::synthetic"]},
            headers={"Set-Cookie": "cookie2=SYNTH_FAILED; Domain=.taobao.com; Path=/"})

    provider = CainiaoProvider(transport=httpx.MockTransport(handle), sleep=lambda _: None)
    result = provider.sync({"cookies": {"cookie2": "SYNTH_INITIAL"}})
    assert result.complete and len(result.parcels) == 1
    assert "亲友备注" in " ".join(result.warnings)
    assert result.credentials["cookies"]["cookie2"] == "SYNTH_SAFE"
