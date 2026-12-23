"""Synthetic login-principal evidence and transactional storage boundaries.

These tests do not use a browser, a real account, or an upstream request.
"""
from copy import deepcopy
import json
import sqlite3
import threading

import pytest

from app.login_identity import normalize_identity, present_login_identity
from app.providers.base import Parcel, SyncResult
from app.storage import Store


PHONE_A = "19900000000"
PHONE_B = "19900000001"
SUBJECT = "SYNTHETIC_ACCOUNT_SUBJECT_0123456789"
SECRET = "SYNTHETIC_COOKIE_NOT_PUBLIC"
STAMP = "2026-10-24T08:00:00+00:00"


def identity(**changes):
    return {"provider_account_id": SUBJECT, "alias": "合成平台昵称",
        "phone_verified_full": PHONE_A, "phone_masked": "199****0000",
        "evidence": "sms_verified", **changes}


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path)
    result.write("INSERT INTO phones(id,owner,phone) VALUES(?,?,?)", ("PHONE_A", "合成甲", PHONE_A))
    result.write("INSERT INTO phones(id,owner,phone) VALUES(?,?,?)", ("PHONE_B", "合成乙", PHONE_B))
    yield result
    result.db.close()


def account(store, provider="fengchao"):
    return store.add_account(provider, "原合成名称", "合成甲", PHONE_A)["id"]


def saved_identity(store, account_id):
    return store.account(account_id, secret=True)["account_identity"]


def persisted(store, account_id):
    return {"account": store.query("SELECT * FROM accounts WHERE id=?", (account_id,)),
        "links": store.query("SELECT * FROM account_phone_links WHERE account_id=?", (account_id,))}


@pytest.mark.parametrize("evidence,phone", [
    ("sms_verified", PHONE_A), ("platform_profile", PHONE_A),
    ("authenticated_session", ""), ("account_cookie", ""), ("unknown", ""),
    (None, ""), ({"raw": SECRET}, ""),
])
def test_phone_proof_requires_an_explicit_phone_verification_evidence(evidence, phone):
    supplied = identity(evidence=evidence, credentials={"cookie": SECRET}, recipient_phone=PHONE_B,
        raw_payload={"unb": SUBJECT}, confirmed_by_user=True)
    before = deepcopy(supplied)
    result = normalize_identity(supplied)
    assert set(result) == {"provider_account_id", "alias", "phone_verified_full", "phone_masked", "evidence"}
    assert result["phone_verified_full"] == phone
    assert supplied == before and SECRET not in json.dumps(result)


@pytest.mark.parametrize("changes,field", [
    ({"provider_account_id": "a" * 161}, "provider_account_id"),
    ({"provider_account_id": 123}, "provider_account_id"),
    ({"provider_account_id": "id\r\nraw"}, "provider_account_id"),
    ({"alias": "a" * 101}, "alias"), ({"alias": "bad\x00nick"}, "alias"),
    ({"phone_verified_full": True}, "phone_verified_full"),
    ({"phone_verified_full": "1990000000"}, "phone_verified_full"),
    ({"phone_verified_full": "+8619900000000"}, "phone_verified_full"),
    ({"phone_masked": PHONE_A}, "phone_masked"),
    ({"phone_masked": "199***0000"}, "phone_masked"),
    ({"phone_masked": "199****0000\n"}, "phone_masked"),
])
def test_malformed_identity_fields_are_discarded_without_other_field_inference(changes, field):
    assert normalize_identity(identity(**changes))[field] == ""


@pytest.mark.parametrize("value", [None, [], "raw", 123, True])
def test_nonobject_identity_has_no_subject_or_phone_proof(value):
    result = normalize_identity(value)
    assert all(not result[key] for key in ("provider_account_id", "alias", "phone_verified_full", "phone_masked"))


def test_public_summary_does_not_expose_subject_unknown_payload_or_credentials():
    supplied = identity(alias="", cookie=SECRET, raw_payload={"sensitive": SECRET})
    public = present_login_identity(supplied, PHONE_A,
        [{"id": "PHONE_B", "phone": PHONE_B, "owner": "合成乙"}])
    encoded = json.dumps(public, ensure_ascii=False)
    assert public["status"] == "matched" and public["account_name"] == "平台账号尾号 6789"
    assert SUBJECT not in encoded and SECRET not in encoded
    assert "provider_account_id" not in public and "raw_payload" not in public


def test_numeric_platform_subject_and_numeric_alias_do_not_become_a_verified_phone():
    raw = identity(provider_account_id=PHONE_A, alias=PHONE_B, phone_verified_full="", phone_masked="",
        evidence="authenticated_session")
    public = present_login_identity(raw, PHONE_A, confirmed=True)
    assert public["status"] == "confirmed" and public["reported_phone"] == ""
    assert public["account_name"] == "199****0001" and not public["can_move"]


def test_masked_consistency_is_not_a_match_or_a_destination_suggestion():
    raw = identity(phone_verified_full="", evidence="authenticated_session")
    public = present_login_identity(raw, PHONE_A,
        [{"id": "PHONE_A", "phone": PHONE_A, "owner": "合成甲"}], confirmed=True)
    assert public["status"] == "masked_consistent" and not public["can_move"]
    assert public["suggested_phone_id"] == public["suggested_phone"] == ""


