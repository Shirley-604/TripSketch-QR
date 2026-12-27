"""动态重规划服务与路由测试。"""

import json

import pytest

from app.models.schemas import ReplanRequest
from app.services.replan_service import replan


def _attraction(day: int, index: int, duration: int = 120) -> dict:
    return {
        "name": f"D{day}A{index}",
        "address": f"地址{day}{index}",
        "location": {"longitude": 116.39 + 0.01 * index, "latitude": 39.90 + 0.01 * index},
        "visit_duration": duration,
        "description": f"描述{day}{index}",
        "category": "景点",
        "rating": 4.5,
        "photos": [],
        "ticket_price": 10,
        "place_uid": f"uid{day}{index}",
    }


def _day(day: int, date: str, attractions: list[dict]) -> dict:
    return {
        "date": date,
        "day_index": day - 1,
        "description": f"第{day}天",
        "transportation": "公共交通",
        "weather_advice": "",
        "accommodation": "酒店",
        "attractions": attractions,
        "meals": [],
        "hotel": None,
    }


def make_plan() -> dict:
    return {
        "city": "北京",
        "start_date": "2026-12-01",
        "end_date": "2026-12-02",
        "days": [
            _day(1, "2026-12-01", [_attraction(1, 1), _attraction(1, 2)]),
            _day(2, "2026-12-02", [_attraction(2, 1), _attraction(2, 2, 300)]),
        ],
        "weather_info": [],
        "overall_suggestions": "总体建议",
        "budget_notes": "",
        "reference_sources": [],
    }


def _llm_output(names: list[str], date: str = "2026-12-02") -> dict:
    return {
        "days": [
            {
                "date": date,
                "attractions": [{"name": n} for n in names],
                "meals": [],
                "description": "重排",
            }
        ],
        "dropped": [],
        "overall_suggestions": "重规划提示",
    }


class FakeLLM:
    def __init__(self, output: dict | None = None, raises: bool = False) -> None:
        self.output = output or _llm_output(["D2A1", "D2A2"])
        self.raises = raises
        self.prompts: list[str] = []

    async def astream_text(self, system: str, user: str):
        self.prompts.append(user)
        if self.raises:
            raise RuntimeError("llm unavailable")
        yield json.dumps(self.output, ensure_ascii=False)


def _request(**overrides) -> ReplanRequest:
    payload = {
        "plan": make_plan(),
        "constraints": {"itinerary_pace": "轻松一些", "transportation": "公共交通"},
        "anchor_date": "2026-12-02",
        "anchor_time": "09:00",
        "place_actions": [],
        "new_places": [],
    }
    payload.update(overrides)
    return ReplanRequest(**payload)


@pytest.mark.asyncio
async def test_frozen_day_remains_unchanged():
    plan, notices = await replan(_request(), llm=FakeLLM())
    day1, day2 = plan.days
    # 锚点之前的整天冻结：名称、顺序、字段全部保留并标记已去。
    assert [a.name for a in day1.attractions] == ["D1A1", "D1A2"]
    assert day1.attractions[0].address == "地址11"
    assert all(a.status == "visited" for a in day1.attractions)
    # 重排只发生在锚点当天，且不会出现已去地点。
    assert [a.name for a in day2.attractions] == ["D2A1", "D2A2"]
    assert not any("只读" in n for n in notices)


@pytest.mark.asyncio
async def test_late_anchor_time_shrinks_today_budget():
    # 20:00 锚点，剩余时间不足，两个候选都无法安排，进入提示。
    plan, notices = await replan(
        _request(anchor_time="20:00"), llm=FakeLLM(_llm_output(["D2A1", "D2A2"]))
    )
    assert plan.days[1].attractions == []
    assert not notices
    assert {item.name for item in plan.unscheduled_places} == {"D2A1", "D2A2"}
    assert all("60 分钟" in item.reason for item in plan.unscheduled_places)


