"""Synthetic account identity and move flows; no platform or NAS traffic."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import SyncResult

A, B = "19911110000", "19922220000"
CID = "a" * 48


class SyntheticProvider:
    def __init__(self, name, identity):
        self.name, self.identity = name, identity
        self.polls = self.commits = self.finishes = 0

    def start_qr(self):
        return {"challenge_id": CID, "qr_content": "SYNTHETIC_QR"}

    def poll_qr(self, _):
        self.polls += 1
        return {"status": "confirmed", "credentials": {"cookie": "SYNTHETIC_PRIVATE"}, "account_identity": self.identity}

    def start_browser(self, aid):
        self.aid = aid
        return {"challenge_id": CID}

    def poll_browser(self, _):
        self.polls += 1
        if self.name == "pdd":
            return {"status": "identity_required", "account_id": self.aid, "base_generation": 0, "account_identity": self.identity}
        return {"status": "confirmed", "account_id": self.aid,
            "credentials": {"cookie": "thor=SYNTHETIC_PRIVATE", "query_mode": "pc"}, "account_identity": self.identity}

    def confirm_browser(self, _, destination):
        self.commits += 1
        return {"status": "confirmed", "account_id": destination,
            "credentials": {"account_id": destination, "generation": 1}, "account_identity": self.identity}

    def finish_browser(self, _):
        self.finishes += 1

    def start_sms(self, *args, **kwargs):
        return {"challenge_id": CID, "status": "sent"}

    def complete_sms_with_identity(self, *_):
        self.polls += 1
        return {"credentials": {"phone": A, "authorization": "SYNTHETIC_PRIVATE"}, "account_identity": self.identity}

    def sync(self, _):
        return SyncResult([])


@pytest.fixture
def setup(tmp_path):
    resources = []
    def make(provider="cainiao", identity=None, old=False):
        p = SyntheticProvider(provider, identity or {"provider_account_id": "SYNTHETIC_PRINCIPAL", "evidence": "account_cookie"})
        app = create_app(tmp_path / str(len(resources)), providers={provider: p}, scheduler=False)
        s = app.state.store
        s.import_phones([{"phone": A, "owner": "合成甲"}, {"phone": B, "owner": "合成乙"}])
        phones = {row["phone"]: row["id"] for row in s.query("SELECT * FROM phones")}
        c = TestClient(app)
        c.__enter__()
        c.post("/api/session", json={"code": s.access_code})
        aid = c.post("/api/accounts", json={"provider": provider, "label": "合成原卡", "phone_id": phones[A]}).json()["id"]
        if old:
            s.save_credentials(aid, {"old": "SYNTHETIC_OLD_SESSION"}, confirmed=True)
        resources.append((c, s))
        return c, s, p, aid, phones
    yield make
    for c, s in resources:
        c.__exit__(None, None, None)
        s.db.close()


def begin(c, aid, provider):
    suffix = "qr" if provider == "cainiao" else "sms" if provider == "fengchao" else "browser"
    r = c.post(f"/api/accounts/{aid}/{suffix}", json={"phone": A} if suffix == "sms" else None)
    assert r.status_code == 200
    return (f"/api/auth/{CID}/poll" if suffix == "qr" else f"/api/auth/{CID}/sms" if suffix == "sms" else f"/api/browser-auth/{CID}/poll")


def confirm(c, phones, number, ack=False):
    return c.post(f"/api/auth/{CID}/confirm-identity", json={"phone_id": phones[number], "acknowledge_unverified": ack})


@pytest.mark.parametrize("provider", ["cainiao", "jd", "pdd"])
def test_unknown_actual_phone_requires_confirmation_and_never_saves_on_poll(setup, provider):
    c, s, p, aid, phones = setup(provider, old=True)
    before = s.account(aid, secret=True)
    poll = begin(c, aid, provider)
    response = c.post(poll).json()
    assert response["status"] == "identity_required" and response["account_id"] == aid
    assert response["login_identity"]["reported_phone"] == ""
    assert response["login_identity"]["can_move"] is False
    assert s.account(aid, secret=True)["credentials"] == before["credentials"]
    assert c.post(poll).json() == response and p.polls == 1
    assert confirm(c, phones, A).status_code == 409
    done = confirm(c, phones, A, True)
    assert done.status_code == 200 and done.json()["status"] == "confirmed"
    assert done.json()["login_identity"]["status"] == "confirmed"
    assert c.post(poll).json() == done.json()
    assert confirm(c, phones, A, True).json() == done.json()
    assert confirm(c, phones, B, True).status_code == 409
    assert p.commits == (1 if provider == "pdd" else 0)
    text = json.dumps(response) + json.dumps(done.json()) + c.get("/api/dashboard").text
    assert "SYNTHETIC_PRIVATE" not in text and "SYNTHETIC_PRINCIPAL" not in text


@pytest.mark.parametrize("old", [False, True])
def test_verified_wrong_phone_suggests_exact_card_and_preserves_original_session(setup, old):
    identity = {"phone_verified_full": B, "provider_account_id": "SYNTHETIC_OTHER", "evidence": "platform_profile"}
    c, s, p, aid, phones = setup(identity=identity, old=old)
    before = copy.deepcopy(s.account(aid, secret=True))
    poll = begin(c, aid, "cainiao")
    pending = c.post(poll).json()
    view = pending["login_identity"]
    assert view["status"] == "mismatch" and view["can_move"]
    assert view["suggested_phone_id"] == phones[B] and view["reported_phone"] == B
    assert confirm(c, phones, A, True).status_code == 409
    done = confirm(c, phones, B)
    assert done.status_code == 200
    dest = done.json()["account_id"]
    assert (dest != aid) == old
    assert s.account(dest, secret=True)["phone"] == B
    assert s.account(dest)["login_identity"]["status"] == "matched"
    if old:
        original = s.account(aid, secret=True)
        assert original["credentials"] == before["credentials"] and original["phone"] == A


def test_pdd_move_uses_separate_worker_destination_without_overwriting_existing_accounts(setup):
    c, s, p, aid, phones = setup("pdd", old=True)
    another = c.post("/api/accounts", json={"provider": "pdd", "label": "合成乙已有", "phone_id": phones[B]}).json()["id"]
    s.save_credentials(another, {"old": "SYNTHETIC_EXISTING_B"}, confirmed=True)
    before = {a: s.account(a, secret=True)["credentials"] for a in (aid, another)}
    poll = begin(c, aid, "pdd")
    assert c.post(poll).json()["status"] == "identity_required" and p.commits == 0
    r = confirm(c, phones, B, True)
    assert r.status_code == 200
    dest = r.json()["account_id"]
    assert dest not in (aid, another) and p.commits == 1 and p.finishes == 1
    assert s.account(dest, secret=True)["credentials"]["account_id"] == dest
    assert before == {a: s.account(a, secret=True)["credentials"] for a in before}


def test_pdd_move_retry_after_storage_failure_reuses_same_reserved_destination(setup, monkeypatch):
    c, s, p, aid, phones = setup("pdd", old=True)
    poll = begin(c, aid, "pdd")
    assert c.post(poll).json()["status"] == "identity_required"
    save = s.save_credentials
    destinations = []
    commit = p.confirm_browser
    def recorded_commit(cid, destination):
        destinations.append(destination)
        return commit(cid, destination)
    p.confirm_browser = recorded_commit
    monkeypatch.setattr(s, "save_credentials", lambda *a, **kw: False)
    assert confirm(c, phones, B, True).status_code == 410
    assert len(s.accounts()) == 2 and s.account(aid, secret=True)["credentials"] == {"old": "SYNTHETIC_OLD_SESSION"}
    monkeypatch.setattr(s, "save_credentials", save)
    done = confirm(c, phones, B, True)
    assert done.status_code == 200 and len(s.accounts()) == 2
    assert destinations == [done.json()["account_id"]] * 2
    assert p.finishes == 1


@pytest.mark.parametrize("change", ["credentials", "card"])
def test_late_identity_confirmation_rejects_changed_authorization_or_card(setup, change):
    c, s, p, aid, phones = setup("pdd", old=True)
    poll = begin(c, aid, "pdd")
    assert c.post(poll).json()["status"] == "identity_required"
    if change == "credentials":
        s.save_credentials(aid, {"new": "SYNTHETIC_NEW_SESSION"}, confirmed=True)
    else:
        assert c.patch(f"/api/accounts/{aid}/identity", json={"phone_id": phones[B]}).status_code == 200
    before = s.account(aid, secret=True)
    assert confirm(c, phones, A, True).status_code == 410
    assert p.commits == 0 and s.account(aid, secret=True) == before


def test_sms_verified_matching_phone_saves_directly_and_reports_evidence(setup):
    c, s, p, aid, phones = setup("fengchao", {"phone_verified_full": A, "evidence": "sms_verified"})
    route = begin(c, aid, "fengchao")
    r = c.post(route, json={"code": "123456"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed"
    assert r.json()["login_identity"]["status"] == "matched"
    assert r.json()["login_identity"]["reported_phone"] == A
    assert s.account(aid, secret=True)["account_identity"]["evidence"] == "sms_verified"
    assert c.post(route, json={"code": "123456"}).json() == r.json() and p.polls == 1