def test_explicit_mismatch_still_wins_after_user_confirmation_and_same_subject():
    raw = identity(phone_verified_full=PHONE_B, phone_masked="199****0001")
    public = present_login_identity(raw, PHONE_A,
        [{"id": "PHONE_B", "phone": PHONE_B, "owner": "合成乙"}], confirmed=True, previous=identity())
    assert public["status"] == "mismatch" and public["same_account"] is True
    assert public["can_move"] and public["suggested_phone_id"] == "PHONE_B"


def test_verified_identity_is_encrypted_scoped_and_public_projection_is_limited(store):
    account_id = account(store)
    assert store.save_credentials(account_id, {"authorization": SECRET}, expected_version=0,
        confirmed=True, account_identity=identity(raw_payload={"cookie": SECRET}),
        bind_phone_id="PHONE_A", identity_confirmed=True)
    raw = store.query("SELECT * FROM accounts WHERE id=?", (account_id,))[0]
    assert raw["credentials_version"] == raw["identity_version"] == 1
    assert SUBJECT not in raw["identity_payload"] and PHONE_A not in raw["identity_payload"]
    assert SECRET not in raw["credentials"]
    assert set(saved_identity(store, account_id)) == {
        "provider_account_id", "alias", "phone_verified_full", "phone_masked", "evidence", "confirmed_by_user"}
    public = store.account(account_id)
    assert public["login_identity"]["status"] == "matched" and public["has_credentials"] is True
    for forbidden in ("credentials", "account_identity", "identity_payload", "identity_version"):
        assert forbidden not in public
    assert SUBJECT not in json.dumps(public) and SECRET not in json.dumps(public)


def test_old_generation_identity_is_not_projected_or_carried_into_new_import(store):
    account_id = account(store)
    store.save_credentials(account_id, {"cookie": SECRET}, confirmed=True, account_identity=identity(), identity_confirmed=True)
    store.write("UPDATE accounts SET identity_version=0 WHERE id=?", (account_id,))
    assert saved_identity(store, account_id) == {}
    assert store.account(account_id)["login_identity"]["status"] == "unverified"
    assert store.save_credentials(account_id, {"cookie": "SYNTHETIC_REPLACEMENT"}, expected_version=1)
    new = saved_identity(store, account_id)
    assert not new["provider_account_id"] and not new["phone_verified_full"] and not new["confirmed_by_user"]


def test_stale_save_cannot_change_session_identity_or_phone_binding(store):
    account_id = account(store)
    store.save_credentials(account_id, {"cookie": SECRET}, expected_version=0, confirmed=True,
        account_identity=identity(), bind_phone_id="PHONE_A", identity_confirmed=True)
    before = persisted(store, account_id)
    assert not store.save_credentials(account_id, {"cookie": "SYNTHETIC_STALE"}, expected_version=0,
        confirmed=True, account_identity=identity(phone_verified_full=PHONE_B), bind_phone_id="PHONE_B")
    assert persisted(store, account_id) == before


