import asyncio

import pytest

from app.models.schemas import MapLegRequest, RecommendationRequest, TripRequest
from app.services import card_photos, discovery
from app.services.amap_rest_service import AmapRESTService
from app.services.map_selection import best_match
from app.services.note_titles import format_note_title
from app.services.recommendation_store import RecommendationStore


def test_clean_citations_and_load_old_preferences():
    assert format_note_title("", "#北京[话题]# 逛故宫。第二句") == "逛故宫"
    assert format_note_title("北京    游记\n#北京[话题]#") == "北京 游记"
    assert format_note_title("城" * 100) == "城" * 31 + "…"
    fields = dict(city="北京", walking_preference="需要无障碍路线")
    assert RecommendationRequest(**fields).walking_preference == "尽量少走路"
    assert TripRequest(**fields, travel_days=2, start_date="2026-12-01", end_date="2026-12-02",
                       transportation="步行", accommodation="酒店").walking_preference == "尽量少走路"


def test_map_matching():
    rows = [{"cityname": "上海市", "name": "北京环球影城"},
            {"cityname": "北京市", "name": "北京环球度假区"},
            {"cityname": "北京市", "name": "哈利·波特的魔法世界（园内）"}]
    assert best_match("北京", "北京环球影城", rows) == rows[1]
    assert best_match("北京市", "哈利波特魔法世界", rows) == rows[2]
    assert best_match("杭州", "北京环球影城", rows) is None


@pytest.mark.asyncio
async def test_scenic_parent_and_location(monkeypatch):
    class Service:
        async def _request(self, path, **params):
            if path == "place/detail":
                return {"pois": []}
            return {"pois": [
                dict(name="北京环球度假区", id="park", location="116.67,39.85", address="通州区"),
                dict(name="哈利·波特的魔法世界", id="sub", parent="park"),
            ]}

    monkeypatch.setattr(discovery, "AmapRESTService", Service)
    notes = [dict(city="北京", name=name, category="景点") for name in ("北京环球影城", "哈利波特魔法世界")]
    cards = await discovery.exclude_closed_note_places("北京", notes)
    assert cards[0]["location"]["longitude"] == 116.67 and cards[0]["address"] == "通州区"
    assert discovery.merge_places([], cards, 12) == cards[:1]


@pytest.mark.asyncio
async def test_short_transit_falls_back_to_walking():
    service = AmapRESTService.__new__(AmapRESTService)
    calls = []

    async def request(path, **params):
        calls.append(path)
        if path.endswith("walking"):
            return {"route": {"paths": [{"duration": "300", "distance": "400",
                    "steps": [{"polyline": "116.4,39.9;116.404,39.9"}]}]}}
        return {"route": {}}

    service._request = request
    leg = await service.plan_map_leg(MapLegRequest(city="北京", mode="transit",
        origin=dict(longitude=116.4, latitude=39.9), destination=dict(longitude=116.404, latitude=39.9)))
    assert leg.mode == "walking" and leg.duration == 300 and leg.paths
    assert calls == ["direction/transit/integrated", "direction/walking"]


@pytest.mark.asyncio
async def test_photo_cache_is_persistent_and_coalesces_requests(tmp_path, monkeypatch):
    store = RecommendationStore()
    store.db_path = tmp_path / "cache.db"
    monkeypatch.setattr(card_photos, "get_recommendation_store", lambda: store)
    calls = []

    async def lookup(*args):
        calls.append(args)
        return b"jpeg", "高德地图"

    monkeypatch.setattr(card_photos, "_lookup", lookup)
    await asyncio.gather(*(card_photos.find_photo("北京市", "公园") for _ in range(3)))
    assert await card_photos.find_photo("北京", "公园") == (b"jpeg", "高德地图")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_known_amap_photo_skips_search(monkeypatch):
    async def download(urls, domains, referer):
        assert domains == card_photos.AMAP
        return b"photo"

    def fail_search():
        pytest.fail("A known usable photo needs no further POI search")

    monkeypatch.setattr(card_photos, "best_photo", download)
    monkeypatch.setattr(card_photos, "AmapRESTService", fail_search)
    assert await card_photos._lookup("北京", "公园", "https://store.is.autonavi.com/park") == (b"photo", "高德地图")


def test_online_card_accepts_standard_amap_landscape():
    from io import BytesIO
    from PIL import Image
    from app.services.shanghai_photos import photo_score

    image = BytesIO()
    Image.effect_noise((500, 333), 60).save(image, "JPEG")
    assert not photo_score(image.getvalue())
    assert photo_score(image.getvalue(), min_side=240) > 0
