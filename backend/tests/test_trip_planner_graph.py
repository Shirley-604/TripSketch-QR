from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from pydantic import ValidationError

from app.graph.trip_planner_graph import LangGraphTripPlanner
from app.models.schemas import TripRequest


def make_request() -> TripRequest:
    return TripRequest(
        city="杭州",
        start_date="2026-08-01",
        end_date="2026-08-02",
        travel_days=2,
        travel_companions="朋友旅行",
        itinerary_pace="轻松一些",
        budget_level="适中",
        transportation="公共交通",
        accommodation="经济型",
        preferences=["人文", "美食"],
        free_text_input="",
    )


def valid_plan_json() -> str:
    return json.dumps(
        {
            "city": "杭州",
            "start_date": "2026-08-01",
            "end_date": "2026-08-02",
            "days": [
                {
                    "date": f"2026-08-0{index + 1}",
                    "day_index": index,
                    "description": f"第{index + 1}天",
                    "transportation": "公共交通",
                    "accommodation": "经济型",
                    "attractions": [
                        {
                            "name": "西湖",
                            "address": "杭州市西湖区",
                            "location": {
                                "longitude": 120.15,
                                "latitude": 30.25,
                            },
                            "visit_duration": 120,
                            "description": "湖滨游览",
                            "category": "自然",
                            "ticket_price": 0,
                        }
                    ],
                    "meals": [
                        {
                            "type": meal,
                            "name": label,
                            "description": label,
                            "estimated_cost": 30,
                        }
                        for meal, label in (
                            ("breakfast", "早餐"),
                            ("lunch", "午餐"),
                            ("dinner", "晚餐"),
                        )
                    ],
                }
                for index in range(2)
            ],
            "weather_info": [],
            "overall_suggestions": "提前预约。",
            "budget": {
                "total_attractions": 0,
                "total_hotels": 400,
                "total_meals": 180,
                "total_transportation": 100,
                "total": 680,
            },
        },
        ensure_ascii=False,
    )


class FakeAmap:
    def __init__(self, delay: float = 0.06) -> None:
        self.delay = delay
        self.active = 0
        self.max_active = 0

    async def _call(self, label: str) -> str:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(self.delay)
        self.active -= 1
        return f"{label} result"

    async def search_text(self, keywords: str, city: str) -> str:
        return await self._call(f"{city} {keywords}")

    async def weather_text(self, city: str) -> str:
        return await self._call(f"{city} weather")


class FakeXiaohongshu:
    def search_notes(self, **_: Any):
        time.sleep(0.06)
        return (
            [
                {
                    "name": "杭州两日游",
                    "source_name": "小红书 · tester",
                    "source_url": "https://example.com/note",
                    "description": "避开中午高峰。",
                    "source_type": "xiaohongshu",
                }
            ],
            [],
        )


class FakeLLM:
    def __init__(self, responses: list[str] | None = None) -> None:
        self.responses = responses or [valid_plan_json()]
        self.calls = 0

    async def astream_text(self, system_prompt: str, user_prompt: str):
        response = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        midpoint = len(response) // 2
        yield response[:midpoint]
        yield response[midpoint:]


@pytest.mark.asyncio
async def test_context_nodes_run_concurrently_and_join_once():
    amap = FakeAmap()
    planner = LangGraphTripPlanner(
        amap_service=amap,
        xiaohongshu_service=FakeXiaohongshu(),
        llm_service=FakeLLM(),
    )

    started = time.perf_counter()
    result = await planner.graph.ainvoke(planner._initial_state(make_request()))
    elapsed = time.perf_counter() - started

    assert set(result["completed_steps"]) == {
        "attractions",
        "xiaohongshu",
        "weather",
        "hotels",
    }
    assert amap.max_active == 3
    assert elapsed < 0.18
    assert result["trip_plan"]["city"] == "杭州"
    assert len(result["trip_plan"]["reference_sources"]) == 1


@pytest.mark.asyncio
async def test_stream_preserves_frontend_event_protocol():
    planner = LangGraphTripPlanner(
        amap_service=FakeAmap(delay=0.01),
        xiaohongshu_service=FakeXiaohongshu(),
        llm_service=FakeLLM(),
    )

    events = [event async for event in planner.stream_trip(make_request())]
    progress = [
        event["progress"] for event in events if event["type"] == "progress"
    ]

    assert progress == sorted(progress)
    assert any(event["type"] == "chunk" for event in events)
    assert events[-1]["type"] == "result"
    assert events[-1]["data"]["city"] == "杭州"


@pytest.mark.asyncio
async def test_invalid_json_enters_repair_branch():
    llm = FakeLLM(["not-json", valid_plan_json()])
    planner = LangGraphTripPlanner(
        amap_service=FakeAmap(delay=0.01),
        xiaohongshu_service=FakeXiaohongshu(),
        llm_service=llm,
    )

    result = await planner.graph.ainvoke(planner._initial_state(make_request()))

    assert llm.calls == 2
    assert result["trip_plan"]["city"] == "杭州"
    assert any("首次结构化校验失败" in error for error in result["errors"])


