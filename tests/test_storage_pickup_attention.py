"""Only explicit, present Fengchao pending state raises a retention warning."""
import pytest

from app.providers.base import Parcel, SyncResult
from app.storage import Store


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / "synthetic-attention")
    yield db
    db.db.close()


def account(store, provider="fengchao", label="合成丰巢"):
    return store.add_account(provider, label)["id"]


def put(store, aid, source="SYNTHETIC-SOURCE", *, status="pending", raw="滞留中", seen="2026-10-22T08:00:00Z"):
    store.success(aid, SyncResult([Parcel(source_id=source, tracking_number="SYNTHETIC-RETAIN-001", carrier="中通",
                                         status=status, status_raw=raw, pickup_code="SYNTHETIC-CODE",
                                         updated_at="2026-01-01 08:00:00",
                                         events=[{"time": "2026-01-01 08:00:00", "text": "合成入柜"}])]))
    store.write("UPDATE source_parcels SET seen_at=? WHERE account_id=?", (seen, aid))


def test_retained_source_survives_a_newer_plain_pending_source_and_preserves_raw(store):
    retained, newer = account(store, label="合成滞留来源"), account(store, label="合成普通来源")
    put(store, retained, source="SYNTHETIC-RETAINED")
    put(store, newer, source="SYNTHETIC-NEWER", raw="待取件", seen="2026-10-22T09:00:00Z")
    result = store.parcels()[0]
    assert result["status_raw"] == "待取件"
    assert result["pickup_attention"] == {"kind": "retained", "label": "丰巢滞留中"}
    assert result["pickup_attention_sources"] == [{
        "kind": "retained", "label": "丰巢滞留中", "provider": "fengchao", "status_text": "滞留中",
        "account_id": retained, "source_id": "SYNTHETIC-RETAINED", "source_label": "合成滞留来源",
        "health": "ready", "seen_at": "2026-10-22T08:00:00Z"}]
    assert {source["status_raw"] for source in result["sources"]} == {"滞留中", "待取件"}
    assert len(result["events"]) == 1 and result["events"][0]["text"] == "合成入柜"
    assert "event_at" not in result["pickup_attention_sources"][0]


@pytest.mark.parametrize("raw", ["未滞留", "滞留已解除", "不再滞留中", "曾经滞留中", "待取件", "已入柜", "", "滞留中已取出"])
def test_negated_historical_or_merely_old_pending_never_guesses_retention(store, raw):
    aid = account(store)
    put(store, aid, raw=raw)
    result = store.parcels()[0]
    assert result["pickup_attention"] is None and result["pickup_attention_sources"] == []


@pytest.mark.parametrize("status", ["collected", "in_transit", "unknown", "exception"])
def test_nonpending_source_or_final_status_never_raises_attention(store, status):
    aid = account(store)
    put(store, aid, status=status)
    result = store.parcels()[0]
    assert result["pickup_attention"] is None and result["pickup_attention_sources"] == []


def test_absent_old_retention_is_not_a_current_warning(store):
    aid = account(store)
    put(store, aid)
    store.success(aid, SyncResult([]))
    result = store.parcels()[0]
    assert result["absent"] and result["pickup_attention"] is None


def test_manual_collection_clears_attention_without_changing_encrypted_source_state(store):
    aid = account(store)
    put(store, aid)
    original = store.query("SELECT payload FROM source_parcels")[0]["payload"]
    pid = store.parcels()[0]["id"]
    assert store.set_collected(pid, True)
    result = store.parcels()[0]
    assert result["status"] == "collected" and result["manual_collected"]
    assert result["pickup_attention"] is None and result["pickup_attention_sources"] == []
    assert store.query("SELECT payload FROM source_parcels")[0]["payload"] == original
    assert store.set_collected(pid, False)
    assert store.parcels()[0]["pickup_attention"]["kind"] == "retained"


def test_a_failed_source_retains_explicit_last_known_warning_with_its_health_and_observation_time(store):
    aid = account(store)
    put(store, aid)
    store.failure(aid, "network_error", "合成网络异常")
    result = store.parcels()[0]
    assert result["pickup_attention_sources"][0]["health"] == "network_error"
    assert result["pickup_attention_sources"][0]["seen_at"] == "2026-10-22T08:00:00Z"
    assert result["needs_review"]


def test_other_platform_text_does_not_masquerade_as_fengchao_state(store):
    aid = account(store, provider="cainiao")
    put(store, aid)
    assert store.parcels()[0]["pickup_attention"] is None


def test_both_current_fengchao_sources_are_retained_without_adding_events(store):
    first, second = account(store), account(store, label="合成第二丰巢")
    put(store, first, source="SYNTHETIC-FIRST")
    put(store, second, source="SYNTHETIC-SECOND", raw=" 滞留中 ")
    result = store.parcels()[0]
    assert len(result["pickup_attention_sources"]) == 2
    assert len(result["events"]) == 1 and len(result["events"][0]["sources"]) == 2
