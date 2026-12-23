"""Explicit retired-source caches preserve pickup evidence, without polling."""
import json

from fastapi.testclient import TestClient
import pytest

from app import main
from app.account_attention import build_account_attention
from app.mobile_feed import build_mobile_feed
from app.providers.base import Parcel, SyncResult
from app.storage import Store


def source(store, label, provider="cainiao"):
    aid = store.add_account(provider, label)["id"]
    store.save_credentials(aid, {"synthetic": "SYNTHETIC_PRIVATE_TOKEN"})
    return aid


def parcel(source_id="SYNTHETIC-SOURCE", status="pending", day=20, code="SYNTHETIC-CODE", *, dated=True):
    text = "收件人已从驿站取走快递" if status == "collected" else "包裹已暂存至合成驿站，凭取件码领取" if status == "pending" else "合成包裹正在运输中"
    stamp = f"2026-10-{day:02d}T12:00:00+08:00" if dated else ""
    return Parcel(source_id, "SYNTHETIC-SHARED-TRACK", "中通", status=status, pickup_code=code if status == "pending" else "",
                  location="合成驿站", updated_at=stamp, collected_at=stamp if status == "collected" else "",
                  events=[{"time": stamp, "text": text, "stage": "已取走" if status == "collected" else "待取件" if status == "pending" else "运输中"}])


def plan(store, retired, primary=()):
    (store.root / "query-source-plan.json").write_text(json.dumps({
        "schema_version": 1, "retired_account_ids": list(retired), "primary_account_ids": list(primary)}), "utf-8")


