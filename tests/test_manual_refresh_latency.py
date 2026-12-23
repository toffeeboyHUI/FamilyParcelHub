"""Synthetic refresh priority, no external accounts."""
from types import SimpleNamespace
from app import main
from app.providers.base import Parcel, SyncResult

class Provider:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls
    def sync(self, credentials):
        self.calls.append(self.name+":"+credentials["synthetic_label"])
        return SyncResult([Parcel("SYNTHETIC_"+self.name, tracking_number="SYNTHETIC_"+self.name,
                                 carrier="合成快递", status="pending", pickup_code="1-2-003")])
    def sync_assistant(self, credentials, *, scopes):
        self.calls.append("assistant:"+credentials["synthetic_label"])
        assert tuple(scopes) == ("assistant_pickup", "assistant_receive")
        results = {}
        for scope in scopes:
            row = Parcel(scope+":SYNTHETIC_PACKET", tracking_number="SYNTHETIC_ASSISTANT_WAYBILL",
                         carrier="中通", status="pending", pickup_code="1-2-003")
            results[scope] = SyncResult([row], source_scope=scope, complete=scope=="assistant_pickup",
                current_inventory_source_ids=(row.source_id,) if scope=="assistant_pickup" else ())
        return SimpleNamespace(results=results, errors={})

def test_current_native_assistant_pickups_precede_jd_history_but_legacy_shopping_does_not(tmp_path, monkeypatch):
    monkeypatch.delenv("HUB_MOBILE_REPORT_DIR", raising=False)
    calls=[]
    app=main.create_app(tmp_path, {name:Provider(name,calls) for name in ("fengchao","cainiao","jd","pdd")}, scheduler=False)
    store=app.state.store
    try:
        for provider,label,managed in [("jd","history",False),("pdd","legacy",False),
                ("pdd","native",True),("cainiao","station",False),("fengchao","locker",False)]:
            aid=store.add_account(provider,"合成刷新来源")["id"]
            store.save_credentials(aid,{"synthetic_label":label})
            if managed:
                account=store.account(aid)
                store.configure_source_scopes(aid,("assistant_receive","assistant_pickup"),
                    expected_version=account["credentials_version"],expected_scope_revision=0)
        app.state.sync_all(manual=True)
        assert calls == ["fengchao:locker","cainiao:station","assistant:native","jd:history","pdd:legacy"]
        assert all(a["enabled"] for a in store.accounts())
        assert len(calls)==5
    finally:
        store.db.close()

def test_receive_only_managed_source_does_not_jump_ahead_of_order_query(tmp_path, monkeypatch):
    monkeypatch.delenv("HUB_MOBILE_REPORT_DIR", raising=False)
    calls=[]
    pdd=Provider("pdd",calls)
    def receive_only(credentials, *, scopes):
        calls.append("assistant:receive-only")
        assert tuple(scopes)==("assistant_receive",)
        return SimpleNamespace(results={"assistant_receive":SyncResult([],source_scope="assistant_receive",complete=False)},errors={})
    pdd.sync_assistant=receive_only
    app=main.create_app(tmp_path,{"pdd":pdd,"jd":Provider("jd",calls)},scheduler=False)
    store=app.state.store
    try:
        aid=store.add_account("pdd","合成仅收件来源")["id"]
        store.save_credentials(aid,{"synthetic_label":"receive-only"})
        account=store.account(aid)
        store.configure_source_scopes(aid,("assistant_receive",),expected_version=account["credentials_version"],expected_scope_revision=0)
        jid=store.add_account("jd","合成购物来源")["id"]
        store.save_credentials(jid,{"synthetic_label":"history"})
        app.state.sync_all(manual=True)
        assert calls==["jd:history","assistant:receive-only"]
    finally:
        store.db.close()
