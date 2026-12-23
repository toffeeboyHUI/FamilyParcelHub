"""Synthetic regression: one changed detail cannot freeze all buyer orders."""
import json
import httpx
import pytest
from app.providers.base import Parcel, ProviderError, SyncResult
from app.providers.jd import JdProvider
from app.storage import Store
from test_jd import MODERN_CREDENTIALS, modern_order, modern_detail


def provider(bad_html, status=200, bad_wares=None):
    calls = []
    items = [modern_order('SYNTH_BAD'), modern_order('SYNTH_GOOD')]
    if bad_wares is not None:
        items[0]['wareList'] = [{'name': n} for n in bad_wares]
    def handle(r):
        calls.append(r)
        if r.url.host == 'details.jd.com':
            if r.url.params['orderid'] == 'SYNTH_BAD':
                return httpx.Response(status, text=bad_html)
            return httpx.Response(200, text=''.join(
                f'<input type="hidden" id="{k}" value="SYNTH">'
                for k in ('orderStatus','orderType','orderStoreId','pickDate')))
        if r.url.params['functionId'] == 'pcorder_center_list':
            return httpx.Response(200, json={'success':True,'data':{'orderList':items,'totalNum':2}})
        assert json.loads(r.url.params['body'])['orderId'] == 'SYNTH_GOOD'
        return httpx.Response(200, json=modern_detail(tracking='SYNTH_GOOD_WB'))
    return JdProvider(transport=httpx.MockTransport(handle), request_interval=0), calls


@pytest.mark.parametrize('html', ['<html></html>', '<div class="order-state">已完成</div>',
    '<p>运单号： SYNTH_OLD</p>', '<div id="track-table">2026-10-21 10:00:00 待取件</div>'])
def test_bad_detail_preserves_physical_source_and_other_orders_update(tmp_path, html):
    p, calls = provider(html)
    result = p.sync(MODERN_CREDENTIALS)
    assert not result.complete
    assert any('1单物流详情解析失败' in s for s in result.warnings)
    assert {x.order_id for x in result.parcels} == {'SYNTH_BAD','SYNTH_GOOD'}
    assert [x for x in result.parcels if x.order_id=='SYNTH_BAD'][0].record_kind == 'order'
    assert len(calls) == 4
    store = Store(tmp_path)
    try:
        aid = store.add_account('jd','Synthetic')['id']
        old = Parcel('SYNTH_BAD:package:SYNTH_OLD',order_id='SYNTH_BAD',
                     tracking_number='SYNTH_OLD',status='pending',pickup_code='3-2-1234')
        store.success(aid,SyncResult([old]))
        before = store.query('SELECT * FROM source_parcels WHERE account_id=? AND source_id=?',(aid,old.source_id))[0]
        store.success(aid,result)
        after = store.query('SELECT * FROM source_parcels WHERE account_id=? AND source_id=?',(aid,old.source_id))[0]
        assert after == before
        assert any(x['tracking_number']=='SYNTH_GOOD_WB' for x in store.parcels())
    finally:
        store.db.close()


def test_legacy_real_waybill_and_dated_trace_read_without_modern_hidden_fields():
    html = '<p>运单号： SYNTH_LEGACY 快递公司：中通</p><ul class="track-list"><li>2026-10-21 10:00:00 合成：快件已揽收</li></ul>'
    p, calls = provider(html)
    result = p.sync(MODERN_CREDENTIALS)
    assert result.complete and len(calls)==4
    bad = next(x for x in result.parcels if x.order_id=='SYNTH_BAD')
    assert bad.tracking_number == 'SYNTH_LEGACY' and bad.events


@pytest.mark.parametrize('status,kind',[(401,'auth'),(403,'verification'),(429,'rate_limit'),(500,'network')])
def test_real_transport_and_authorization_failures_not_swallowed(status,kind):
    p,calls=provider('',status)
    with pytest.raises(ProviderError) as e:
        p.sync(MODERN_CREDENTIALS)
    assert e.value.kind==kind and len(calls)==2


@pytest.mark.parametrize('html,kind',[( '<title>欢迎登录</title>','auth'),('<title>安全验证</title>','verification')])
def test_official_challenge_page_is_not_partial_success(html,kind):
    p,_=provider(html)
    with pytest.raises(ProviderError) as e:
        p.sync(MODERN_CREDENTIALS)
    assert e.value.kind==kind


@pytest.mark.parametrize('wares,reading', [
    (['【赠品】京东读书VIP（9天，登录京东读书APP查看）'],True),
    (['京东读书VIP(30天,登录京东读书APP查看)'],True),
    (['【赠品】京东读书VIP（9天，登录京东读书APP查看）','合成实物书籍'],False),
    (['京东读书VIP礼盒'],False),
    (['赠品图书'],False),
    (['京东读书VIP（9天，登录京东读书APP查看）实物套装'],False),
])
def test_only_exact_digital_entitlement_not_physical_or_mixed_orders(wares,reading):
    p,calls=provider('<html>合成未知详情</html>',bad_wares=wares)
    r=p.sync(MODERN_CREDENTIALS)
    assert not r.complete and len(calls)==4
    ledger=next(x for x in r.parcels if x.order_id=='SYNTH_BAD')
    assert ledger.record_kind=='order' and not ledger.pickup_code and not ledger.tracking_number
    assert ('数字权益' in ledger.status_raw)==reading
    assert any('物流详情解析失败' in w for w in r.warnings)==(not reading)