def retire(store, aid):
    store.write("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))


def test_only_explicit_plan_preserves_paused_current_source_and_plan_invalidates_cache(tmp_path):
    store = Store(tmp_path / "db")
    aid = source(store, "合成退役号")
    store.success(aid, SyncResult([parcel()]))
    retire(store, aid)
    assert store.parcels() == []  # Ordinary pause keeps its existing contract.
    original = store.query("SELECT * FROM source_parcels")
    plan(store, [aid])
    result = store.parcels()[0]
    assert result["query_suspended"] is True
    assert result["status"] == "pending" and result["pickup_code"] == "SYNTHETIC-CODE"
    assert result["pickup_code_needs_review"] and "来源已停用" in result["pickup_code_message"]
    assert result["sources"][0]["query_suspended"] is True and result["sources"][0]["health"] == "paused"
    assert result["pickup_code_sources"][0]["eligible"] is False
    assert result["pickup_code_sources"][0]["fallback_eligible"] is True
    assert store.query("SELECT * FROM source_parcels") == original
    assert store.account(aid)["has_credentials"] is True
    plan(store, [])
    assert store.parcels() == []
    store.db.close()


def test_retired_terminal_only_history_is_on_demand_but_nonterminal_sources_remain(tmp_path):
    store = Store(tmp_path / "db")
    aid = source(store, "合成退役来源")
    rows = []
    for n, status in enumerate(("pending", "in_transit", "unknown", "exception", "collected")):
        p = parcel(f"SYNTHETIC-{n}", status)
        p.tracking_number = f"SYNTHETIC-TRACK-{n}"
        if status == "unknown":
            p.events, p.updated_at = [], ""
        rows.append(p)
    store.success(aid, SyncResult(rows))
    retire(store, aid); plan(store, [aid])
    current = store.parcels()
    assert len(current) == 4 and {p["status"] for p in current} == {"pending", "in_transit", "unknown", "exception"}
    assert all(p["query_suspended"] for p in current)
    history = store.account_history(aid)
    assert len(history["parcels"]) == 5 and all(p["history_only"] and not p["current_pickup"] for p in history["parcels"])
    store.db.close()


def test_retired_real_later_pickup_still_finishes_older_active_waiting(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成停用取走证据")
    active = source(store, "合成启用主号")
    store.success(old, SyncResult([parcel("SYNTHETIC-OLD", "collected", day=22)]))
    store.success(active, SyncResult([parcel("SYNTHETIC-NEW", "pending", day=20)]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert len(store.parcels()) == 1
    assert row["status"] == "collected" and row["pickup_code"] == ""
    assert row["manual_collected"] is False and row["query_suspended"] is False
    assert any(source["query_suspended"] for source in row["sources"])
    store.db.close()


def test_retired_typed_pickup_time_without_trace_is_not_lost(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成旧来源")
    active = source(store, "合成主来源")
    taken = parcel("SYNTHETIC-OLD", "collected", day=22)
    taken.events = []
    store.success(old, SyncResult([taken]))
    store.success(active, SyncResult([parcel("SYNTHETIC-NEW", "pending", day=20)]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == taken.collected_at
    store.db.close()


def test_new_actual_active_arrival_can_reopen_after_old_retired_pickup(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成停用来源")
    active = source(store, "合成启用来源")
    store.success(old, SyncResult([parcel("SYNTHETIC-OLD", "collected", day=20)]))
    store.success(active, SyncResult([parcel("SYNTHETIC-NEW", "pending", day=24, code="SYNTHETIC-NEW-CODE")]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == "SYNTHETIC-NEW-CODE"
    assert row["query_suspended"] is False
    store.db.close()


def test_retired_undated_inventory_cannot_veto_new_active_explicit_pickup(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成旧库存")
    active = source(store, "合成取走来源", "jd")
    store.success(old, SyncResult([parcel("SYNTHETIC-OLD", "pending", dated=False)]))
    store.success(active, SyncResult([parcel("SYNTHETIC-NEW", "collected", day=24)]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["pickup_code"] == "" and not row["query_suspended"]
    store.db.close()


def test_retired_signature_station_text_does_not_invent_personal_pickup(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成柜站签收")
    p = parcel()
    p.status_raw = "已签收"
    p.events = [{"time": p.updated_at, "text": "【代收点】包裹已投递至合成驿站，请凭取件码领取", "stage": "已签收", "stage_origin": "source"}]
    store.success(old, SyncResult([p])); retire(store, old); plan(store, [old])
    row = store.parcels()[0]
    assert row["status"] == "pending" and row["collected_at"] == "" and row["manual_collected"] is False
    assert row["pickup_code"] == "SYNTHETIC-CODE" and row["query_suspended"]
    store.db.close()


def test_restoring_enabled_account_immediately_removes_cache_identity(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成可恢复来源")
    store.success(old, SyncResult([parcel()])); retire(store, old); plan(store, [old])
    assert store.parcels()[0]["query_suspended"]
    store.write("UPDATE accounts SET enabled=1 WHERE id=?", (old,))
    current = store.parcels()[0]
    assert not current["query_suspended"] and not current["pickup_code_needs_review"]
    assert current["pickup_code_sources"][0]["eligible"]
    store.db.close()


def test_retired_normalization_cache_is_bounded_and_trace_change_invalidates(tmp_path, monkeypatch):
    store = Store(tmp_path / "db")
    old = source(store, "合成退役来源")
    store.success(old, SyncResult([parcel()])); retire(store, old); plan(store, [old])
    assert store.parcels()[0]["status"] == "pending"
    assert store._retired_source_cache_bytes <= store.RETIRED_NORMALIZATION_CACHE_BYTES
    version = store.account(old)["credentials_version"]
    # This simulates a controlled cache maintenance write, not an upstream call.
    assert store.save_trace(old, "SYNTHETIC-SOURCE", [{"time": "2026-10-24T12:00:00+08:00", "text": "收件人已从驿站取走快递", "stage": "已取走"}], version)
    assert store.parcels() == []
    assert store.account_history(old)["parcels"][0]["status"] == "collected"
    store.db.close()


def test_malformed_private_plan_cannot_silently_turn_preserved_codes_empty(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成退役来源")
    store.success(old, SyncResult([parcel()])); retire(store, old); plan(store, [old])
    assert store.parcels()[0]["pickup_code"]
    (store.root / "query-source-plan.json").write_text('{"schema_version":true}', "utf-8")
    with pytest.raises(ValueError, match="Invalid query source plan"):
        store.parcels()
    store.db.close()


def test_mobile_feed_and_paused_attention_keep_cache_provenance_without_login_alarm(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成授权曾失效的停用来源")
    store.success(old, SyncResult([parcel()])); store.failure(old, "auth_expired", "合成过往失效")
    retire(store, old); plan(store, [old])
    rows, accounts = store.parcels(), store.accounts()
    feed = build_mobile_feed({"parcels": rows, "accounts": accounts, "phones": []})
    row = feed["parcels"][0]
    assert row["query_suspended"] and row["query_suspended_message"]
    assert row["sources"][0]["query_suspended"] and row["pickup_code_sources"][0]["query_suspended"]
    from datetime import datetime, timezone
    attention = build_account_attention(accounts, rows, clock=datetime(2026, 10, 24, tzinfo=timezone.utc))
    assert attention["action_count"] == attention["pickup_count"] == attention["coverage_count"] == 0
    assert attention["items"][0]["kind"] == "paused" and attention["items"][0]["impact"] == "none"
    assert "SYNTHETIC_PRIVATE_TOKEN" not in json.dumps(feed)
    store.db.close()


def test_retired_cainiao_cache_is_not_an_automatic_trace_query(tmp_path):
    class NoQuery:
        calls = 0
        def query_trace(self, *args):
            self.calls += 1
            raise AssertionError("Retired cache details must not trigger a platform")
    provider = NoQuery()
    app = main.create_app(tmp_path / "db", {"cainiao": provider}, scheduler=False)
    store = app.state.store
    old = source(store, "合成缓存来源")
    store.success(old, SyncResult([parcel()])); retire(store, old); plan(store, [old])
    with TestClient(app) as client:
        client.post("/api/session", json={"code": store.access_code})
        row = client.get("/api/dashboard").json()["parcels"][0]
        assert row["trace_available"] is False
        result = client.post(f"/api/parcels/{row['id']}/trace", json={})
        assert result.status_code == 200 and result.json()["cached"] is True
        assert provider.calls == 0
    store.db.close()


def test_new_unknown_placeholder_does_not_hide_retired_code_or_transport(tmp_path):
    for index, status in enumerate(("pending", "in_transit")):
        store = Store(tmp_path / f"db-{index}")
        old = source(store, "合成停用事实")
        active = source(store, "合成主号占位", "jd")
        store.success(old, SyncResult([parcel("SYNTHETIC-OLD", status)]))
        placeholder = parcel("SYNTHETIC-NEW", "unknown")
        placeholder.events, placeholder.updated_at, placeholder.pickup_code = [], "", ""
        store.success(active, SyncResult([placeholder]))
        retire(store, old); plan(store, [old], [active])
        row = store.parcels()[0]
        assert row["status"] == status and row["query_suspended"] is True
        if status == "pending":
            assert row["pickup_code"] == "SYNTHETIC-CODE" and row["pickup_code_needs_review"]
        store.db.close()


def test_active_same_waybill_fresh_code_is_not_marked_outdated_by_retired_duplicate(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成停用副本")
    active = source(store, "合成有效主号")
    store.success(old, SyncResult([parcel("SYNTHETIC-OLD", day=20, code="SYNTHETIC-OLD-CODE")]))
    store.success(active, SyncResult([parcel("SYNTHETIC-NEW", day=24, code="SYNTHETIC-NEW-CODE")]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert row["pickup_code"] == "SYNTHETIC-NEW-CODE"
    assert row["query_suspended"] is False and row["pickup_code_needs_review"] is False
    assert row["needs_review"] is False and row["pickup_code_conflict"] is False
    store.db.close()


def test_normal_absent_source_is_not_mislabeled_as_retired_cache(tmp_path):
    store = Store(tmp_path / "db")
    active = source(store, "合成普通来源")
    store.success(active, SyncResult([parcel()]))
    store.success(active, SyncResult([]))
    row = store.parcels()[0]
    assert row["absent"] is True and row["query_suspended"] is False
    assert row["query_suspended_message"] == ""
    retire(store, active)
    history = store.account_history(active)["parcels"][0]
    assert history["history_only"] and history["query_suspended"] is False
    store.db.close()


def test_retired_absent_source_never_overrides_present_active_identity(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成旧缺席来源")
    active = source(store, "合成启用来源")
    store.success(old, SyncResult([parcel("SYNTHETIC-OLD", day=20)]))
    store.success(old, SyncResult([]))
    store.success(active, SyncResult([parcel("SYNTHETIC-NEW", day=24, code="SYNTHETIC-NEW-CODE")]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert row["absent"] is False and row["query_suspended"] is False
    assert row["pickup_code"] == "SYNTHETIC-NEW-CODE"
    store.db.close()


def test_retired_native_pickup_without_date_is_not_revived_by_empty_active_placeholder(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成明确原生已取")
    active = source(store, "合成主号空占位", "jd")
    taken = parcel("SYNTHETIC-OLD", "collected", dated=False)
    taken.events, taken.completion_basis = [], "native_pickup"
    store.success(old, SyncResult([taken]))
    placeholder = parcel("SYNTHETIC-NEW", "unknown", dated=False)
    placeholder.events, placeholder.pickup_code = [], ""
    store.success(active, SyncResult([placeholder]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == ""
    assert row["completion_basis"] == "native_pickup" and row["manual_collected"] is False
    assert row["pickup_code"] == "" and row["query_suspended"] is False
    store.db.close()


def test_retired_undated_native_pickup_cannot_hide_actual_active_pending_inventory(tmp_path):
    store = Store(tmp_path / "db")
    old = source(store, "合成旧原生取走")
    active = source(store, "合成实际当前到站")
    taken = parcel("SYNTHETIC-OLD", "collected", dated=False)
    taken.events, taken.completion_basis = [], "native_pickup"
    store.success(old, SyncResult([taken]))
    store.success(active, SyncResult([parcel("SYNTHETIC-NEW", "pending", day=24, code="SYNTHETIC-ACTUAL-CODE")]))
    retire(store, old); plan(store, [old], [active])
    row = store.parcels()[0]
    assert row["status"] == "pending" and row["pickup_code"] == "SYNTHETIC-ACTUAL-CODE"
    assert row["status_conflict"] is True and row["query_suspended"] is False
    store.db.close()


@pytest.mark.parametrize("waiting_day,dated,expected", [(20, True, "collected"), (20, False, "collected"), (25, True, "pending")])
def test_three_sources_retired_native_time_cannot_be_revived_by_older_cache(tmp_path, waiting_day, dated, expected):
    store = Store(tmp_path / "db")
    taken = source(store, "合成退役已取来源")
    waiting = source(store, "合成退役库存来源", "jd")
    active = source(store, "合成主号空占位", "pdd")
    done = parcel("SYNTHETIC-TAKEN", "collected", day=24)
    done.events, done.completion_basis = [], "native_pickup"
    store.success(taken, SyncResult([done]))
    store.success(waiting, SyncResult([parcel("SYNTHETIC-WAITING", "pending", day=waiting_day, dated=dated)]))
    placeholder = parcel("SYNTHETIC-PLACEHOLDER", "unknown", dated=False)
    placeholder.events, placeholder.pickup_code = [], ""
    store.success(active, SyncResult([placeholder]))
    retire(store, taken); retire(store, waiting); plan(store, [taken, waiting], [active])
    row = store.parcels()[0]
    assert row["status"] == expected
    assert row["pickup_code"] == ("" if expected == "collected" else "SYNTHETIC-CODE")
    assert row["collected_at"] == (done.collected_at if expected == "collected" else "")
    assert row["manual_collected"] is False
    store.db.close()


@pytest.mark.parametrize("status,text", [
    ("pending", "快递已暂存至合成驿站，请凭取件码领取"),
    ("in_transit", "快递正在运输中"),
    ("exception", "快递派送失败，包裹异常"),
])
@pytest.mark.parametrize("day", [20, 24, 25])
@pytest.mark.parametrize("undated_neutral", [False, True])
def test_retired_known_physical_date_survives_undated_neutral_node(tmp_path, status, text, day, undated_neutral):
    store = Store(tmp_path / "db")
    taken = source(store, "合成退役取走事实")
    cached = source(store, "合成退役物流证据", "jd")
    active = source(store, "合成主号空占位", "pdd")
    done = parcel("SYNTHETIC-TAKEN", "collected", day=24)
    done.events, done.completion_basis = [], "native_pickup"
    store.success(taken, SyncResult([done]))
    previous = parcel("SYNTHETIC-ACTIVITY", status, day=day)
    previous.events = [{"time": previous.updated_at, "text": text}]
    if undated_neutral:
        previous.events.append({"time": "", "text": "合成：暂无更多物流信息"})
    store.success(cached, SyncResult([previous]))
    placeholder = parcel("SYNTHETIC-PLACEHOLDER", "unknown", dated=False)
    placeholder.events, placeholder.pickup_code = [], ""
    store.success(active, SyncResult([placeholder]))
    retire(store, taken); retire(store, cached); plan(store, [taken, cached], [active])
    row = store.parcels()[0]
    expected = "collected" if day < 24 else status
    assert row["status"] == expected
    assert row["pickup_code"] == ("SYNTHETIC-CODE" if expected == "pending" else "")
    assert row["collected_at"] == (done.collected_at if expected == "collected" else "")
    assert row["manual_collected"] is False
    store.db.close()


@pytest.mark.parametrize("status,text", [
    ("pending", "快递已暂存至合成驿站，请凭取件码领取"),
    ("in_transit", "快递正在运输中"),
    ("exception", "快递派送失败，包裹异常"),
    ("unknown", "快递已暂存至合成驿站，请凭取件码领取"),
])
def test_undated_retired_native_cannot_hide_other_retired_dated_activity(tmp_path, status, text):
    store = Store(tmp_path / "db")
    taken = source(store, "合成退役无日期取走")
    cached = source(store, "合成退役有日期物理记录", "jd")
    active = source(store, "合成主号空占位", "pdd")
    done = parcel("SYNTHETIC-TAKEN", "collected", dated=False)
    done.events, done.completion_basis = [], "native_pickup"
    store.success(taken, SyncResult([done]))
    previous = parcel("SYNTHETIC-ACTIVITY", status, day=25)
    previous.events = [{"time": previous.updated_at, "text": text},
                       {"time": "", "text": "合成：暂无更多物流信息"}]
    store.success(cached, SyncResult([previous]))
    placeholder = parcel("SYNTHETIC-PLACEHOLDER", "unknown", dated=False)
    placeholder.events, placeholder.pickup_code = [], ""
    store.success(active, SyncResult([placeholder]))
    retire(store, taken); retire(store, cached); plan(store, [taken, cached], [active])
    row = store.parcels()[0]
    assert row["status"] != "collected" and row["collected_at"] == ""
    if status == "pending":
        assert row["status"] == "pending" and row["pickup_code"] == "SYNTHETIC-CODE"
    store.db.close()


def test_undated_retired_native_does_not_erase_other_retired_real_completion_date(tmp_path):
    store = Store(tmp_path / "db")
    undated = source(store, "合成退役无日期取走")
    dated = source(store, "合成退役有日期取走", "jd")
    active = source(store, "合成主号空占位", "pdd")
    without_date = parcel("SYNTHETIC-UNDATED", "collected", dated=False)
    without_date.events, without_date.completion_basis = [], "native_pickup"
    with_date = parcel("SYNTHETIC-DATED", "collected", day=24)
    with_date.events, with_date.completion_basis = [], "native_pickup"
    store.success(undated, SyncResult([without_date]))
    store.success(dated, SyncResult([with_date]))
    placeholder = parcel("SYNTHETIC-PLACEHOLDER", "unknown", dated=False)
    placeholder.events, placeholder.pickup_code = [], ""
    store.success(active, SyncResult([placeholder]))
    retire(store, undated); retire(store, dated); plan(store, [undated, dated], [active])
    row = store.parcels()[0]
    assert row["status"] == "collected" and row["collected_at"] == with_date.collected_at
    assert row["pickup_code"] == ""
    store.db.close()


@pytest.mark.parametrize("event,expected", [
    ({"time": "", "text": "合成：暂无物流信息"}, "collected"),
    ({"time": "", "text": "暂无物流数据"}, "collected"),
    ({"time": "2026-10-25T12:00:00+08:00", "text": "快件正在运输中", "stage": "运输中"}, "in_transit"),
    ({"time": "2026-10-25T12:00:00+08:00", "text": "快件已暂存至合成驿站，请凭取件码领取", "stage": "待取件"}, "pending"),
])
def test_retired_undated_native_pickup_allows_only_neutral_placeholder_events(tmp_path, event, expected):
    store = Store(tmp_path / "db")
    taken = source(store, "合成退役明确取走")
    active = source(store, "合成主号新信息", "jd")
    done = parcel("SYNTHETIC-TAKEN", "collected", dated=False)
    done.events, done.completion_basis = [], "native_pickup"
    store.success(taken, SyncResult([done]))
    new = parcel("SYNTHETIC-NEW", "unknown", dated=False)
    new.events, new.pickup_code = [event], ""
    store.success(active, SyncResult([new]))
    retire(store, taken); plan(store, [taken], [active])
    row = store.parcels()[0]
    assert row["status"] == expected
    assert row["collected_at"] == ""
    assert row["manual_collected"] is False
    store.db.close()


def test_mixed_undated_positive_and_neutral_events_are_not_an_empty_placeholder(tmp_path):
    store = Store(tmp_path / "db")
    taken = source(store, "合成旧原生已取")
    active = source(store, "合成主号实际未定序信息", "jd")
    done = parcel("SYNTHETIC-TAKEN", "collected", dated=False)
    done.events, done.completion_basis = [], "native_pickup"
    store.success(taken, SyncResult([done]))
    new = parcel("SYNTHETIC-NEW", "unknown", dated=False)
    new.pickup_code = ""
    new.events = [{"time": "", "text": "快件已暂存至合成驿站，请凭取件码领取", "stage": "待取件"},
                  {"time": "", "text": "暂无物流信息"}]
    store.success(active, SyncResult([new]))
    retire(store, taken); plan(store, [taken], [active])
    row = store.parcels()[0]
    assert row["status"] != "collected" and row["collected_at"] == ""
    store.db.close()


@pytest.mark.parametrize("raw,code", [("AGENT_SIGN", ""), ("待取件", ""), ("", "SYNTHETIC-NEW-CODE")])
def test_native_placeholder_guard_never_ignores_explicit_inventory_or_pickup_code(tmp_path, raw, code):
    store = Store(tmp_path / "db")
    taken = source(store, "合成旧原生已取")
    active = source(store, "合成新库存信号", "jd")
    done = parcel("SYNTHETIC-TAKEN", "collected", dated=False)
    done.events, done.completion_basis = [], "native_pickup"
    store.success(taken, SyncResult([done]))
    new = parcel("SYNTHETIC-NEW", "unknown", dated=False)
    new.events, new.status_raw, new.pickup_code = [], raw, code
    store.success(active, SyncResult([new]))
    retire(store, taken); plan(store, [taken], [active])
    assert store.parcels()[0]["status"] != "collected"
    store.db.close()
