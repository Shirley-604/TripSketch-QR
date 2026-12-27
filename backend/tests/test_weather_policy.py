import json
import httpx
import pytest
from app.models.schemas import WeatherInfo, TripPlan
from app.services.weather_policy import policies, apply_weather
from app.services.amap_service import AmapService
from test_trip_planner_graph import make_request, valid_plan_json, FakeAmap, FakeXiaohongshu, FakeLLM


def test_light_rain_keeps_outdoor_visits_and_discourages_cycling():
    request = make_request()
    plan = TripPlan.model_validate_json(valid_plan_json())
    plan.days[0].transportation = '自行车、电动车'
    indoor = plan.days[0].attractions[0].model_copy(update={'name': '浙江省博物馆', 'category': '博物馆'})
    plan.days[0].attractions.append(indoor)
    forecast = WeatherInfo(date=request.start_date, day_weather='小雨', night_weather='雷雨', day_temp=25, night_temp=20)
    result = apply_weather(plan, request, [forecast])
    assert [a.name for a in result.days[0].attractions] == ['西湖', '浙江省博物馆']
    assert policies(request, [forecast])[0]['prefer_indoor']
    assert '备伞' in result.days[0].weather_advice
    assert '自行车' not in result.days[0].transportation
    assert '地铁' in result.days[0].transportation
    assert '强对流' in result.days[0].weather_advice
    assert '暂无可用预报' in result.days[1].weather_advice
    assert len(result.weather_info) == 1


@pytest.mark.parametrize('weather,temp,wind,expected', [('晴',36,'1-3','11—16'), ('晴',-2,'1-3','防寒'), ('晴',20,'6-7','强风'), ('雾',20,'1-3','低能见度')])
def test_other_hazards(weather, temp, wind, expected):
    request = make_request()
    forecast = WeatherInfo(date=request.start_date, day_weather=weather, day_temp=temp, night_temp=10, wind_power=wind)
    rule = policies(request, [forecast])[0]
    assert rule['avoid_cycling']
    assert expected in ' '.join(rule['advice'])


def test_unknown_forecast_never_invents_weather():
    request = make_request()
    plan = TripPlan.model_validate_json(valid_plan_json())
    invented = WeatherInfo(date='2020-01-01', day_weather='雨')
    result = apply_weather(plan, request, [invented])
    assert result.weather_info == []
    assert result.days[0].attractions
    assert result.days[0].transportation == request.transportation
    assert '暂无可用预报' in result.days[0].weather_advice


@pytest.mark.asyncio
async def test_rest_api_errors_hide_key(monkeypatch):
    from app.services import amap_service
    monkeypatch.setattr('app.config.settings.amap_api_key', 'secret')
    monkeypatch.setattr('app.config.settings.amap_transport', 'rest')
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, *args, **kwargs):
            raise httpx.ConnectError('https://example.com?key=secret')
    monkeypatch.setattr(amap_service.httpx, 'AsyncClient', lambda **kw: Client())
    with pytest.raises(ValueError, match='网络连接失败') as exc:
        await AmapService().weather_text('杭州')
    assert 'secret' not in str(exc.value)


@pytest.mark.asyncio
async def test_stream_and_regular_plan_both_apply_weather():
    from app.graph.trip_planner_graph import LangGraphTripPlanner
    class RainAmap(FakeAmap):
        async def weather_text(self, city):
            return json.dumps({'forecasts': [{'casts': [{'date': '2026-08-01', 'dayweather': '中雨', 'nightweather': '中雨', 'daytemp': '25', 'nighttemp': '20'}]}]})
    planner = LangGraphTripPlanner(amap_service=RainAmap(), xiaohongshu_service=FakeXiaohongshu(), llm_service=FakeLLM())
    result = await planner.plan_trip(make_request())
    assert result.weather_info[0].day_weather == '中雨'
    assert not result.days[0].attractions  # 模拟模型无视天气安排西湖，最终规则仍移除。
    events = [e async for e in planner.stream_trip(make_request())]
    final = next(e['data'] for e in events if e['type'] == 'result')
    assert not final['days'][0]['attractions']
    assert '地铁' in final['days'][0]['transportation']
    assert '雨' in final['weather_info'][0]['day_weather']


