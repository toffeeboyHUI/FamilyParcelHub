"""Synthetic phone/account grouping; no upstream login or SMS traffic."""
import json
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.providers.base import Parcel, SyncResult

A, B = '19911110000', '19922220000'  # Same mask, distinct complete identities.

@pytest.fixture
def hub(tmp_path):
    app=create_app(tmp_path,providers={name:object() for name in ('cainiao','fengchao','jd','pdd')},scheduler=False)
    store=app.state.store
    store.import_phones([{'owner':'合成家人甲','phone':A},{'owner':'合成家人乙','phone':B}])
    ids={r['phone']:r['id'] for r in store.query('SELECT id,phone FROM phones')}
    with TestClient(app) as client:
        assert client.post('/api/session',json={'code':store.access_code}).status_code==200
        yield app,client,ids
    store.db.close()

def dash(client):
    r=client.get('/api/dashboard');assert r.status_code==200;return r.json()

def test_full_phone_matches_only_and_no_owner_or_mask_guess(hub):
    app,c,ids=hub;s=app.state.store
    exact=s.add_account('fengchao','合成完整号',phone=A)['id']
    masked=s.add_account('cainiao','合成掩码',owner='合成家人甲',phone='199****0000')['id']
    unassigned=s.add_account('pdd','合成同名',owner='合成家人甲')['id']
    accounts={a['id']:a for a in dash(c)['accounts']}
    assert accounts[exact]['phone_id']==ids[A] and accounts[exact]['identity_source']=='exact_phone'
    assert accounts[masked]['phone_id'] is None and accounts[unassigned]['phone_id'] is None
    assert all(x['id']!=ids[B] or not x['connections'] for x in dash(c)['phones'])

def test_grouping_preserves_credentials_version_parcels_and_override(hub):
    app,c,ids=hub;s=app.state.store
    aid=s.add_account('pdd','合成买家账号')['id']
    s.save_credentials(aid,{'account_id':'SYNTHETIC','generation':7})
    s.success(aid,SyncResult([Parcel('SYNTHETIC_SOURCE','SYNTHETIC_TRACK','合成快递','pending')]))
    pid=s.parcels()[0]['id'];s.set_collected(pid,True)
    before=s.query('SELECT credentials,credentials_version FROM accounts WHERE id=?',(aid,))[0]
    payload=s.query('SELECT payload FROM source_parcels')[0]['payload']
    for target in (ids[A],ids[B],None):
        assert c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':target}).status_code==200
        a=next(a for a in dash(c)['accounts'] if a['id']==aid)
        assert a['phone_id']==target and a['has_credentials']
        assert s.query('SELECT credentials,credentials_version FROM accounts WHERE id=?',(aid,))[0]==before
        assert s.query('SELECT payload FROM source_parcels')[0]['payload']==payload
        assert s.parcels()[0]['manual_collected']
    assert s.account(aid,secret=True)['phone']==''
    assert dash(c)['accounts'][0]['identity_source'] is None

def test_multiple_platform_and_multiple_same_platform_accounts_are_preserved(hub):
    app,c,ids=hub
    created=[]
    for platform in ('fengchao','fengchao','pdd','jd','cainiao'):
        r=c.post('/api/accounts',json={'provider':platform,'label':'合成账号','phone_id':ids[A]})
        assert r.status_code==200
        a=r.json();created.append(a['id']);assert a['phone_id']==ids[A]
    d=dash(c);phone=next(p for p in d['phones'] if p['id']==ids[A])
    assert {x['account_id'] for x in phone['connections']}==set(created)
    assert sum(a['provider']=='fengchao' and a['phone_id']==ids[A] for a in d['accounts'])==2
    assert all(not a['has_credentials'] for a in d['accounts'])
    assert all(app.state.store.account(aid,secret=True)['phone']==A for aid in created)

@pytest.mark.parametrize('body', [{'phone_id':'SYNTHETIC_MISSING'}, {'phone_id':None,'phone':'extra'},{}])
def test_identity_invalid_payload_does_not_change_existing_data(hub,body):
    app,c,ids=hub;s=app.state.store;aid=s.add_account('jd','合成',phone=A)['id']
    before=s.account(aid,secret=True)
    assert c.patch(f'/api/accounts/{aid}/identity',json=body).status_code in (404,422)
    assert s.account(aid,secret=True)==before