@pytest.mark.parametrize(
    ("arrival_time", "departure_time", "travel_days", "valid"),
    [
        (None, None, 1, True),
        ("15:30", None, 1, True),
        (None, "09:15", 1, True),
        ("15:30", "09:15", 2, True),
        ("09:15", "15:30", 1, True),
        ("15:30", "09:15", 1, False),
        ("15:30", "15:30", 1, False),
        ("24:00", None, 1, False),
    ],
)
def test_optional_travel_time_validation(arrival_time, departure_time, travel_days, valid):
    payload = make_request().model_dump()
    payload.update(arrival_time=arrival_time, departure_time=departure_time, travel_days=travel_days)
    if not valid:
        with pytest.raises(ValidationError):
            TripRequest.model_validate(payload)
        return
    request = TripRequest.model_validate(payload)
    assert (request.arrival_time, request.departure_time) == (arrival_time, departure_time)


@pytest.mark.asyncio
async def test_travel_times_reach_planner_and_result():
    class RecordingLLM(FakeLLM):
        async def astream_text(self, system_prompt, user_prompt):
            self.prompt = user_prompt
            async for chunk in super().astream_text(system_prompt, user_prompt):
                yield chunk

    llm = RecordingLLM()
    planner = LangGraphTripPlanner(
        amap_service=FakeAmap(delay=0),
        xiaohongshu_service=FakeXiaohongshu(),
        llm_service=llm,
    )
    request = make_request().model_copy(update={"arrival_time": "15:30", "departure_time": "09:15"})

    result = await planner.plan_trip(request)

    assert "2026-08-01 15:30 抵达" in llm.prompt
    assert "2026-08-02 09:15 离开" in llm.prompt
    assert result.arrival_time == "15:30"
    assert result.departure_time == "09:15"
    fallback = planner._create_fallback_plan(request, [])
    assert all(not day.attractions and not day.meals for day in fallback.days)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_model_output", [False, True])
async def test_other_cities_use_the_selected_cards_fast_path(invalid_model_output):
    generated = json.loads(valid_plan_json())
    # Reproduce a model that returns two days, repeats the first selected
    # location, adds unselected restaurants and forgets the rest of the cards.
    generated["days"][0]["attractions"] *= 2
    response = "invalid JSON" if invalid_model_output else json.dumps(generated)
    planner = LangGraphTripPlanner(
        amap_service=FakeAmap(delay=0),
        xiaohongshu_service=FakeXiaohongshu(),
        llm_service=FakeLLM([response]),
    )
    request = make_request().model_copy(update={
        "end_date": "2026-08-03",
        "travel_days": 3,
        "itinerary_pace": "紧凑一些",
        "free_text_input": "每天最多安排一个地点，尽量少走路",
        "selected_places": [
            {"name": "西湖", "category": "景点"},
            {"name": "  西湖  ", "category": "景点"},
            {"name": "灵隐寺", "category": "景点"},
            {"name": "楼外楼", "category": "美食"},
            {"name": "不去的地点", "category": "景点"},
        ],
        "excluded_places": ["不去的地点"],
    })

    result = await planner.plan_trip(request)

    assert [day.date for day in result.days] == ["2026-08-01", "2026-08-02", "2026-08-03"]
    daily_names = [[item.name for item in day.attractions] + [meal.name for meal in day.meals if not meal.placeholder]
                   for day in result.days]
    assert all(len(names) == 1 for names in daily_names)
    assert sorted(item for names in daily_names for item in names) == sorted(["西湖", "灵隐寺", "楼外楼"])
    assert [meal.name for day in result.days for meal in day.meals if not meal.placeholder] == ["楼外楼"]
    assert planner.llm.calls == 0
    assert result.unscheduled_places == []


def test_selected_cards_respect_dates_weather_and_departure_time():
    from app.models.schemas import TripPlan
    from app.services.selected_itinerary import apply_card_selection

    request = make_request().model_copy(update={
        "departure_time": "10:00",
        "selected_places": [
            {"name": "西湖", "category": "景点"},
            {"name": "杭州博物馆", "category": "景点"},
            {
                "name": "室内音乐节", "category": "活动",
                "event_start": "2026-08-02", "event_end": "2026-08-02",
            },
            {
                "name": "过期音乐节", "category": "活动",
                "event_start": "2026-07-01", "event_end": "2026-07-01",
            },
        ],
    })
    plan = apply_card_selection(TripPlan.model_validate_json(valid_plan_json()), request, {"2026-08-01"})

    assert [item.name for item in plan.days[0].attractions] == ["杭州博物馆"]
    assert not plan.days[1].attractions
    assert [(item.name, item.dates) for item in plan.weather_conflicts] == [("西湖", ["2026-08-01"])]
    assert {item.name: item.reason for item in plan.unscheduled_places} == {
        "室内音乐节": "第 2 天约剩 0 分钟，该地点约需 90 分钟，另需转场",
        "过期音乐节": "活动日期与旅行日期不重合或尚未确认",
    }