def test_binding_and_identity_rollback_if_binding_transaction_fails(store):
    account_id = account(store)
    store.save_credentials(account_id, {"cookie": SECRET}, confirmed=True,
        account_identity=identity(), bind_phone_id="PHONE_A")
    before = persisted(store, account_id)
    store.write("""CREATE TRIGGER synthetic_binding_failure BEFORE INSERT ON account_phone_links
      WHEN NEW.phone_id='PHONE_B' BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        store.save_credentials(account_id, {"cookie": "SYNTHETIC_NEW"}, expected_version=1,
            confirmed=True, account_identity=identity(phone_verified_full=PHONE_B), bind_phone_id="PHONE_B")
    assert persisted(store, account_id) == before


def test_unknown_destination_does_not_partially_save_credentials(store):
    account_id = account(store)
    before = persisted(store, account_id)
    with pytest.raises(ValueError):
        store.save_credentials(account_id, {"cookie": SECRET}, expected_version=0, confirmed=True,
            account_identity=identity(), bind_phone_id="UNKNOWN")
    assert persisted(store, account_id) == before


def test_two_same_generation_login_commits_have_only_one_atomic_winner(store):
    account_id = account(store)
    barrier = threading.Barrier(3)
    results = []

    def commit(phone_id, phone, subject):
        barrier.wait()
        ok = store.save_credentials(account_id, {"cookie": subject}, expected_version=0,
            confirmed=True, account_identity=identity(provider_account_id=subject, phone_verified_full=phone),
            bind_phone_id=phone_id, identity_confirmed=True)
        results.append((ok, phone_id, phone, subject))

    threads = [threading.Thread(target=commit, args=("PHONE_A", PHONE_A, "SYNTHETIC_A")),
        threading.Thread(target=commit, args=("PHONE_B", PHONE_B, "SYNTHETIC_B"))]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert len(results) == 2 and sum(entry[0] for entry in results) == 1
    _, phone_id, phone, subject = next(entry for entry in results if entry[0])
    current = store.account(account_id, secret=True)
    assert current["credentials_version"] == 1 and current["phone"] == phone
    assert current["credentials"] == {"cookie": subject}
    assert current["account_identity"]["provider_account_id"] == subject
    assert store.query("SELECT phone_id FROM account_phone_links WHERE account_id=?", (account_id,)) == [{"phone_id": phone_id}]


@pytest.mark.parametrize("complete", [True, False])
def test_same_principal_weaker_query_preserves_sms_proof_and_confirmation(store, complete):
    account_id = account(store)
    store.save_credentials(account_id, {"authorization": SECRET}, confirmed=True,
        account_identity=identity(), bind_phone_id="PHONE_A", identity_confirmed=True)
    weak = identity(alias="本轮新昵称", phone_verified_full="", phone_masked="", evidence="authenticated_session")
    assert store.success(account_id, SyncResult([], complete=complete, account_identity=weak), expected_version=1)
    current = saved_identity(store, account_id)
    assert current["alias"] == "本轮新昵称"
    assert current["phone_verified_full"] == PHONE_A and current["evidence"] == "sms_verified"
    assert current["confirmed_by_user"] is True
    assert store.account(account_id)["login_identity"]["status"] == "matched"


@pytest.mark.parametrize("observation", [None, {}, {"raw": SECRET}, {"evidence": "authenticated_session"}])
def test_queries_without_actual_identity_do_not_erase_verified_identity(store, observation):
    account_id = account(store)
    store.save_credentials(account_id, {"authorization": SECRET}, confirmed=True, account_identity=identity())
    before = store.query("SELECT identity_payload,identity_version FROM accounts WHERE id=?", (account_id,))
    assert store.success(account_id, SyncResult([], account_identity=observation), expected_version=1)
    assert store.query("SELECT identity_payload,identity_version FROM accounts WHERE id=?", (account_id,)) == before


def test_different_actual_principal_does_not_inherit_previous_phone_proof(store):
    account_id = account(store)
    store.save_credentials(account_id, {"authorization": SECRET}, confirmed=True,
        account_identity=identity(), identity_confirmed=True)
    changed = identity(provider_account_id="SYNTHETIC_DIFFERENT", alias="另一个实际账号",
        phone_verified_full="", phone_masked="", evidence="authenticated_session")
    store.success(account_id, SyncResult([], account_identity=changed), expected_version=1)
    current = saved_identity(store, account_id)
    assert current["provider_account_id"] == "SYNTHETIC_DIFFERENT"
    assert current["phone_verified_full"] == "" and not current.get("confirmed_by_user")
    assert store.account(account_id)["login_identity"]["status"] == "unverified"


def test_stale_sync_and_later_query_failure_cannot_change_identity(store):
    account_id = account(store)
    store.save_credentials(account_id, {"authorization": SECRET}, confirmed=True, account_identity=identity())
    before = persisted(store, account_id)
    assert not store.success(account_id, SyncResult([], account_identity=identity(provider_account_id="SYNTHETIC_STALE")), expected_version=0)
    assert persisted(store, account_id) == before
    assert store.failure(account_id, "network_error", "合成网络失败", expected_version=1,
        credentials_update={"authorization": "SYNTHETIC_ROTATED"})
    assert saved_identity(store, account_id)["phone_verified_full"] == PHONE_A


def test_old_schema_upgrade_does_not_infer_identity_or_reencrypt_existing_data(tmp_path):
    store = Store(tmp_path)
    account_id = account(store)
    store.save_credentials(account_id, {"cookie": SECRET}, confirmed=True)
    store.success(account_id, SyncResult([Parcel("SYNTHETIC_SOURCE", tracking_number="SYNTHETIC_WAYBILL",
        status="pending", phone=PHONE_B, pickup_code="SYNTHETIC_CODE", events=[{"time": STAMP, "text": "合成节点"}])]), expected_version=1)
    parcel_id = store.parcels()[0]["id"]
    assert store.set_collected(parcel_id, True)
    store.db.execute("ALTER TABLE accounts DROP COLUMN identity_payload")
    store.db.execute("ALTER TABLE accounts DROP COLUMN identity_version")
    store.db.commit()
    credentials = store.query("SELECT credentials,credentials_version,auth_state,auth_version FROM accounts")
    parcels = store.query("SELECT * FROM source_parcels")
    overrides = store.query("SELECT * FROM overrides")
    ledger = store.query("SELECT * FROM override_events")
    key = (tmp_path / "encryption.key").read_bytes()
    store.db.close()
    migrated = Store(tmp_path)
    try:
        assert migrated.query("SELECT credentials,credentials_version,auth_state,auth_version FROM accounts") == credentials
        assert migrated.query("SELECT * FROM source_parcels") == parcels
        assert migrated.query("SELECT * FROM overrides") == overrides
        assert migrated.query("SELECT * FROM override_events") == ledger
        assert (tmp_path / "encryption.key").read_bytes() == key
        assert saved_identity(migrated, account_id) == {}
        assert migrated.account(account_id)["login_identity"]["status"] == "unverified"
        assert migrated.parcels()[0]["manual_collected"] is True
    finally:
        migrated.db.close()
