"""Synthetic orchestration: verified empty scope must not clear prior data."""
import pytest

from app.main import create_app
from app.providers.base import Parcel, SyncResult


@pytest.mark.parametrize("had_prior", [False, True])
def test_jd_context_is_read_from_actual_sources_before_accepting_verified_empty(tmp_path, had_prior):
    class ContextProvider:
        def __init__(self):
            self.contexts = []

        def sync(self, credentials):
            raise AssertionError("Context-aware JD query required")

        def sync_with_context(self, credentials, *, has_existing_records):
            assert type(has_existing_records) is bool
            self.contexts.append(has_existing_records)
            # Simulate a positively verified official recent-scope empty UI.
            return SyncResult([], complete=not has_existing_records,
                              warnings=["合成：官网当前范围无订单，既有记录保留。"])

    provider = ContextProvider()
    app = create_app(tmp_path, {"jd": provider}, scheduler=False)
    store = app.state.store
    try:
        account = store.add_account("jd", "合成京东账号")["id"]
        store.save_credentials(account, {"cookies": {"synthetic": "SYNTHETIC_SECRET"}})
        if had_prior:
            store.success(account, SyncResult([Parcel("SYNTHETIC_JD_SOURCE",
                tracking_number="SYNTHETIC_JD_WAYBILL", carrier="合成快递", status="pending",
                pickup_code="SYNTHETIC_CURRENT_CODE")]))
        assert app.state.sync_one(account) == "succeeded"
        assert provider.contexts == [had_prior]
        assert store.account(account)["status"] == ("partial" if had_prior else "ready")
        records = store.parcels()
        assert len(records) == int(had_prior)
        if had_prior:
            assert records[0]["status"] == "pending" and not records[0]["absent"]
            assert records[0]["pickup_code"] == "SYNTHETIC_CURRENT_CODE"
    finally:
        store.db.close()
