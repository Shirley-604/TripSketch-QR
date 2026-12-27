import asyncio
from datetime import date, timedelta

import pytest

from app.models.schemas import RecommendationPlace, RecommendationResponse
from app.services.recommendation_store import RecommendationStore
from app.services import shanghai_snapshot

PUBLIC_CARD_SEED = shanghai_snapshot.BUNDLED_CARD_SEED


@pytest.fixture
def snapshot_store(monkeypatch, tmp_path):
    store = RecommendationStore.__new__(RecommendationStore)
    store.db_path = tmp_path / "trip_planner.sqlite3"
    monkeypatch.setattr(shanghai_snapshot, "get_recommendation_store", lambda: store)
    monkeypatch.setattr(shanghai_snapshot, "BUNDLED_CARD_SEED", tmp_path / "empty-seed.json")
    monkeypatch.setattr(shanghai_snapshot, "_refresh_task", None)
    monkeypatch.setattr(shanghai_snapshot, "_refresh_state", {"status": "idle", "message": ""})


def test_clean_deployment_gets_shanghai_summaries_without_xhs_cache(snapshot_store, monkeypatch):
    monkeypatch.setattr(shanghai_snapshot, "BUNDLED_CARD_SEED", PUBLIC_CARD_SEED)
    groups = shanghai_snapshot.get_snapshot()["categories"]
    summaries = [card for group in groups.values() for card in group if card.get("insight_url")]
    assert len(summaries) >= 40
    assert any(c["name"].startswith("裕兴记") for c in summaries)
    assert sum(bool(c.get("opening_hours")) for group in groups.values() for c in group) >= 400
    assert all(card["insight_url"].startswith("https://www.xiaohongshu.com/explore/")
               and "?" not in card["insight_url"] for card in summaries)
    db = shanghai_snapshot.get_recommendation_store().db_path
    assert not (db.parent / "xhs_note_cache.sqlite3").exists()


def test_existing_deployment_imports_once_without_losing_local_updates(snapshot_store, monkeypatch):
    import json

    cards = shanghai_snapshot._seed_cards()
    custom = shanghai_snapshot._stable_card({**cards["美食"][0], "name": "原有本地餐厅"})
    cards["美食"].append(custom)
    timestamp = "2026-12-01T00:00:00+00:00"
    with shanghai_snapshot.get_recommendation_store().get_connection() as conn, conn:
        conn.execute("CREATE TABLE shanghai_demo_snapshot (id INTEGER PRIMARY KEY, cards TEXT NOT NULL, updated_at TEXT)")
        conn.execute("INSERT INTO shanghai_demo_snapshot VALUES (1, ?, ?)", (json.dumps(cards), timestamp))

    monkeypatch.setattr(shanghai_snapshot, "BUNDLED_CARD_SEED", PUBLIC_CARD_SEED)
    snapshot = shanghai_snapshot.get_snapshot()
    assert snapshot["updated_at"] == timestamp
    assert any(card.get("insight_url") for card in snapshot["categories"]["美食"])
    assert any(card["id"] == custom["id"] for card in snapshot["categories"]["美食"])

    summary_card = next(card for card in snapshot["categories"]["美食"] if card.get("insight_url"))
    fresh = RecommendationPlace.model_validate({**summary_card, "description": "队友新写的地点说明"})
    shanghai_snapshot.persist_refresh({"美食": [fresh]})
    groups = shanghai_snapshot.get_snapshot()["categories"]
    updated = next(card for card in groups["美食"] if card["id"] == fresh.id)
    assert updated["description"] == "队友新写的地点说明"


def test_seeded_catalog_and_date_filter(snapshot_store):
    initial = shanghai_snapshot.get_snapshot()
    assert initial["updated_at"] is None
    assert all(initial["categories"][kind] for kind in ("景点", "美食", "地标"))
    first, _ = shanghai_snapshot._date_range(None, None)
    final = first + timedelta(days=2)
    card = RecommendationPlace.model_validate({
        **initial["categories"]["景点"][0],
        "name": "测试展览", "category": "活动", "source_type": "xiaohongshu",
        "event_start": first.isoformat(), "event_end": final.isoformat(),
    })
    assert shanghai_snapshot.persist_refresh({"活动": [card]}) == 1
    assert "测试展览" in {item["name"] for item in shanghai_snapshot.get_snapshot(final, final)["categories"]["活动"]}
    after = final + timedelta(days=1)
    assert "测试展览" not in {item["name"] for item in shanghai_snapshot.get_snapshot(after, after)["categories"]["活动"]}
    assert shanghai_snapshot.persist_refresh({}) == 0
    assert shanghai_snapshot.get_snapshot()["categories"]["美食"] == initial["categories"]["美食"]


