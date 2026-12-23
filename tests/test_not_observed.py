from copy import deepcopy
from types import SimpleNamespace
import pytest
import app.providers.pdd_assistant as adapter
from app.providers.base import ProviderError,Parcel,SyncResult
from app.managed_sync import ManagedScopeQueries
from app.sync_policy import SyncPolicy
from app.storage import Store

R,P='assistant_receive','assistant_pickup'
CREDS={'account_id':'synthetic','generation':2}
MESSAGE='拼多多收件页面本轮未返回记录，已保留旧数据。'

def bundle():
 return {'schema_version':1,'capture_kind':'pdd_assistant',**CREDS,'preview':False,'complete':False,'producer_complete':False,
  'coverage':'unverified','identity':'unverified','entries':[
   {'kind':'phones','source':'ssr','page':'pickup','data':{'new_binding_list':[]}},
   {'kind':'pickup','source':'ssr','page':'pickup','data':{'count':1,'combine_list':[{'order_sn':'SYNTHETIC_ORDER','tracking_number':'SYNTHETIC_TRACK','shipping_name':'中通','pick_code':'1-2-3456'}]}}],
  'scoped_coverage':{'receive':{'complete':False,'status':'unobserved','reason':'first_screen_only','rows_observed':0},
   'pickup':{'complete':True,'status':'complete','reason':'explicit_count_match','server_count':1,'rows_observed':1}},
  'ssr':[{'page':'search','status':'absent','store_path':'absent','groups':[]},
   {'page':'pickup','status':'available','pickup_count_matches':True,'pickup_server_count':1,'parcel_rows':1}]}

def test_missing_receive_capture_is_controlled_upstream_error_with_pickup_success():
 result=adapter.parse_assistant_bundle(bundle(),CREDS,scopes=(R,P))
 assert set(result.results)=={P}and set(result.errors)=={R}
 assert result.results[P].complete and len(result.results[P].parcels)==1
 assert result.errors[R].kind=='upstream_error'and result.errors[R].message==MESSAGE

@pytest.mark.parametrize('change',[{'complete':True},{'status':'partial'},{'rows_observed':1},{'rows_observed':False},{'reason':'not_observed'}])
def test_other_coverage_inconsistency_remains_schema(change):
 b=bundle();b['scoped_coverage']['receive'].update(change)
 result=adapter.parse_assistant_bundle(b,CREDS,scopes=(R,P))
 assert result.errors[R].kind=='schema'and result.results[P].complete

def test_explicitly_observed_empty_first_screen_stays_partial_not_complete():
 b=bundle();b['entries'].append({'kind':'list','source':'ssr','page':'search','query_type':0,'data':{'track_info_list':[]}})
 b['scoped_coverage']['receive']['status']='partial'
 result=adapter.parse_assistant_bundle(b,CREDS,scopes=(R,P))
 assert R in result.results and not result.results[R].complete and result.results[R].parcels==[]

def test_observed_entry_contradicting_unobserved_flag_stays_schema():
 b=bundle();b['entries'].append({'kind':'list','source':'ssr','page':'search','query_type':0,'data':{'track_info_list':[]}})
 assert adapter.parse_assistant_bundle(b,CREDS,scopes=(R,)).errors[R].kind=='schema'

@pytest.mark.parametrize('data',[{}, {'unexpected_list':[]}])
def test_present_list_without_receive_field_is_not_hidden_as_unobserved(data):
 b=bundle();b['entries'].append({'kind':'list','source':'ssr','page':'search','query_type':0,'data':data})
 assert adapter.parse_assistant_bundle(b,CREDS,scopes=(R,)).errors[R].kind=='schema'

@pytest.mark.parametrize('kind,message',[('upstream_error','SYNTHETIC_PRIVATE'),('schema',MESSAGE),('auth_expired',MESSAGE),('unavailable',MESSAGE)])
def test_only_exact_internal_not_observed_error_can_pass_sanitization(monkeypatch,kind,message):
 def fail(*_):raise ProviderError(kind,message)
 monkeypatch.setattr(adapter,'_receive',fail)
 error=adapter.parse_assistant_bundle(bundle(),CREDS,scopes=(R,)).errors[R]
 assert error.kind=='schema'and'SYNTHETIC_PRIVATE'not in error.message

def test_invalid_identity_in_an_observed_list_stays_schema():
 b=bundle();b['entries'].append({'kind':'list','source':'ssr','page':'search','query_type':0,'data':{'track_info_list':[{'order_sn':'','tracking_number':''}]}})
 b['scoped_coverage']['receive'].update(status='partial',rows_observed=1)
 assert adapter.parse_assistant_bundle(b,CREDS,scopes=(R,)).errors[R].kind=='schema'

def test_not_observed_scope_failure_preserves_old_rows_clock_and_login(tmp_path,monkeypatch):
 import app.storage as storage
 store=Store(tmp_path);aid=store.add_account('pdd','SYNTHETIC')['id'];store.save_credentials(aid,CREDS,confirmed=True)
 version=store.account(aid)['credentials_version'];rev=store.configure_source_scopes(aid,[R,P],expected_version=version)['revision']
 monkeypatch.setattr(storage,'now',lambda:'2026-01-01T00:00:00+00:00')
 old=Parcel(R+':OLD',tracking_number='SYNTHETIC_OLD_TRACK',carrier='中通',status='pending',pickup_code='9-8-7654')
 assert store.success(aid,SyncResult([old],complete=False,source_scope=R),expected_version=version,expected_scope_revision=rev)
 original=store.query('SELECT * FROM source_parcels WHERE source_scope=?',(R,))
 monkeypatch.setattr(storage,'now',lambda:'2026-10-27T00:00:00+00:00')
 provider=SimpleNamespace(sync_assistant=lambda *_,**kwargs:adapter.parse_assistant_bundle(bundle(),CREDS,scopes=kwargs['scopes']))
 outcome=ManagedScopeQueries(store,SyncPolicy()).run(store.account(aid,secret=True),provider,(P,R))
 assert outcome.changed and outcome.outcome=='failed'
 assert store.query('SELECT * FROM source_parcels WHERE source_scope=?',(R,))==original
 source={x['source_scope']:x for x in store.source_scopes(aid)}
 assert source[R]['status']=='upstream_error'and source[R]['message']==MESSAGE
 assert source[R]['last_success']=='2026-01-01T00:00:00+00:00'and source[P]['status']=='ready'
 assert store.account(aid)['auth_state']=='authenticated'
 store.db.close()
