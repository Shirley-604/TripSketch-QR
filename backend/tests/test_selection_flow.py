import pytest
from app.models.schemas import TripRequest
from app.graph.trip_planner_graph import LangGraphTripPlanner
from app.services import note_places


def test_planner_receives_selection_and_budget():
    request = TripRequest(city='北京', start_date='2026-11-20', end_date='2026-11-22',
                          travel_days=3, transportation='公共交通', accommodation='自行安排，不需要推荐酒店',
                          traveler_count=4, total_budget=2500,
                          selected_places=[{'name': '故宫'}], excluded_places=['长城'])
    prompt = LangGraphTripPlanner._build_planner_prompt({'request': request.model_dump()})
    assert '2500' in prompt and '4人' in prompt
    assert '故宫' in prompt and '长城' in prompt
    assert '天气日期不覆盖' in prompt


@pytest.mark.asyncio
async def test_extract_places_rejects_invented_names_and_preserves_sources(monkeypatch):
    class FakeLLM:
        async def astream_text(self, *args):
            yield '[{"index":0,"name":"故宫","category":"景点","description":"参观故宫","recommend":"建筑值得细看","avoid":"周末排队较久"},{"index":0,"name":"不存在餐厅","category":"美食"}]'
    monkeypatch.setattr(note_places, 'get_llm_service', lambda: FakeLLM())
    places, notices = await note_places.extract_note_places([{
        'description': '上午参观故宫', 'source_url': 'https://www.xiaohongshu.com/explore/test',
        'name': '北京三日游攻略', 'reason': '文化旅行', 'notes': ''}])
    assert [p['name'] for p in places] == ['故宫']
    assert places[0]['source_url'].endswith('/test')
    assert not notices
    assert places[0]['recommendation_summary'] == '建筑值得细看'
    assert places[0]['avoidance_summary'] == '周末排队较久'
    assert len('推荐：'+places[0]['recommendation_summary']+'避雷：'+places[0]['avoidance_summary']) <= 200


@pytest.mark.asyncio
async def test_exploration_extracts_landmarks_only(monkeypatch):
    class FakeLLM:
        async def astream_text(self, *args):
            yield '[{"index":0,"name":"东山口","category":"地标"},{"index":0,"name":"传统景区","category":"景点"}]'
    monkeypatch.setattr(note_places, 'get_llm_service', lambda: FakeLLM())
    places, notices = await note_places.extract_note_places([
        {'description': '探访东山口和传统景区', 'city': '广州'}], category='探索')
    assert [(p['name'], p['category']) for p in places] == [('东山口', '地标')]
    assert not notices


@pytest.mark.asyncio
async def test_local_place_insights_uses_post_content(monkeypatch):
    from app.api.routes import poi
    class Search:
        def search_place_notes(self, **kwargs):
            assert kwargs['city'] == '北京' and kwargs['name'] == '故宫'
            return [{'description': '故宫建筑值得细看，周末排队较久',
                     'source_url': 'https://www.xiaohongshu.com/explore/test',
                     'source_name': '小红书用户帖', 'name': '北京游记'}], []
    class Model:
        async def astream_text(self, system, content):
            assert '故宫建筑值得细看' in content
            yield '{"recommendation_summary":"建筑值得细看，适合安排半天慢慢参观","avoidance_summary":"周末排队较久，建议提前预约错峰出行"}'
    monkeypatch.setattr(poi, 'get_xiaohongshu_search_service', lambda: Search())
    monkeypatch.setattr(note_places, 'get_llm_service', lambda: Model())
    response = await poi.get_place_insights(poi.PlaceInsightsRequest(city='北京', name='故宫'))
    data = response['data']
    assert data['source_url'].endswith('/test')
    assert data['source_count'] == 1
    assert '周末排队' in data['avoidance_summary']