def test_snapshot_hides_closed_store_in_existing_cache_and_after_refresh(snapshot_store):
    import json

    sample = shanghai_snapshot.get_snapshot()["categories"]["美食"][0]
    old = {**sample, "id": -1, "name": "小绍兴（云南南路店）"}
    with shanghai_snapshot.get_recommendation_store().get_connection() as conn, conn:
        cards = json.loads(conn.execute("SELECT cards FROM shanghai_demo_snapshot WHERE id = 1").fetchone()[0])
        cards["美食"].append(old)
        conn.execute("UPDATE shanghai_demo_snapshot SET cards = ? WHERE id = 1", (json.dumps(cards),))
    assert old["name"] not in {card["name"] for card in shanghai_snapshot.get_snapshot()["categories"]["美食"]}

    names = ["小绍兴", "小绍兴云南南路店", "小绍兴（云南路老字号美食街店）（暂停营业）", "小绍兴（山西南路店）"]
    refresh = [RecommendationPlace.model_validate({**sample, "name": name}) for name in names]
    assert shanghai_snapshot.persist_refresh({"美食": refresh}) == 1
    visible = {card["name"] for card in shanghai_snapshot.get_snapshot()["categories"]["美食"]}
    assert visible.intersection(names) == {"小绍兴（山西南路店）"}


@pytest.mark.asyncio
async def test_failed_refresh_keeps_old_snapshot(monkeypatch, snapshot_store):
    release = asyncio.Event()

    async def map_failure():
        raise ValueError("unavailable")

    async def fetch_empty(request):
        await release.wait()
        return RecommendationResponse(success=True, data=[])

    async def no_new_prices():
        return 0

    monkeypatch.setattr(shanghai_snapshot, "fetch_map_cards", map_failure)
    monkeypatch.setattr(shanghai_snapshot, "cache_snapshot_prices", no_new_prices)
    old = shanghai_snapshot.get_snapshot(date(2026, 12, 3), date(2026, 12, 5))
    result = shanghai_snapshot.start_refresh(fetch_empty, None, None)
    task = shanghai_snapshot._refresh_task
    assert result["status"] == "running"
    shanghai_snapshot.start_refresh(fetch_empty, None, None)
    assert shanghai_snapshot._refresh_task is task
    assert shanghai_snapshot.get_snapshot(date(2026, 12, 3), date(2026, 12, 5))["categories"] == old["categories"]
    release.set()
    await task
    latest = shanghai_snapshot.get_snapshot(date(2026, 12, 3), date(2026, 12, 5))
    assert latest["refresh"]["status"] == "failed"
    assert latest["categories"] == old["categories"]
    assert latest["updated_at"] == old["updated_at"]


def test_import_keeps_place_evidence_and_canonical_link(snapshot_store):
    import json
    import sqlite3

    store = shanghai_snapshot.get_recommendation_store()
    public_path = "/explore/0123456789abcdef01234567"
    note = {
        "title": "上海外滩散步",
        "desc": "外滩晚上适合散步。外滩周末人多。测试整篇正文不会写入快照。",
        "url": f"https://www.xiaohongshu.com{public_path}?xsec_token=omit",
    }
    with sqlite3.connect(store.db_path.parent / "xhs_note_cache.sqlite3") as conn:
        conn.execute("CREATE TABLE cached_note_details (payload, saved_at)")
        conn.execute("INSERT INTO cached_note_details VALUES (?, 1)", (json.dumps(note, ensure_ascii=False),))

    assert shanghai_snapshot.cache_local_recommendations() == 1
    assert shanghai_snapshot.cache_local_recommendations() == 0
    card = next(card for card in shanghai_snapshot.get_snapshot()["categories"]["景点"] if card["name"] == "外滩")
    assert card["recommendation_summary"] == "外滩晚上适合散步"
    assert card["avoidance_summary"] == "外滩周末人多"
    assert card["insight_url"] == "https://www.xiaohongshu.com" + public_path
    assert note["desc"] not in json.dumps(card, ensure_ascii=False)


def test_partial_refresh_keeps_full_place_summary(snapshot_store):
    card = shanghai_snapshot.get_snapshot()["categories"]["景点"][0]
    original = RecommendationPlace.model_validate({
        **card, "insight_url": "https://www.xiaohongshu.com/explore/0123456789abcdef01234567",
        "recommendation_summary": "夜景值得看", "avoidance_summary": "周末人多",
    })
    shanghai_snapshot.persist_refresh({"景点": [original]})
    partial = original.model_copy(update={
        "insight_url": "https://www.xiaohongshu.com/explore/111111111111111111111111",
        "recommendation_summary": "原文未提及", "avoidance_summary": "注意交通",
    })
    shanghai_snapshot.persist_refresh({"景点": [partial]})
    cached = shanghai_snapshot.get_snapshot()["categories"]["景点"][0]
    assert cached["recommendation_summary"] == original.recommendation_summary
    assert cached["avoidance_summary"] == original.avoidance_summary
    assert cached["insight_url"] == original.insight_url


