"""Synthetic database fixtures; no real account, phone or parcel data."""

import tempfile
import unittest
from pathlib import Path

from app.providers.base import Parcel, SyncResult
from app.storage import Store


class StorageFixtures(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".storage-fixture-", dir=Path(__file__).resolve().parent)
        self.store = Store(self.temp.name)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def account(self, provider, label="合成账号"):
        return self.store.add_account(provider, label, "合成家庭成员")["id"]

    def save(self, account, source, status, *, tracking="SYNTHETIC-001", carrier="中通", seen="2026-10-21T08:00:00+00:00", **kwargs):
        self.store.success(account, SyncResult([Parcel(source_id=source, tracking_number=tracking,
                                                      carrier=carrier, status=status, **kwargs)]))
        self.store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=?", (seen, account))

    def test_old_absent_collected_never_hides_fresh_pending(self):
        old, fresh = self.account("cainiao"), self.account("fengchao")
        self.save(old, "OLD", "collected", collected_at="2026-10-20T09:00:00+00:00")
        self.store.success(old, SyncResult([]))
        self.save(fresh, "NEW", "pending", seen="2026-10-21T09:00:00+00:00", pickup_code="SYNTHETIC-CODE")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["status"], "pending")
        self.assertEqual(merged["pickup_code"], "SYNTHETIC-CODE")
        self.assertEqual(merged["collected_at"], "")
        self.assertTrue(merged["status_conflict"])
        self.assertTrue(merged["needs_review"])
        self.assertTrue(merged["status_conflict_message"])

    def test_older_present_collected_does_not_override_newer_pending(self):
        old, fresh = self.account("cainiao"), self.account("fengchao")
        self.save(old, "OLD", "collected")
        self.save(fresh, "NEW", "pending", seen="2026-10-21T09:00:00+00:00")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["account_id"], fresh)
        self.assertEqual(merged["status"], "pending")
        self.assertTrue(merged["status_conflict"])

    def test_unknown_latest_evidence_is_not_hidden_by_old_collected(self):
        old, fresh = self.account("cainiao"), self.account("jd")
        self.save(old, "OLD", "collected")
        self.save(fresh, "NEW", "unknown", seen="2026-10-21T09:00:00+00:00", status_raw="合成运输签收，取走状态未知")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["status"], "unknown")
        self.assertTrue(merged["needs_review"])
        self.assertTrue(merged["status_conflict"])

    def test_explicit_pickup_time_wins_over_unknown_regardless_of_poll_order(self):
        collected, unknown = self.account("fengchao"), self.account("cainiao")
        self.save(collected, "COLLECTED", "collected", collected_at="2026-10-20T09:00:00+00:00")
        self.save(unknown, "UNKNOWN", "unknown", seen="2026-10-21T09:00:00+00:00")
        first = self.store.parcels()[0]
        self.assertEqual(first["status"], "collected")
        self.assertEqual(first["account_id"], collected)
        self.assertTrue(first["status_conflict"] and first["needs_review"])
        self.assertIn("取件时间", first["status_conflict_message"])
        self.assertIn("其他来源状态不明", first["status_conflict_message"])
        # Merely polling the weak source again must never undo actual pickup.
        self.save(unknown, "UNKNOWN", "unknown", seen="2026-10-21T10:00:00+00:00")
        self.assertEqual(self.store.parcels()[0]["status"], "collected")
        self.save(collected, "COLLECTED", "collected", seen="2026-10-21T11:00:00+00:00",
                  collected_at="2026-10-20T09:00:00+00:00")
        self.assertEqual(self.store.parcels()[0]["status"], "collected")

    def test_missing_or_invalid_pickup_time_does_not_override_new_unknown(self):
        collected, unknown = self.account("fengchao"), self.account("cainiao")
        for timestamp in ("", "false", "0", "not-a-date"):
            with self.subTest(timestamp=timestamp):
                self.save(collected, "COLLECTED", "collected", collected_at=timestamp)
                self.save(unknown, "UNKNOWN", "unknown", seen="2026-10-21T09:00:00+00:00")
                merged = self.store.parcels()[0]
                self.assertEqual(merged["status"], "unknown")
                self.assertTrue(merged["status_conflict"])

    def test_absent_pickup_record_cannot_override_current_unknown(self):
        collected, unknown = self.account("fengchao"), self.account("cainiao")
        self.save(collected, "COLLECTED", "collected", collected_at="2026-10-20T09:00:00+00:00")
        self.store.success(collected, SyncResult([]))
        self.save(unknown, "UNKNOWN", "unknown", seen="2026-10-21T09:00:00+00:00")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["status"], "unknown")
        self.assertTrue(merged["status_conflict"] and merged["needs_review"])

    def test_explicit_pickup_time_does_not_override_new_active_evidence(self):
        collected, active = self.account("fengchao"), self.account("cainiao")
        self.save(collected, "COLLECTED", "collected", collected_at="2026-10-20T09:00:00+00:00")
        for state in ("pending", "in_transit", "exception"):
            with self.subTest(state=state):
                self.save(active, "ACTIVE", state, seen="2026-10-21T09:00:00+00:00")
                merged = self.store.parcels()[0]
                self.assertEqual(merged["status"], state)
                self.assertTrue(merged["status_conflict"] and merged["needs_review"])

    def test_collection_source_selection_uses_actual_event_times_not_poll_times(self):
        older, newer, unknown = self.account("cainiao"), self.account("fengchao"), self.account("jd")
        self.save(older, "OLDER", "collected", seen="2026-10-21T11:00:00+00:00",
                  collected_at="2026-10-20 15:00:00", updated_at="2026-10-20 16:00:00")
        # 16:00 China time is 08:00 UTC, later than the first source's 07:00 UTC.
        self.save(newer, "NEWER", "collected", seen="2026-10-21T08:00:00+00:00",
                  collected_at="2026-10-20T08:00:00+00:00", updated_at="2026-10-20T09:00:00+00:00")
        self.save(unknown, "UNKNOWN", "unknown", seen="2026-10-21T12:00:00+00:00")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["account_id"], newer)
        self.assertEqual(merged["status"], "collected")
        # With equal pickup times, compare source update times next.
        self.save(older, "OLDER", "collected", seen="2026-10-21T13:00:00+00:00",
                  collected_at="2026-10-20 16:00:00", updated_at="2026-10-20 16:30:00")
        self.assertEqual(self.store.parcels()[0]["account_id"], newer)

    def test_collected_card_never_resurrects_absent_old_pickup_code(self):
        old, fresh = self.account("cainiao"), self.account("fengchao")
        self.save(old, "OLD", "pending", pickup_code="SYNTHETIC-OLD-CODE")
        self.store.success(old, SyncResult([]))
        self.save(fresh, "NEW", "collected", seen="2026-10-21T09:00:00+00:00",
                  collected_at="2026-10-21T09:00:00+00:00")
        self.assertEqual(self.store.parcels()[0]["pickup_code"], "")

    def test_present_collected_supersedes_absent_old_pending(self):
        old, fresh = self.account("cainiao"), self.account("fengchao")
        self.save(old, "OLD", "pending")
        self.store.success(old, SyncResult([]))
        self.save(fresh, "NEW", "collected", seen="2026-10-21T09:00:00+00:00", collected_at="2026-10-21T09:00:00+00:00")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["status"], "collected")
        self.assertFalse(merged["status_conflict"])
        self.assertFalse(merged["needs_review"])

    def test_source_absence_is_never_inferred_as_collection(self):
        account = self.account("fengchao")
        self.save(account, "ONLY", "pending")
        self.store.success(account, SyncResult([]))
        merged = self.store.parcels()[0]
        self.assertEqual(merged["status"], "pending")
        self.assertTrue(merged["absent"])
        self.assertTrue(merged["needs_review"])

    def test_sync_failure_keeps_parcels_and_last_success(self):
        account = self.account("fengchao")
        self.save(account, "ONLY", "pending")
        success = self.store.account(account)["last_success"]
        self.store.failure(account, "auth_expired", "合成授权失效")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["source_id"], "ONLY")
        self.assertEqual(merged["status"], "pending")
        self.assertFalse(merged["absent"])
        self.assertTrue(merged["needs_review"])
        self.assertEqual(self.store.account(account)["last_success"], success)

    def test_incomplete_snapshot_does_not_mark_missing_old_record_absent(self):
        account = self.account("fengchao")
        self.save(account, "OLD", "pending")
        self.store.success(account, SyncResult([Parcel(source_id="NEW", status="pending")], complete=False,
                                               warnings=["合成分页不完整"]))
        parcels = self.store.parcels()
        self.assertEqual(len(parcels), 2)
        self.assertFalse(any(p["absent"] for p in parcels))
        self.assertTrue(all(p["needs_review"] for p in parcels))

    def test_carrier_alias_and_tracking_whitespace_are_canonicalized(self):
        first, second = self.account("cainiao"), self.account("fengchao")
        self.save(first, "FIRST", "pending", carrier="ZTO", tracking="synthetic- 001\t")
        self.save(second, "SECOND", "pending", carrier="中通快递", seen="2026-10-21T09:00:00+00:00")
        parcels = self.store.parcels()
        self.assertEqual(len(parcels), 1)
        self.assertEqual(parcels[0]["carrier"], "中通")
        self.assertEqual(parcels[0]["tracking_number"], "SYNTHETIC-001")
        self.assertEqual(len(parcels[0]["sources"]), 2)
        self.assertFalse(parcels[0]["status_conflict"])

    def test_missing_carrier_can_join_only_unambiguous_known_carrier(self):
        first, second = self.account("jd"), self.account("cainiao")
        self.save(first, "FIRST", "pending", carrier="")
        self.save(second, "SECOND", "pending", carrier="中通快递")
        self.assertEqual(len(self.store.parcels()), 1)

    def test_same_number_different_carriers_and_missing_numbers_stay_distinct(self):
        first, second = self.account("jd"), self.account("cainiao")
        self.save(first, "SAME-SOURCE-ID", "pending", carrier="中通")
        self.save(second, "SAME-SOURCE-ID", "pending", carrier="顺丰")
        self.assertEqual(len(self.store.parcels()), 2)
        self.save(first, "NO-TRACK", "unknown", tracking="")
        self.save(second, "NO-TRACK", "unknown", tracking="")
        self.assertEqual(len(self.store.parcels()), 3)
        self.assertEqual(len(self.store.orders()), 1)  # JD without a waybill is order information.

    def test_explicit_manual_collection_override_is_respected(self):
        old, fresh = self.account("cainiao"), self.account("fengchao")
        self.save(old, "OLD", "collected")
        self.save(fresh, "NEW", "pending", seen="2026-10-21T09:00:00+00:00")
        merged = self.store.parcels()[0]
        self.store.write("INSERT INTO overrides(parcel_id,collected,changed_at) VALUES(?,?,?)",
                         (merged["id"], 1, "2026-10-21T10:00:00+00:00"))
        merged = self.store.parcels()[0]
        self.assertEqual(merged["status"], "collected")
        self.assertTrue(merged["manual_collected"])
        self.assertEqual(merged["collected_at"], "2026-10-21T10:00:00+00:00")

    def test_account_list_never_returns_credentials(self):
        account = self.account("fengchao")
        token = "SYNTHETIC-SESSION-NOT-REAL"
        self.store.save_credentials(account, {"authorization": token})
        listed = self.store.accounts()[0]
        self.assertNotIn("credentials", listed)
        self.assertTrue(listed["has_credentials"])
        encrypted = self.store.query("SELECT credentials FROM accounts WHERE id=?", (account,))[0]["credentials"]
        self.assertNotIn(token, encrypted)
        self.assertEqual(self.store.account(account, secret=True)["credentials"]["authorization"], token)

    def phone(self, owner="合成本地家人", number="19900000000"):
        self.store.write("INSERT INTO phones(id,owner,phone,note) VALUES(?,?,?,?)",
                         (number, owner, number, "synthetic"))

    def test_phonebook_exact_number_overrides_platform_nickname(self):
        self.phone()
        account = self.account("cainiao")
        self.save(account, "OWNER", "pending", phone="19900000000", owner="合成平台昵称")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["owner"], "合成本地家人")
        self.assertEqual(merged["owner_origin"], "phonebook")

    def test_masked_or_short_phone_does_not_guess_owner(self):
        self.phone()
        account = self.account("cainiao")
        for number in ("199****0000", "0000", "199••••0000", ""):
            with self.subTest(phone_format=number):
                self.save(account, "OWNER", "pending", phone=number, owner="合成真实平台备注")
                merged = self.store.parcels()[0]
                self.assertEqual(merged["owner"], "合成真实平台备注")
                self.assertEqual(merged["owner_origin"], "platform")

    def test_country_code_still_requires_complete_number(self):
        self.phone()
        account = self.account("cainiao")
        self.save(account, "OWNER", "pending", phone="+8619900000000")
        self.assertEqual(self.store.parcels()[0]["owner"], "合成本地家人")

    def test_exact_phonebook_owner_survives_newer_masked_source(self):
        self.phone()
        first, second = self.account("fengchao"), self.account("cainiao")
        self.save(first, "FULL", "pending", phone="19900000000", phone_origin="recipient")
        self.save(second, "MASKED", "pending", phone="199****0000", owner="合成平台昵称",
                  seen="2026-10-21T09:00:00+00:00")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["owner"], "合成本地家人")
        self.assertEqual(merged["owner_origin"], "phonebook")
        self.assertFalse(merged["owner_conflict"])

    def test_conflicting_full_phonebook_owners_are_not_arbitrarily_assigned(self):
        self.phone("合成家人甲", "19900000000")
        self.phone("合成家人乙", "19911111111")
        first, second = self.account("fengchao"), self.account("cainiao")
        self.save(first, "FIRST", "pending", phone="19900000000", phone_origin="recipient")
        self.save(second, "SECOND", "pending", phone="19911111111")
        merged = self.store.parcels()[0]
        self.assertEqual(merged["owner"], "归属待核对")
        self.assertTrue(merged["owner_conflict"] and merged["needs_review"])

    def test_jdl_and_chinese_jd_carrier_aliases_deduplicate(self):
        first, second = self.account("jd"), self.account("cainiao")
        self.save(first, "FIRST", "pending", carrier="jdl")
        self.save(second, "SECOND", "pending", carrier="京东快递")
        merged = self.store.parcels()
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["carrier"], "京东")

    def test_old_generation_success_and_failure_cannot_overwrite_new_login(self):
        account = self.account("fengchao")
        self.store.save_credentials(account, {"authorization": "SYNTHETIC-OLD"})
        old_version = self.store.account(account)["credentials_version"]
        self.save(account, "PRESERVED", "pending")
        self.store.save_credentials(account, {"authorization": "SYNTHETIC-NEW"})
        applied = self.store.success(account, SyncResult([Parcel(source_id="STALE-RESULT", status="collected")],
                                                        credentials={"authorization": "SYNTHETIC-OLD"}),
                                     expected_version=old_version)
        self.assertFalse(applied)
        self.assertFalse(self.store.failure(account, "auth_expired", "合成旧会话错误", expected_version=old_version))
        current = self.store.account(account, secret=True)
        self.assertEqual(current["status"], "connected")
        self.assertEqual(current["credentials"]["authorization"], "SYNTHETIC-NEW")
        self.assertEqual([p["source_id"] for p in self.store.parcels()], ["PRESERVED"])
        self.assertFalse(self.store.parcels()[0]["absent"])

    def test_schema_migration_preserves_existing_encrypted_sessions(self):
        account = self.account("fengchao")
        self.store.save_credentials(account, {"authorization": "SYNTHETIC-EXISTING"})
        self.save(account, "EXISTING", "pending")
        # Reproduce the existing NAS schema before session generations existed.
        self.store.write("ALTER TABLE accounts DROP COLUMN credentials_version")
        self.store.db.close()
        self.store = Store(self.temp.name)
        migrated = self.store.account(account, secret=True)
        self.assertEqual(migrated["credentials_version"], 0)
        self.assertEqual(migrated["credentials"]["authorization"], "SYNTHETIC-EXISTING")
        self.assertEqual(self.store.parcels()[0]["source_id"], "EXISTING")


if __name__ == "__main__":
    unittest.main()