@pytest.mark.asyncio
async def test_summarize_place_aggregates_notes_into_two_sections(monkeypatch):
    class FakeLLM:
        async def astream_text(self, system, content):
            assert '150–200字' in system and '推荐菜、口味' in system
            assert '"category": "美食"' in content
            yield '```json\n{"recommendation_summary":"多篇笔记都提到适合慢逛拍照，咖啡出品稳定，建议工作日下午前往","avoidance_summary":"热门时段座位紧张需要排队，周边停车不便，建议公共交通出行"}\n```'
    monkeypatch.setattr(note_places, 'get_llm_service', lambda: FakeLLM())
    notes=[{'description': '咖啡店探店正文一'}, {'description': '咖啡店探店正文二'}]
    summary, notices = await note_places.summarize_place('某咖啡店', notes, category='美食')
    assert not notices
    assert '慢逛拍照' in summary['recommendation_summary']
    assert '排队' in summary['avoidance_summary']
    # Sparse notes are not padded to the target minimum.
    assert len(summary["recommendation_summary"] + summary["avoidance_summary"]) < 150



@pytest.mark.asyncio
async def test_summarize_place_without_notes_returns_none():
    summary, notices = await note_places.summarize_place('空地点', [])
    assert summary is None and not notices


def test_events_must_overlap_and_have_source_date():
    from app.services.note_places import event_overlaps
    event={'event_start':'2026-11-20','event_end':'2026-11-22','event_date_evidence':'2026年11月20日至22日'}
    content='音乐节于2026年11月20日至22日举行'
    assert event_overlaps(event,content,'2026-11-21','2026-11-23')
    assert not event_overlaps(event,content,'2026-12-01','2026-12-03')
    assert not event_overlaps(event,'旧帖未写举办日期','2026-11-21','2026-11-23')
    assert not event_overlaps(event,content,None,None)


def test_summary_length_cap_includes_labels_and_no_warning_placeholder():
    full = note_places.normalize_summary(("甲" * 20 + "。") * 10, ("乙" * 19 + "。") * 6)
    combined = "推荐：" + full["recommendation_summary"] + "避雷：" + full["avoidance_summary"]
    assert 150 <= len(combined) <= 200
    assert len(full["avoidance_summary"]) > 0

    only_recommendation = note_places.normalize_summary(("甲" * 15 + "。") * 13, "原文未提及。")
    assert only_recommendation["avoidance_summary"] == "原文未提及"
    assert len("推荐：" + only_recommendation["recommendation_summary"] + "未提及避雷") == 200


def test_summary_normalization_removes_stacked_labels():
    assert note_places.normalize_summary(
        "推荐：**推荐理由**：夜间可登塔看夜景",
        "**避雷提醒：**避雷:周末需要排队",
    ) == {
        "recommendation_summary": "夜间可登塔看夜景",
        "avoidance_summary": "周末需要排队",
    }
    assert note_places.normalize_summary("", "避雷：未提及避雷")["avoidance_summary"] == "原文未提及"


@pytest.mark.asyncio
async def test_closed_amap_places_are_excluded_from_both_card_sources(monkeypatch):
    from app.models.schemas import RecommendationRequest
    from app.services import discovery

    rows = [
        {'id': '1', 'name': '暂停馆（暂停营业）', 'typecode': '080300'},
        {'id': '2', 'name': '装修餐厅', 'typecode': '050000'},
        {'id': '3', 'name': '周一休息馆', 'typecode': '080300', 'biz_ext': {'opentime': '周一不营业'}},
        {'id': '4', 'name': '同名店（歇业）', 'typecode': '080300'},
        {'id': '5', 'name': '同名店', 'typecode': '080300'},
    ]

    class Amap:
        async def _request(self, path, **params):
            if path == 'place/detail':
                assert params['version'] == 'v5'
                assert '1' not in params['id'].split('|')
                return {'pois': [{'id': '2', 'business': {'opentime_today': '暂停营业'}}]}
            return {'pois': rows}

    monkeypatch.setattr(discovery, 'AmapRESTService', Amap)
    places, has_more = await discovery.amap_places(RecommendationRequest(city='杭州', category='探索'))
    assert has_more is False
    assert [place['name'] for place in places] == ['周一休息馆', '同名店']
    names = ['暂停馆', '装修餐厅', '周一休息馆', '同名店', '高德未收录地点']
    notes = [{'name': name, 'category': '景点'} for name in names]
    kept = await discovery.exclude_closed_note_places('杭州', notes)
    assert [place['name'] for place in kept] == ['周一休息馆', '同名店', '高德未收录地点']


