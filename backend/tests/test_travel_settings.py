from datetime import date

import pytest

from app.graph.trip_planner_graph import LangGraphTripPlanner
from app.models.schemas import DailyHours, SelectedMapPlace, TravelSettingsRequest, TripPlan, TripRequest
from app.services import selected_itinerary
from app.services.discovery import search_place_cards
from app.services.note_places import normalize_summary
from app.services.travel_timing import day_bounds, minutes
from test_replan import FakeLLM, _llm_output, _request, make_plan


@pytest.mark.asyncio
async def test_explicit_meals_reserve_dinner_on_short_sightseeing_days(monkeypatch):
    async def no_routes(*args):
        return {}

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", no_routes)
    request = TripRequest(city="上海", start_date="2027-03-02", end_date="2027-03-03", travel_days=2,
                          transportation="公共交通", accommodation="自行安排", travel_companions="亲子旅行",
                          free_text_input="带4~6岁儿童，保留午餐及晚餐时间，景点外用餐。",
                          selected_places=[{**travel_place("展馆甲", 121.480, 31.234), "category": "景点", "preferred_date": "2027-03-02"},
                                           {**travel_place("展馆乙", 121.480, 31.234), "category": "景点", "preferred_date": "2027-03-03"}])
    plan = TripPlan(city=request.city, start_date=request.start_date, end_date=request.end_date, days=[], overall_suggestions="")
    result = await selected_itinerary.refresh_plan_timing(LangGraphTripPlanner._apply_schedule_constraints(plan, request, []), reorder=True)
    assert result.required_meals == ["lunch", "dinner"]
    for day in result.days:
        assert {meal.type for meal in day.meals} == {"lunch", "dinner"}
        assert all(meal.placeholder and "景点外" in meal.description for meal in day.meals)
    assert selected_itinerary.requested_meals("预留午餐，不需要安排晚餐") == ["lunch"]


@pytest.mark.asyncio
async def test_model_cutoff_cannot_erase_explicit_meals():
    plan = TripPlan.model_validate(make_plan())
    for day in plan.days:
        day.attractions = day.attractions[:1]
        day.meals = []
        plan.day_hours[day.date] = DailyHours(start="09:30", end="18:00")
    request = TripRequest(city=plan.city, start_date=plan.start_date, end_date=plan.end_date, travel_days=2,
                          transportation="公共交通", accommodation="自行安排", itinerary_pace="轻松一些",
                          free_text_input="每天安排独立午餐和晚餐，景点外用餐。")
    updated = await selected_itinerary.refresh_plan_timing(LangGraphTripPlanner._apply_schedule_constraints(plan, request, []))
    assert not updated.day_hours
    assert all({meal.type for meal in day.meals} == {"lunch", "dinner"} for day in updated.days)


@pytest.mark.asyncio
async def test_night_visit_is_retimed_after_dinner():
    plan = TripPlan.model_validate(make_plan())
    day = plan.days[0]
    visit = day.attractions[0]
    visit.name = "黄浦江夜游"
    visit.start_time = "14:00"
    visit.visit_duration = 90
    visit.opening_hours = "18:30-22:00"
    day.attractions = [visit]
    day.meals = []
    request = TripRequest(city=plan.city, start_date=plan.start_date, end_date=plan.end_date, travel_days=2,
                          transportation="公共交通", accommodation="自行安排", itinerary_pace="轻松一些",
                          free_text_input="安排适合情侣的休闲活动和夜景。")
    updated = await selected_itinerary.refresh_plan_timing(LangGraphTripPlanner._apply_schedule_constraints(plan, request, []))
    day = updated.days[0]
    night = next(a for a in day.attractions if a.name == "黄浦江夜游")
    assert night.start_time == "18:30" and night.earliest_start == 1080
    assert next(m for m in day.meals if m.type == "dinner").start_time == "17:30"
    assert "【夜景实际安排】" in updated.overall_suggestions