@pytest.mark.asyncio
async def test_skipped_remove_excludes_place():
    actions = [
        {
            "place_uid": "uid21",
            "name": "D2A1",
            "status": "skipped",
            "skipped_action": "remove",
        }
    ]
    plan, _ = await replan(
        _request(place_actions=actions), llm=FakeLLM(_llm_output(["D2A2"]))
    )
    names = [a.name for a in plan.days[1].attractions]
    assert names == ["D2A2"]


@pytest.mark.asyncio
async def test_skipped_reschedule_keeps_place():
    actions = [
        {
            "place_uid": "uid21",
            "name": "D2A1",
            "status": "skipped",
            "skipped_action": "reschedule",
        }
    ]
    plan, _ = await replan(
        _request(place_actions=actions),
        llm=FakeLLM(_llm_output(["D2A1", "D2A2"])),
    )
    assert [a.name for a in plan.days[1].attractions] == ["D2A1", "D2A2"]


@pytest.mark.asyncio
async def test_new_place_is_arranged():
    new_place = {
        "name": "新开美术馆",
        "category": "展馆",
        "visit_duration": 60,
        "description": "新馆",
        "location": {"longitude": 116.4, "latitude": 39.9},
    }
    plan, _ = await replan(
        _request(new_places=[new_place]),
        llm=FakeLLM(_llm_output(["D2A1", "D2A2", "新开美术馆"])),
    )
    names = [a.name for a in plan.days[1].attractions]
    assert "新开美术馆" in names


@pytest.mark.asyncio
async def test_llm_tampering_frozen_place_is_blocked():
    # 模型试图把只读的 D1A1 放进当天，应被拦截。
    output = _llm_output(["D1A1", "D2A1", "D2A2"])
    plan, notices = await replan(_request(), llm=FakeLLM(output))
    names = [a.name for a in plan.days[1].attractions]
    assert "D1A1" not in names
    assert not any("只读" in n for n in notices)


@pytest.mark.asyncio
async def test_broken_llm_uses_greedy_fallback():
    plan, notices = await replan(_request(), llm=FakeLLM(raises=True))
    # 兜底仍返回可用计划，候选按原顺序保留。
    assert [a.name for a in plan.days[1].attractions] == ["D2A1", "D2A2"]
    assert not notices


@pytest.mark.asyncio
async def test_no_candidates_keeps_original():
    actions = [
        {"place_uid": "uid21", "name": "D2A1", "status": "skipped",
         "skipped_action": "remove"},
        {"place_uid": "uid22", "name": "D2A2", "status": "skipped",
         "skipped_action": "remove"},
    ]
    plan, notices = await replan(_request(place_actions=actions), llm=FakeLLM())
    assert plan.days[1].attractions == []
    assert any("保持不变" in n for n in notices)


@pytest.mark.asyncio
async def test_replan_keeps_visited_meal_and_moves_or_removes_skipped_meals():
    plan = make_plan()
    plan["days"][0]["meals"] = [
        {"type": "breakfast", "name": "已经吃过"},
        {"type": "lunch", "name": "改期的餐厅"},
        {"type": "dinner", "name": "取消的餐厅"},
    ]
    request = _request(
        plan=plan,
        anchor_date="2026-12-01",
        place_actions=[
            {"place_uid": "m0-0", "name": "已经吃过", "status": "visited"},
            {"place_uid": "m0-1", "name": "改期的餐厅", "status": "skipped", "skipped_action": "reschedule"},
            {"place_uid": "m0-2", "name": "取消的餐厅", "status": "skipped", "skipped_action": "remove"},
        ],
    )
    output = _llm_output([])
    output["days"][0]["meals"] = [{"name": "改期的餐厅"}]

    revised, _ = await replan(request, llm=FakeLLM(output))

    assert [meal.name for meal in revised.days[0].meals if not meal.placeholder] == ["已经吃过"]
    assert [meal.name for meal in revised.days[1].meals if not meal.placeholder] == ["改期的餐厅"]
    assert revised.days[1].meals[0].type == "lunch"
    assert revised.days[1].meals[0].place_uid == "m0-1"