def test_food_snapshot_upgrades_old_excerpt_using_relevant_cached_note(snapshot_store, monkeypatch):
    from app.services.note_places import summary_length

    url = "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"
    restaurant = shanghai_snapshot.get_snapshot()["categories"]["美食"][0]
    name = restaurant["name"]
    old = RecommendationPlace.model_validate({
        **restaurant, "recommendation_summary": "推荐小笼", "avoidance_summary": "原文未提及",
    })
    shanghai_snapshot.persist_refresh({"美食": [old]})
    note = (
        f"{name}的招牌鲜肉小笼皮薄，咬开能尝到鲜甜的汤汁，刚端上来时适合先放一会儿。"
        f"{name}还有蟹粉小笼，原帖觉得馅料鲜味更浓，两个人可以各点一笼比较口味。"
        f"{name}的蟹粉小笼分量适合搭配一碗清汤，原帖说口味较重时也可搭配店里提供的醋。"
        f"{name}周末午饭时间需要等位，原帖到店时队伍已经排到门口，赶时间可考虑错开正午。"
        "大壶春的招牌生煎好吃。"
    )
    monkeypatch.setattr(shanghai_snapshot, "_cached_notes", lambda _path: [(f"上海{name}", note, url)])

    shanghai_snapshot.cache_local_recommendations()
    card = next(card for card in shanghai_snapshot.get_snapshot()["categories"]["美食"] if card["name"] == name)
    recommendation = card["recommendation_summary"]
    avoidance = card["avoidance_summary"]
    assert "汤汁" in recommendation and "蟹粉" in recommendation
    assert "等位" in avoidance and "大壶春" not in recommendation
    assert 150 <= summary_length(recommendation, avoidance) <= 200
    assert card["insight_url"] == url
    assert shanghai_snapshot.cache_local_recommendations() == 0


@pytest.mark.asyncio
async def test_food_prefetch_uses_cached_full_summaries_and_stops_on_login_failure(snapshot_store):
    foods = shanghai_snapshot.get_snapshot()["categories"]["美食"]
    first, second, third = (card["name"] for card in foods[:3])
    url = "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"
    summary = {
        "recommendation_summary": "甲" * 150,
        "avoidance_summary": "周末需要等位",
        "source_url": url,
        "sources": [{"title": "探店笔记", "author": "小红书用户", "url": url}],
    }
    shanghai_snapshot.cache_place_insights(first, summary, category="美食")
    checked = []

    async def fetch(name):
        checked.append(name)
        if name == second:
            return {"data": summary}
        return {"data": None, "message": "小红书登录已失效，请重新扫码"}

    result = await shanghai_snapshot.prefetch_food_insights(fetch)
    assert checked == [second, third]
    assert result["updated"] == 1
    assert "重新扫码" in result["blocked"]
    cached = {card["name"]: card for card in shanghai_snapshot.get_snapshot()["categories"]["美食"]}
    assert cached[second]["insight_url"] == url
    assert cached[second]["insight_sources"] == summary["sources"]
    assert cached[second]["recommendation_summary"] == summary["recommendation_summary"]
    assert not cached[third].get("recommendation_summary")


def test_cached_food_notes_match_branch_without_display_punctuation(snapshot_store, monkeypatch):
    matching = ("豫园探店", "豫园附近的德兴馆有本帮菜。", "https://www.xiaohongshu.com/explore/a")
    other_branch = ("南京东路探店", "德兴馆南京东路店。", "https://www.xiaohongshu.com/explore/b")
    monkeypatch.setattr(shanghai_snapshot, "_cached_notes", lambda _path: [matching, other_branch, matching])

    notes = shanghai_snapshot.get_cached_place_notes("上海德兴馆（豫园店）")

    assert [note["source_url"] for note in notes] == [matching[2]]


def test_snapshot_reads_seasonal_tickets_and_keeps_cached_food_price(snapshot_store):
    quote = {
        "amount": 33, "label": "高德人均参考", "url": "https://uri.amap.com/marker?id=123",
        "checked": "2026-12-04",
    }
    cards, _ = shanghai_snapshot._load()
    food = cards["美食"][0]
    assert shanghai_snapshot._store_snapshot_prices({food["id"]: quote}) == 1
    shanghai_snapshot.persist_refresh({"美食": [RecommendationPlace.model_validate(food)]})
    winter = date(2026, 12, 4)
    summer = date(2027, 5, 4)
    for when, ticket in [(winter, 30), (summer, 40)]:
        snapshot = shanghai_snapshot.get_snapshot(when, when)["categories"]
        prices = {card["name"]: card.get("price_evidence") for group in snapshot.values() for card in group}
        assert prices[food["name"]] == quote
        assert prices["豫园"]["amount"] == ticket
        assert prices["外滩"]["amount"] == 0
