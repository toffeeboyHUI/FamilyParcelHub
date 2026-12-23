"""Synthetic only: foreign details never receive any authorized request."""
import pytest
from test_jd import modern_provider, modern_order, MODERN_CREDENTIALS
from app.providers.base import ProviderError

@pytest.mark.parametrize("url",["https://shop.invalid/order/SYNTH", "https://foreign.invalid/activity?id=SYNTH"])
def test_external_detail_stays_in_ledger_and_other_orders_update(url):
 p,calls=modern_provider([{"success":True,"data":{"orderList":[modern_order("SYNTH_FOREIGN",url=url),modern_order()],"totalNum":2}}])
 r=p.sync(MODERN_CREDENTIALS)
 assert not r.complete and len(calls)==3
 assert all(q.url.host in {"api.m.jd.com","details.jd.com"} for q in calls)
 assert any(x.order_id=="SYNTH_FOREIGN" and x.record_kind=="order" and not x.tracking_number for x in r.parcels)
 assert any(x.tracking_number for x in r.parcels)

@pytest.mark.parametrize("url",["https://foreign.invalid/login", "https://foreign.invalid/pay", "https://u:p@foreign.invalid/item", "https://foreign.invalid:444/item", "https://127.0.0.1/item", "https://foreign.invalid/%2563ancel", "file:///SYNTH"])
def test_invalid_or_sensitive_links_are_hard_errors_and_never_requested(url):
 p,calls=modern_provider([{"success":True,"data":{"orderList":[modern_order(url=url)],"totalNum":1}}])
 with pytest.raises(ProviderError):p.sync(MODERN_CREDENTIALS)
 assert len(calls)==1