@pytest.mark.asyncio
async def test_night_landmark_is_detected_from_description():
    plan = TripPlan.model_validate(make_plan())
    day = plan.days[0]
    street = day.attractions[0]
    street.name = "前门大街"
    street.description = "正阳桥牌楼、鲜鱼口灯笼墙夜景"
    street.start_time = "16:00"
    street.visit_duration = 90
    day.attractions = [street]
    day.meals = []
    request = TripRequest(city=plan.city, start_date=plan.start_date, end_date=plan.end_date, travel_days=2,
                          transportation="公共交通", accommodation="自行安排", itinerary_pace="轻松一些",
                          free_text_input="安排适合情侣的休闲活动和夜景。")
    updated = await selected_itinerary.refresh_plan_timing(LangGraphTripPlanner._apply_schedule_constraints(plan, request, []))
    street = next(a for d in updated.days for a in d.attractions if a.name == "前门大街")
    assert street.earliest_start == 1080 and minutes(street.start_time) >= 1080


@pytest.mark.asyncio
async def test_late_arrival_has_empty_valid_window():
    plan = TripPlan.model_validate(make_plan())
    plan.arrival_time = "21:30"
    updated = await selected_itinerary.refresh_plan_timing(plan, reorder=True)
    first = updated.days[0]
    assert first.schedule_start == first.schedule_end == "21:00"
    assert not first.attractions and not first.meals
    assert "暂无可安排的活动" in first.description


@pytest.mark.asyncio
async def test_day_hours_update_preserves_other_days(monkeypatch):
    from app.api.routes.trip import update_travel_settings

    async def no_routes(*args):
        return {}

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", no_routes)
    plan = TripPlan.model_validate(make_plan())
    original = plan.days[0].model_copy(deep=True)
    target = plan.days[1].date
    updated = await update_travel_settings(TravelSettingsRequest(plan=plan, day_hours={target: DailyHours(start="12:00", end="17:30")}))
    assert updated.days[0] == original
    assert updated.days[1].schedule_start == "12:00"
    assert updated.days[1].schedule_end == "17:30"


@pytest.mark.asyncio
async def test_scoped_day_edit_adds_missing_opening_advisory_without_retiming(monkeypatch):
    from app.api.routes.trip import update_travel_settings

    async def no_routes(*args):
        return {}

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", no_routes)
    plan = TripPlan.model_validate(make_plan())
    plan.days[0].attractions[0].start_time = "09:00"
    original = plan.days[0].model_copy(deep=True)
    plan.days[0].attractions[0].opening_hours = "20:00-21:00"
    target = plan.days[1].date
    result = await update_travel_settings(TravelSettingsRequest(
        plan=plan, day_hours={target: DailyHours(start="12:00", end="17:30")}))
    assert [(item.name, item.start_time, item.visit_duration) for item in result.days[0].attractions] == [
        (item.name, item.start_time, item.visit_duration) for item in original.attractions]
    assert result.days[0].attractions[0].opening_warning
    assert result.days[0].meals == original.meals


def travel_place(name, longitude, latitude):
    return {
        "name": name, "city": "上海", "address": name, "district": "黄浦区",
        "location": {"longitude": longitude, "latitude": latitude},
    }


def test_topic_only_text_is_not_a_recommendation():
    summary = normalize_summary("#上海打卡[话题]# #上海攻略", "#建议#")
    assert set(summary.values()) == {"原文未提及"}
    summary = normalize_summary("傍晚沿江散步可以看到两岸建筑亮灯，附近步道较宽。 #旅行攻略", "")
    assert "#" not in summary["recommendation_summary"]
    assert "两岸建筑亮灯" in summary["recommendation_summary"]