@pytest.mark.asyncio
async def test_closed_branch_is_excluded_under_short_names_without_hiding_open_branches(monkeypatch):
    from app.services import discovery

    old = {'id': 'B0FFF00P40', 'name': '小绍兴(云南路老字号美食街店)(暂停营业)', 'address': '云南南路69-75号'}
    opened = {'id': 'B0MGSXN4VO', 'name': '小绍兴(山西南路店)', 'address': '山西南路'}

    class Amap:
        async def _request(self, path, **params):
            return {'pois': [opened, old]} if path == 'place/text' else {'pois': []}

    monkeypatch.setattr(discovery, 'AmapRESTService', Amap)
    names = ['小绍兴', '小绍兴云南南路店', '小绍兴（云南店）', '小绍兴（云南路老字号美食街店）',
             '小绍兴(山西南路店)', '山西南路小绍兴', '高德未收录地点']
    notes = [{'name': name, 'category': '美食'} for name in names]
    kept = await discovery.exclude_closed_note_places('上海', notes)
    assert [place['name'] for place in kept] == ['小绍兴(山西南路店)', '山西南路小绍兴', '高德未收录地点']


def test_fixed_dates_evening_and_late_arrival_change_schedule():
    from app.models.schemas import TripPlan

    request = TripRequest(
        city="上海", start_date="2026-12-10", end_date="2026-12-12", travel_days=3, arrival_time="21:45",
        transportation="公共交通", accommodation="自行安排",
        free_text_input="第二天最多安排两个地点，第二天晚上去外滩，尽量少走路",
        selected_places=[
            {"name": "外滩", "category": "探索"},
            {"name": "豫园", "category": "景点", "preferred_date": "2026-12-11"},
            {"name": "静安寺", "category": "景点", "preferred_date": "2026-12-11"},
            {"name": "浦东美术馆", "category": "景点", "preferred_date": "2026-12-10"},
        ],
    )
    initial = TripPlan(city=request.city, start_date=request.start_date, end_date=request.end_date,
                       days=[], overall_suggestions="")
    plan = LangGraphTripPlanner._apply_schedule_constraints(initial, request, [])
    assert not plan.days[0].attractions
    second_day = plan.days[1].attractions
    assert len(second_day) == 2 and second_day[-1].name == "外滩" and second_day[-1].start_time >= "18:00"
    assert any("最多 2 个地点" in rule for rule in plan.applied_requirements)
    assert [item.name for item in plan.unscheduled_places] == ["浦东美术馆", "静安寺"]


def test_previous_weather_choice_applies_while_new_place_stays_pending():
    from app.models.schemas import TripPlan, WeatherInfo

    request = TripRequest(
        city="上海", start_date="2026-12-10", end_date="2026-12-10", travel_days=1,
        transportation="公共交通", accommodation="自行安排",
        selected_places=[{"name": "外滩"}, {"name": "北外滩"}],
        weather_decisions={"外滩": "keep"},
    )
    forecast = WeatherInfo(date=request.start_date, day_weather="中雨", night_weather="中雨",
                           day_temp=12, night_temp=8)
    initial = TripPlan(city=request.city, start_date=request.start_date, end_date=request.end_date,
                       days=[], overall_suggestions="")
    plan = LangGraphTripPlanner._apply_schedule_constraints(initial, request, [forecast])
    assert [place.name for place in plan.days[0].attractions] == ["外滩"]
    assert [conflict.name for conflict in plan.weather_conflicts] == ["北外滩"]
    assert plan.weather_decisions == {"外滩": "keep"}