@pytest.mark.parametrize('body',[
 {'provider':'pdd','label':'合成','phone_id':'SYNTHETIC_MISSING'},
 {'provider':'pdd','label':'合成','phone_id':'USE_A','phone':B},
])
def test_new_invalid_grouping_is_rejected_before_account_creation(hub,body):
    app,c,ids=hub;body={**body}
    if body.get('phone_id')=='USE_A':body['phone_id']=ids[A]
    assert c.post('/api/accounts',json=body).status_code in (400,404)
    assert not app.state.store.accounts()

def test_grouping_is_authenticated_and_returns_no_credentials(hub):
    app,c,ids=hub;s=app.state.store;aid=s.add_account('jd','合成')['id']
    secret='SYNTHETIC_COOKIE_NEVER_RETURN'
    s.save_credentials(aid,{'cookies':{'synthetic':secret}})
    assert secret not in c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':ids[A]}).text
    assert secret not in json.dumps(dash(c))
    c.cookies.clear()
    assert c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':ids[B]}).status_code==401
    assert c.patch(f'/api/phones/{ids[A]}',json={'owner':'合成','note':''}).status_code==401

def test_edit_phone_changes_only_display_name_and_note(hub):
    app,c,ids=hub;s=app.state.store
    aid=s.add_account('fengchao','合成',phone=A)['id'];s.save_credentials(aid,{'authorization':'SYNTHETIC'})
    before=s.account(aid,secret=True)
    assert c.patch(f'/api/phones/{ids[A]}',json={'owner':' 合成新称呼 ','note':' 合成备注 '}).status_code==200
    p=next(p for p in dash(c)['phones'] if p['id']==ids[A])
    assert p['owner']=='合成新称呼' and p['note']=='合成备注' and p['phone']==A
    assert s.account(aid,secret=True)==before
    assert c.patch(f'/api/phones/{ids[A]}',json={'owner':'合成','phone':B}).status_code==422
    assert c.patch(f'/api/phones/{ids[A]}',json={'owner':'  '}).status_code==400

def test_association_survives_app_restart_without_credential_change(hub,tmp_path):
    app,c,ids=hub;s=app.state.store
    aid=s.add_account('pdd','合成')['id'];s.save_credentials(aid,{'account_id':aid,'generation':4})
    assert c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':ids[B]}).status_code==200
    # A second app over the same saved directory reads only metadata; no login.
    second=create_app(s.root,providers={'pdd':object()},scheduler=False)
    with TestClient(second) as other:
        assert other.post('/api/session',json={'code':second.state.store.access_code}).status_code==200
        a=next(a for a in dash(other)['accounts'] if a['id']==aid)
        assert a['phone_id']==ids[B] and a['identity_source']=='explicit' and a['has_credentials']
    second.state.store.db.close()

def test_bound_sms_rejects_other_phone_before_provider_call(hub):
    app,c,ids=hub
    r=c.post('/api/accounts',json={'provider':'fengchao','label':'合成','phone_id':ids[A]});aid=r.json()['id']
    # Provider is an object with no start_sms method: rejection must precede it.
    assert c.post(f'/api/accounts/{aid}/sms',json={'phone':B}).status_code==409
    assert app.state.store.account(aid,secret=True)['phone']==A

def test_verified_fengchao_cannot_be_relabelled_as_another_logged_in_phone(hub):
    app,c,ids=hub;s=app.state.store
    aid=s.add_account('fengchao','合成原号',phone=A)['id']
    s.save_credentials(aid,{'authorization':'SYNTHETIC','phone':A})
    before=s.account(aid,secret=True)
    assert c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':ids[B]}).status_code==409
    assert s.account(aid,secret=True)==before
    assert c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':None}).status_code==200
    assert c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':ids[B]}).status_code==409
    assert c.patch(f'/api/accounts/{aid}/identity',json={'phone_id':ids[A]}).status_code==200

def test_bound_fengchao_import_rejects_conflicting_complete_phone(hub):
    app,c,ids=hub;s=app.state.store
    aid=c.post('/api/accounts',json={'provider':'fengchao','label':'合成','phone_id':ids[A]}).json()['id']
    assert c.post(f'/api/accounts/{aid}/credentials',json={'content':json.dumps({'authorization':'SYNTHETIC','phone':B})}).status_code==409
    assert not s.account(aid)['has_credentials']