@pytest.mark.asyncio
async def test_hotel_changes_and_airport_cutoff_use_actual_public_transit(monkeypatch):
    first_hotel = travel_place("酒店甲", 121.473, 31.229)
    second_hotel = travel_place("酒店乙", 121.483, 31.235)
    airport = travel_place("浦东机场", 121.808, 31.142)
    selection = [
        {**travel_place("展馆甲", 121.480, 31.234), "category": "景点", "preferred_date": "2026-12-10"},
        {**travel_place("展馆乙", 121.491, 31.232), "category": "景点", "preferred_date": "2026-12-11"},
        {**travel_place("展馆丙", 121.495, 31.245), "category": "景点", "preferred_date": "2026-12-12"},
    ]
    request = TripRequest(
        city="上海", start_date="2026-12-10", end_date="2026-12-12", travel_days=3, departure_time="18:20",
        transportation="公共交通", accommodation="自行安排", selected_places=selection,
        hotel_plan={"mode": "nightly", "nights": {"2026-12-10": first_hotel, "2026-12-11": second_hotel}},
        departure={"method": "flight", "hub": airport, "transfer_mode": "transit"},
    )
    expected = set()

    async def quote_routes(city, legs):
        assert city == "上海"
        keys = {key for key in legs if key}
        expected.update(keys)
        return {key: 75 if key[1] else 18 for key in keys}

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", quote_routes)
    plan = TripPlan(city=request.city, start_date=request.start_date, end_date=request.end_date, days=[],
                    overall_suggestions="")
    result = await selected_itinerary.refresh_plan_timing(
        LangGraphTripPlanner._apply_schedule_constraints(plan, request, []),
    )
    first, middle, last = result.days
    assert first.start_hotel.name == first.end_hotel.name == "酒店甲"
    assert middle.start_hotel.name == "酒店甲" and middle.end_hotel.name == "酒店乙"
    assert first.hotel_return.minutes == middle.hotel_outbound.minutes == 18
    assert last.start_hotel.name == "酒店乙" and last.end_hotel is None and last.hotel_return is None
    assert last.departure_hub.name == "浦东机场"
    assert last.departure_transfer.minutes == 75 and last.departure_transfer.buffer == 132
    assert last.departure_transfer.start_time == "14:53"
    assert any(key[0] == "transit" and key[1] and key[-2] == 121.808 for key in expected)


@pytest.mark.parametrize(("method", "expected_cutoff"), [("flight", 900), ("rail", 975), ("metro", 1035), ("coach", 1000)])
def test_missing_hub_reserves_total_departure_time(method, expected_cutoff):
    from app.models.schemas import DepartureConfig

    assert day_bounds(0, 1, None, "18:00", DepartureConfig(method=method))[1] == expected_cutoff


@pytest.mark.asyncio
async def test_actual_route_retimes_later_stops(monkeypatch):
    plan = TripPlan.model_validate(make_plan())
    day = plan.days[0]
    day.attractions[0].start_time = "09:00"
    day.attractions[1].start_time = "11:30"
    plan.map_selection = [SelectedMapPlace(name=item.name, location=item.location) for item in day.attractions]

    async def quote_routes(_city, keys):
        return dict.fromkeys((key for key in keys if key), 64)

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", quote_routes)
    adjusted = await selected_itinerary.refresh_plan_timing(plan)
    assert [item.start_time for item in adjusted.days[0].attractions] == ["09:00", "13:04"]
    assert adjusted.days[0].meals[0].placeholder
    assert adjusted.days[0].meals[0].start_time == "12:04"


@pytest.mark.asyncio
async def test_replan_does_not_overlap_retained_lunch_and_removes_all_old_rows():
    from app.services.replan_service import replan

    legacy = make_plan()
    legacy["days"][1]["meals"] = [{"type": "lunch", "name": "已选午餐", "start_time": "11:30"}]
    legacy["map_selection"] = [{"name": "D2A2"}]
    legacy["unscheduled_places"] = [{"name": "D2A2", "reason": "旧版本遗留"}]
    legacy["price_catalog"] = [{"name": "D2A2", "people": 2}]
    legacy["weather_conflicts"] = [{"name": "D2A2", "reason": "下雨", "attraction": legacy["days"][1]["attractions"][1]}]
    change = _request(plan=legacy, place_actions=[{
        "place_uid": "uid22", "name": "D2A2", "status": "skipped", "skipped_action": "remove",
    }], new_places=[{"name": "后续景点", "category": "景点"}])
    result, _ = await replan(change, llm=FakeLLM(_llm_output(["D2A1", "后续景点"])))
    day = result.days[1]
    timeline = sorted([*day.attractions, *day.meals], key=lambda item: item.start_time)
    assert {item.name for item in timeline} == {"D2A1", "已选午餐", "后续景点"}
    assert all(minutes(right.start_time) >= minutes(left.start_time) + selected_itinerary.duration_of(left) + 30
               for left, right in zip(timeline, timeline[1:]))
    assert not any(item.name == "D2A2" for item in
                   [*result.map_selection, *result.unscheduled_places, *result.price_catalog, *result.weather_conflicts])