@pytest.mark.parametrize('weather,temp,wind', [('雷阵雨',20,'1-3'), ('晴',20,'6-7'), ('晴',-2,'1-3'), ('霾',20,'1-3')])
def test_hazard_asks_user_about_travel_in_overall_suggestions(weather,temp,wind):
    plan=TripPlan.model_validate_json(valid_plan_json())
    forecast=WeatherInfo(date='2026-08-01',day_weather=weather,night_weather=weather,day_temp=temp,night_temp=temp,wind_power=wind)
    result=apply_weather(plan,make_request(),[forecast])
    assert '2026-08-01' in result.overall_suggestions
    assert '请确认是否仍要出行' in result.overall_suggestions


@pytest.mark.parametrize("rain", ["小雨", "中雨"])
def test_shanghai_selection_keeps_library_on_rainy_day(rain):
    from app.graph.trip_planner_graph import LangGraphTripPlanner

    request = make_request().model_copy(update={
        "city": "上海市",
        "selected_places": [
            {"name": "徐家汇书院", "category": "景点"},
            {"name": "外滩", "category": "景点"},
            {"name": "三生釜饭", "category": "美食"},
        ],
    })
    plan = LangGraphTripPlanner._create_fallback_plan(request, [])
    forecasts = [
        WeatherInfo(date=day.date, day_weather=rain, night_weather=rain, day_temp=14, night_temp=10)
        for day in plan.days
    ]

    result = LangGraphTripPlanner._apply_schedule_constraints(plan, request, forecasts)

    assert [item.name for day in result.days for item in day.attractions] == ["徐家汇书院"]
    assert [item.name for day in result.days for item in day.meals if not item.placeholder] == ["三生釜饭"]
    assert not result.unscheduled_places
    assert [item.name for item in result.weather_conflicts] == ["外滩"]
    assert rain in result.weather_conflicts[0].reason

    from app.services.selected_itinerary import apply_weather_decisions
    kept = apply_weather_decisions(result.model_copy(deep=True), {"外滩": "keep"}, [])
    assert sorted(item.name for day in kept.days for item in day.attractions) == ["外滩", "徐家汇书院"]
    assert not kept.weather_conflicts
    assert any("外滩已按你的选择保留" in day.weather_advice for day in kept.days)

    excluded = apply_weather_decisions(result, {"外滩": "exclude"}, [])
    assert [item.name for item in excluded.unscheduled_places] == ["外滩"]
    assert all(item.name != "外滩" for item in excluded.map_selection)


def test_weather_confirmation_for_existing_plan_requires_each_choice(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.routes import trip

    plan = TripPlan.model_validate_json(valid_plan_json())
    plan.city = "上海"
    for day in plan.days:
        day.attractions = []
    plan = TripPlan.model_validate({
        **plan.model_dump(),
        "unscheduled_places": [
            {"name": "外滩", "reason": "当天的天气条件不适合该地点"},
            {"name": "徐家汇书院", "reason": "当天的天气条件不适合该地点"},
        ],
    })
    monkeypatch.setattr(trip, "get_snapshot", lambda *_: {
        "categories": {"景点": [{"name": "外滩"}, {"name": "徐家汇书院"}]},
    })
    app = FastAPI()
    app.include_router(trip.router)
    client = TestClient(app)
    payload = {"plan": plan.model_dump(mode="json"), "decisions": {"外滩": "exclude"}}

    assert client.post("/trip/weather-decisions", json=payload).status_code == 422
    payload["decisions"]["徐家汇书院"] = "keep"
    response = client.post("/trip/weather-decisions", json=payload)

    assert response.status_code == 200
    result = response.json()
    assert [a["name"] for day in result["days"] for a in day["attractions"]] == ["徐家汇书院"]
    assert result["unscheduled_places"] == [{"name": "外滩", "reason": "已按你的选择因天气排除", "visit_duration": None}]