@pytest.mark.asyncio
async def test_shanghai_cached_selection_does_not_wait_for_live_context_or_model(monkeypatch):
    cards = [
        {"id": 1, "name": "外滩", "category": "景点", "insight_url": "https://www.xiaohongshu.com/example"},
        {"id": 2, "name": "豫园", "category": "景点"},
        {"id": 3, "name": "博物馆", "category": "景点"},
        {"id": 4, "name": "小笼馆", "category": "美食"},
        {"id": 5, "name": "过期展览", "category": "活动", "event_start": "2026-01-01", "event_end": "2026-01-02"},
    ]
    from app.services import shanghai_snapshot

    def load_snapshot():
        # 小笼馆模拟用户额外搜索并选中的地点，快照里只有其他卡片。
        return {category: [card.copy() for card in cards if card["category"] == category and card["id"] != 4]
                for category in ("美食", "活动", "景点", "地标")}, None

    monkeypatch.setattr(shanghai_snapshot, "_load", load_snapshot)

    class OfflineServices:
        weather_calls = 0

        async def weather_text(self, _city):
            self.weather_calls += 1
            await asyncio.sleep(10)

        def __getattr__(self, name):
            raise AssertionError(f"Cached trip unexpectedly invoked {name}")

    services = OfflineServices()
    planner = LangGraphTripPlanner(amap_service=services, xiaohongshu_service=services, llm_service=services)
    monkeypatch.setattr(planner, "SELECTED_WEATHER_TIMEOUT", 0.02)
    request = make_request().model_copy(update={
        "city": "上海", "end_date": "2026-08-03", "travel_days": 3,
        "accommodation": "自行安排，不需要推荐酒店",
        "arrival_time": "15:30", "departure_time": "09:00",
        "selected_places": cards,
        "excluded_places": ["博物馆"],
    })

    async with asyncio.timeout(0.5):
        events = [event async for event in planner.stream_trip(request)]
        plan = await planner.plan_trip(request)

    assert events[-1]["type"] == "result"
    assert services.weather_calls == 2
    assert events[-1]["data"] == plan.model_dump()
    assert [place.name for place in plan.map_selection] == ["外滩", "豫园", "小笼馆", "过期展览"]
    assert {item.name for day in plan.days for item in [*day.attractions, *day.meals]
            if not getattr(item, "placeholder", False)} == {"外滩", "豫园", "小笼馆"}
    assert not plan.days[2].attractions and not plan.days[2].meals
    assert plan.arrival_time == "15:30" and plan.departure_time == "09:00"
    assert plan.reference_sources[0].title == "外滩"
    assert plan.weather_info == []
    assert "暂无可用预报" in plan.days[0].weather_advice


@pytest.mark.asyncio
async def test_shanghai_cached_selection_extracts_only_complex_custom_requirements(monkeypatch):
    from app.graph import trip_planner_graph

    cards = [{"id": 1, "name": "外滩", "category": "景点", "insight_url": "https://www.xiaohongshu.com/example"}]
    monkeypatch.setattr(trip_planner_graph, "get_cached_selection", lambda *_: cards)
    llm = FakeLLM([json.dumps({"days": [{"day": 1, "start_after": "10:30"}]})])
    planner = LangGraphTripPlanner(amap_service=FakeAmap(delay=0), xiaohongshu_service=object(), llm_service=llm)
    request = make_request().model_copy(update={
        "city": "上海", "accommodation": "自行安排，不需要推荐酒店", "free_text_input": "需要无障碍路线",
        "selected_places": cards,
    })

    plan = await planner.plan_trip(request)

    assert llm.calls == 1
    assert plan.days[0].schedule_start == "10:30"
    assert plan.city == "上海"
    assert plan.reference_sources[0].title == "外滩"


def test_shanghai_selection_uses_local_cards_when_model_returns_another_city():
    from app.models.schemas import TripPlan

    request = make_request().model_copy(update={
        "city": "上海市",
        "selected_places": [
            {"name": "外滩", "city": "上海", "address": "上海市黄浦区"},
            {"name": "颐和园", "city": "北京"},
        ],
    })
    state = {"request": request.model_dump()}
    planner = LangGraphTripPlanner(amap_service=FakeAmap(delay=0), xiaohongshu_service=object(), llm_service=FakeLLM())
    model_result = TripPlan.model_validate_json(valid_plan_json())
    model_result.city = "北京"
    model_result.overall_suggestions = "去天坛"
    parsed = planner._parse_trip_plan(model_result.model_dump_json(), state)
    result = planner._apply_schedule_constraints(parsed, request, [])

    assert result.city == "上海市"
    assert [item.name for day in result.days for item in day.attractions] == ["外滩"]
    assert [item.name for item in result.map_selection] == ["外滩"]
    assert "天坛" not in result.overall_suggestions