@pytest.mark.asyncio
async def test_shanghai_replan_excludes_foreign_places_and_model_text():
    original = make_plan()
    original.update(
        city="上海市",
        overall_suggestions="先去天坛，再去故宫",
        budget_notes="“颐和园”未安排：转场时间不足",
        map_selection=[{"name": "外滩"}, {"name": "颐和园"}, {"name": "外地展馆"}],
    )
    shanghai = dict(_attraction(2, 1), name="外滩", address="上海市黄浦区",
                    location={"longitude": 121.49, "latitude": 31.24})
    beijing = dict(_attraction(2, 2), name="外地展馆", address="", location={
        "longitude": 116.4, "latitude": 39.9,
    })
    original["days"][1]["attractions"] = [shanghai, beijing]
    original["days"][1]["meals"] = [{"type": "dinner", "name": "天坛附近京味简餐"}]
    output = _llm_output(["外滩", "外地展馆", "天坛"])
    output["dropped"] = [{"name": "颐和园", "reason": "故宫到北海公园转场耗时"}]
    output["overall_suggestions"] = "晚餐去北京"
    llm = FakeLLM(output)

    revised, notices = await replan(_request(
        plan=original,
        new_places=[{"name": "新地点", "city": "北京市", "source_url": "https://example.com"}],
    ), llm=llm)

    assert "目的地城市：上海市" in llm.prompts[0]
    assert "外地展馆" not in llm.prompts[0]
    assert [place.name for place in revised.days[1].attractions] == ["外滩"]
    assert all(meal.placeholder for meal in revised.days[1].meals)
    assert [place.name for place in revised.map_selection] == ["外滩"]
    assert revised.overall_suggestions == revised.budget_notes == ""
    assert notices == ["已移除 3 个与目的地不符的待安排地点。"]
    assert [place.name for place in revised.days[0].attractions] == ["D1A1", "D1A2"]


@pytest.mark.asyncio
async def test_shanghai_replan_rejects_foreign_reason_for_local_candidate():
    original = make_plan()
    original["city"] = "上海"
    original["days"][1]["attractions"] = [
        dict(_attraction(2, 1), name="北外滩", address="上海市虹口区",
             location={"longitude": 121.49, "latitude": 31.25}),
    ]
    output = _llm_output([])
    output["dropped"] = [{"name": "北外滩", "reason": "天坛至故宫的转场时间不足"}]
    revised, notices = await replan(_request(plan=original), llm=FakeLLM(output))
    assert any(place.name == "北外滩" for place in revised.days[-1].attractions)
    assert not revised.unscheduled_places and not notices


@pytest.mark.asyncio
async def test_replan_fits_omitted_and_previously_unscheduled_cards():
    original = make_plan()
    original["daily_hours"] = {"start": "09:00", "end": "15:00"}
    original["days"][1]["attractions"][1]["visit_duration"] = 45
    original["unscheduled_places"] = [{"name": "旧展馆", "reason": "模型未安排"}]
    original["map_selection"] = [{"name": "旧展馆", "stop": {
        **_attraction(3, 2, 40), "name": "旧展馆", "opening_hours": "10:00–14:30",
    }}]
    original["price_catalog"] = [{"name": "旧展馆", "people": 2}]
    model = _llm_output(["D2A1"])
    model["dropped"] = [{"name": "D2A2", "reason": "时间不足"}]
    result, _ = await replan(_request(plan=original, new_places=[
        {"name": "新展馆", "visit_duration": 30},
    ]), llm=FakeLLM(model))
    assert {item.name for item in result.days[1].attractions} == {"D2A1", "D2A2", "旧展馆", "新展馆"}
    assert not result.unscheduled_places
    assert any(row.name == "旧展馆" and row.people == 2 for row in result.priced_selection)