@pytest.mark.asyncio
async def test_search_card_filters_foreign_and_closed_results(monkeypatch):
    from app.services import discovery

    class FakeAmap:
        async def _request(self, path, **kwargs):
            if path == "place/detail":
                return {"pois": []}
            assert kwargs["citylimit"] == "true"
            return {"pois": [
                {"id": "X", "name": "本地餐厅", "cityname": "上海市", "adname": "黄浦区",
                 "location": "121.48,31.23", "typecode": "050100", "biz_ext": {"cost": "88"}},
                {"id": "Y", "name": "已关餐厅(暂停营业)", "cityname": "上海市", "location": "121.48,31.23"},
                {"id": "Z", "name": "异地餐厅", "cityname": "苏州市", "location": "120.60,31.30"},
            ]}

    monkeypatch.setattr(discovery, "AmapRESTService", FakeAmap)
    cards = await search_place_cards("上海", "餐厅", date.today().isoformat())
    assert [(row["name"], row["category"], row["district"], row["price_evidence"]["amount"]) for row in cards] == [
        ("本地餐厅", "美食", "黄浦区", 88),
    ]


@pytest.mark.asyncio
async def test_moving_departure_later_restores_a_deferred_stop(monkeypatch):
    async def no_live_routes(_city, _keys):
        return {}

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", no_live_routes)
    request = TripRequest(
        city="上海", start_date="2026-12-10", end_date="2026-12-10", travel_days=1, departure_time="11:30",
        transportation="公共交通", accommodation="自行安排", departure={"method": "flight"},
        selected_places=[{"name": "博物馆", "preferred_date": "2026-12-10"}],
    )
    initial = TripPlan(city=request.city, start_date=request.start_date, end_date=request.end_date, days=[],
                       overall_suggestions="")
    plan = LangGraphTripPlanner._apply_schedule_constraints(initial, request, [])
    assert [row.stop.name for row in plan.travel_deferred] == ["博物馆"]
    plan.departure_time = "19:00"
    updated = await selected_itinerary.refresh_plan_timing(plan, reorder=True)
    assert [stop.name for stop in updated.days[0].attractions] == ["博物馆"]
    assert not updated.travel_deferred and not updated.unscheduled_places


@pytest.mark.asyncio
async def test_daily_hours_expand_capacity_and_can_be_overridden_and_reset():
    from app.api.routes.trip import update_travel_settings

    request = TripRequest(
        city="上海", start_date="2026-12-10", end_date="2026-12-10", travel_days=1, arrival_time="07:45",
        departure_time="22:00", daily_hours={"start": "08:00", "end": "22:30"},
        itinerary_pace="紧凑一些", transportation="公共交通", accommodation="自行安排",
        selected_places=[{"name": "长时游览甲", "visit_duration": 230}, {"name": "长时游览乙", "visit_duration": 200}],
    )
    initial = TripPlan(city=request.city, start_date=request.start_date, end_date=request.end_date,
                       days=[], overall_suggestions="")
    plan = LangGraphTripPlanner._apply_schedule_constraints(initial, request, [])
    assert len(plan.days[0].attractions) == 2
    assert plan.days[0].schedule_start == "08:15" and plan.days[0].schedule_end == "21:30"

    narrowed = await update_travel_settings(TravelSettingsRequest(
        plan=plan, departure_time="22:00", day_hours={"2026-12-10": {"start": "12:00", "end": "18:00"}},
    ))
    assert narrowed.days[0].schedule_start == "12:00" and narrowed.days[0].schedule_end == "18:00"
    assert len(narrowed.unscheduled_places) == 1
    restored = await update_travel_settings(TravelSettingsRequest(plan=narrowed, departure_time="22:00", day_hours={}))
    assert restored.days[0].schedule_start == "08:15" and len(restored.days[0].attractions) == 2
    assert not restored.unscheduled_places and not restored.day_hours