@pytest.mark.asyncio
async def test_shanghai_light_rain_with_two_hotels_balances_regions_and_reserves_meals(monkeypatch):
    import asyncio
    import json
    from app.graph import trip_planner_graph
    from app.models.schemas import MapLeg
    from app.services import travel_timing

    class WeatherService:
        async def weather_text(self, _city):
            await asyncio.sleep(0.05)
            return json.dumps({"forecasts": [
                {"date": day, "dayweather": text, "nightweather": text, "daytemp": "12", "nighttemp": "8"}
                for day, text in zip(dates, ["阴", "小雨", "小雨"])
            ]})

    class RouteService:
        async def plan_map_leg(self, leg):
            await asyncio.sleep(0.05)
            duration = travel_timing.estimate_minutes(leg.origin, leg.destination, leg.mode)
            return MapLeg(duration=duration * 60, distance=0, paths=[])

    def place(name, longitude, latitude):
        return {"name": name, "city": "上海", "address": name,
                "location": {"longitude": longitude, "latitude": latitude}}

    dates = ["2026-12-11", "2026-12-12", "2026-12-13"]
    cards = [
        {**place(name, lon, lat), "visit_duration": duration}
        for name, lon, lat, duration in [
            ("美洲古代文明图文展", 121.345, 31.193, 95), ("武康大楼", 121.435, 31.208, 60),
            ("苏州河", 121.423, 31.226, 80), ("南京路步行街", 121.474, 31.239, 105),
            ("陆家嘴", 121.508, 31.240, 110), ("东方明珠", 121.498, 31.239, 125),
            ("外滩", 121.489, 31.240, 90), ("浦东美术馆", 121.493, 31.237, 125),
        ]
    ]
    request = TripRequest(
        city="上海", start_date=dates[0], end_date=dates[-1], travel_days=3,
        accommodation="自行安排", transportation="公共交通",
        daily_hours={"start": "10:30", "end": "20:30"}, selected_places=cards,
        hotel_plan={"mode": "nightly", "nights": {
            dates[0]: place("虹桥酒店", 121.329, 31.198),
            dates[1]: place("陆家嘴酒店", 121.505, 31.240),
        }},
    )
    monkeypatch.setattr(trip_planner_graph, "get_cached_selection", lambda cards, *_: cards)
    monkeypatch.setattr(travel_timing, "AmapRESTService", RouteService)
    planner = LangGraphTripPlanner(amap_service=WeatherService(), llm_service=object(), xiaohongshu_service=object())
    async with asyncio.timeout(4):
        plan = await planner.plan_trip(request)

    from app.services.selected_itinerary import apply_weather_decisions
    assert plan.weather_conflicts
    assert all(set(row.dates) <= set(dates[1:]) for row in plan.weather_conflicts)
    plan = apply_weather_decisions(plan, {row.name: "keep" for row in plan.weather_conflicts}, [])
    from app.services.selected_itinerary import refresh_plan_timing
    plan = await refresh_plan_timing(plan)
    assert sorted(len(day.attractions) for day in plan.days) == [2, 3, 3]
    assert "美洲古代文明图文展" in {item.name for item in plan.days[0].attractions}
    assert "陆家嘴" not in {item.name for item in plan.days[0].attractions}
    assert not plan.unscheduled_places and not plan.weather_conflicts
    for day in plan.days:
        assert {meal.type for meal in day.meals if meal.placeholder} == {"lunch", "dinner"}
        timeline = sorted([*day.attractions, *day.meals], key=lambda stop: stop.start_time)
        for stop, after in zip(timeline, timeline[1:]):
            assert travel_timing.minutes(stop.start_time) + stop.visit_duration <= travel_timing.minutes(after.start_time)
        assert travel_timing.minutes(timeline[-1].start_time) + timeline[-1].visit_duration <= travel_timing.minutes(day.schedule_end)
    assert not any(row.name in {"午餐时间", "晚餐时间"} for row in plan.priced_selection)