@pytest.mark.asyncio
@pytest.mark.parametrize(("requested", "expected", "moved"), [
    ("2026-12-01", "2026-12-01", False),
    ("2026-12-02", "2026-12-01", True),
    ("2026-12-05", "2026-12-01", True),
])
async def test_change_date_prefers_requested_day_and_reports_fallback(requested, expected, moved):
    original = make_plan()
    original["days"][1]["schedule_locked"] = True
    result, notices = await replan(_request(
        plan=original, anchor_date="2026-12-01", place_actions=[{
            "place_uid": "uid11", "name": "D1A1", "status": "skipped",
            "skipped_action": "reschedule", "target_date": requested,
        }],
    ), llm=FakeLLM())
    assert next(day.date for day in result.days if any(place.name == "D1A1" for place in day.attractions)) == expected
    assert any("D1A1" in notice and "已改到" in notice for notice in notices) == moved


@pytest.mark.asyncio
async def test_remove_unscheduled_card_clears_saved_sources():
    original = make_plan()
    original["unscheduled_places"] = [{"name": "旧展馆", "reason": "时间不足"}]
    original["map_selection"] = [{"name": "旧展馆"}]
    original["price_catalog"] = [{"name": "旧展馆", "people": 2}]
    result, _ = await replan(_request(plan=original, place_actions=[{
        "place_uid": "unscheduled:旧展馆", "name": "旧展馆", "status": "skipped", "skipped_action": "remove",
    }]), llm=FakeLLM())
    assert all(row.name != "旧展馆" for row in [*result.map_selection, *result.price_catalog, *result.unscheduled_places])


@pytest.mark.asyncio
async def test_replan_keeps_existing_price_and_adds_new_card_price():
    quote = {"amount": 64, "label": "人均参考", "url": "https://uri.amap.com/marker", "checked": "2026-12-04"}
    original = make_plan()
    original["priced_selection"] = [{"name": "D2A1", "people": 3, "price": quote}]
    request = _request(plan=original, new_places=[{"name": "新餐厅", "price_evidence": quote}])
    updated, _ = await replan(request, llm=FakeLLM(_llm_output(["D2A1", "新餐厅"])))
    assert [(line.name, line.people, line.price.amount) for line in updated.priced_selection if line.price] == [
        ("D2A1", 3, 64), ("新餐厅", 3, 64),
    ]


@pytest.mark.asyncio
async def test_new_meal_keeps_requested_day_even_if_model_uses_another_day():
    request = _request(
        anchor_date="2026-12-01",
        new_places=[{"name": "新餐厅", "category": "美食", "preferred_date": "2026-12-02"}],
    )
    output = _llm_output(["新餐厅"], date="2026-12-01")
    revised, _ = await replan(request, llm=FakeLLM(output))
    assert all(meal.placeholder for meal in revised.days[0].meals)
    assert [meal.name for meal in revised.days[1].meals if not meal.placeholder] == ["新餐厅"]


@pytest.mark.asyncio
async def test_reselect_excluded_place_asks_again_in_light_rain():
    plan = make_plan()
    plan["weather_info"] = [dict(date="2026-12-02", day_weather="小雨", night_weather="晴",
                                 day_temp=12, night_temp=7)]
    plan["weather_decisions"] = {"北海公园": "exclude", "D2A1": "keep"}
    plan["unscheduled_places"] = [{"name": "北海公园", "reason": "已按你的选择因天气排除"}]
    request = _request(plan=plan, new_places=[{"name": "北海公园"}])
    result, _ = await replan(request, llm=FakeLLM())
    assert {item.name for item in result.weather_conflicts} == {"北海公园", "D2A2"}
    assert "D2A1" in {item.name for item in result.days[1].attractions}
    assert result.weather_decisions == {"D2A1": "keep"}