def test_optimizer_keeps_lunch_and_opening_hours_in_their_windows():
    request = TripRequest(
        city="上海", start_date="2026-12-10", end_date="2026-12-10", travel_days=1,
        transportation="步行", accommodation="自行安排",
        selected_places=[
            {"name": "上午限定展馆", "visit_duration": 120, "opening_hours": "09:00–11:00"},
            {"name": "午后展馆", "visit_duration": 90, "opening_hours": "13:00–16:30"},
            {"name": "午餐馆", "category": "美食", "visit_duration": 45, "opening_hours": "11:00–14:00"},
        ],
    )
    initial = TripPlan(city=request.city, start_date=request.start_date, end_date=request.end_date,
                       days=[], overall_suggestions="")
    plan = selected_itinerary.apply_card_selection(initial, request, set())
    day = plan.days[0]
    assert [stop.start_time for stop in day.attractions] == ["09:00", "13:00"]
    assert day.meals[0].type == "lunch" and "11:00" <= day.meals[0].start_time <= "13:15"
    assert not plan.unscheduled_places


@pytest.mark.asyncio
async def test_live_route_times_can_change_the_selected_order(monkeypatch):
    original = make_plan()
    day = original["days"][0]
    day["attractions"].append({**day["attractions"][-1], "place_uid": "uid13", "name": "D1A3"})
    for index, item in enumerate(day["attractions"]):
        item["location"] = {"longitude": 116.39 + 0.01 * index, "latitude": 39.9}
        item["start_time"] = ("09:00", "11:30", "14:00")[index]
    plan = TripPlan.model_validate(original)
    plan.map_selection = [SelectedMapPlace(name=item.name, location=item.location) for item in plan.days[0].attractions]

    async def quote_routes(_city, keys):
        return {key: 1 if key[-4] > key[-2] else 25 for key in keys if key}

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", quote_routes)
    adjusted = await selected_itinerary.refresh_plan_timing(plan, reorder=True)
    assert [item.name for item in adjusted.days[0].attractions] == ["D1A3", "D1A2", "D1A1"]
    assert adjusted.days[0].route_saved_minutes == 48


@pytest.mark.asyncio
async def test_live_overrun_moves_flexible_stop_to_another_day(monkeypatch):
    plan = TripPlan.model_validate(make_plan())
    first = plan.days[0]
    fixed, flexible = first.attractions
    fixed.preferred_date = first.date
    fixed.location.longitude = 116.40
    flexible.location.longitude = 116.42
    for item in plan.days[1].attractions:
        item.location.longitude = 116.43
    plan.map_selection = [SelectedMapPlace(name=item.name, location=item.location)
                          for day in plan.days for item in day.attractions]
    plan.day_hours[first.date] = DailyHours(start="09:00", end="16:00")
    batches = []

    async def quote_routes(_city, keys):
        keys = set(keys)
        batches.append(keys)
        return {key: 420 if {key[-4], key[-2]} == {116.40, 116.42} else 15 for key in keys}

    monkeypatch.setattr(selected_itinerary, "fetch_route_minutes", quote_routes)
    result = await selected_itinerary.refresh_plan_timing(plan, reorder=True)

    assert [item.name for item in result.days[0].attractions] == [fixed.name]
    assert flexible.name in {item.name for item in result.days[1].attractions}
    assert not result.unscheduled_places
    assert len(batches) == 2 and batches[0].isdisjoint(batches[1])
