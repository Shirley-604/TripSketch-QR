import pytest
from app.models.schemas import VisitAdjustment, Meal
from app.services import selected_itinerary as schedule
from app.services.note_places import normalize_summary
from app.services.shanghai_snapshot import _evidence_for
from test_replan import make_plan


def test_closing_and_weekday_hours():
    item = Meal(type="snack", name="测试", opening_hours="周一至周五 09:00-12:00,13:00-17:00；周六 10:00-14:00")
    assert schedule._opening_ranges(item, "2026-12-01") == [(540,720),(780,1020)]
    assert schedule._opening_ranges(item, "2026-12-05") == [(600,840)]
    assert schedule._opening_ranges(item, "2026-12-06") == [(0,0)]
    item.opening_hours = None
    item.description = "周一闭馆。"
    assert schedule._opening_ranges(item, "2026-12-07") == [(0,0)]
    assert schedule._opening_ranges(item, "2026-12-01") == []


def test_caution_excludes_praise():
    result = _evidence_for("小馆", "小馆", "小馆汤包个头大，汤汁丰富，味道偏甜。无需预约，周末需排队。", set(), food=True)
    assert result["avoidance_summary"] == "周末需排队"
    assert "汤汁丰富" in result["recommendation_summary"]
    assert normalize_summary("推荐。"+"好"*250,"原文未提及")["recommendation_summary"] == "推荐。"


@pytest.fixture
def change(monkeypatch):
    async def routes(*args):
        return {}
    monkeypatch.setattr(schedule,"fetch_route_minutes",routes)
    return VisitAdjustment(plan=make_plan(),uid="uid11",date="2026-12-01",start=900,end=990)


@pytest.mark.asyncio
async def test_pin_reorders_without_dropping_or_mutating(change):
    result = await schedule.adjust_visit(change)
    assert not result["hours_verified"]
    assert change.plan.days[0].attractions[0].pinned_start is None
    plan = result["plan"]
    assert plan.days[1] == change.plan.days[1]
    assert len(plan.days[0].attractions) == 2
    stop = next(s for s in plan.days[0].attractions if s.place_uid=="uid11")
    assert (stop.start_time,stop.visit_duration)==("15:00",90)
    with pytest.raises(ValueError,match="冲突"):
        await schedule.adjust_visit(change.model_copy(update={"uid":"uid12","plan":plan}))


@pytest.mark.asyncio
async def test_conflicts_reject_instead_of_removing(change):
    item=change.plan.days[0].attractions[0]
    item.opening_hours="09:00-15:00"
    warned=await schedule.adjust_visit(change)
    actual=next(s for d in warned["plan"].days for s in d.attractions if s.place_uid=="uid11")
    assert actual.start_time=="15:00" and "可能超出开放时段" in actual.opening_warning
    assert not warned["hours_verified"]
    item.opening_hours="周一至周日 00:00-24:00"
    assert (await schedule.adjust_visit(change))["hours_verified"]
    change.plan.departure_time="15:30"
    with pytest.raises(ValueError,match="返程"):
        await schedule.adjust_visit(VisitAdjustment(plan=change.plan,uid="uid21",date="2026-12-02",start=900,end=990))


@pytest.mark.asyncio
async def test_core_long_visit_keeps_separate_meals():
    from app.models.schemas import TripPlan, TripRequest
    plan = TripPlan.model_validate(make_plan())
    day = plan.days[1]
    stop = day.attractions[0]
    stop.name = "主题乐园"
    stop.visit_duration = 720
    day.attractions = [stop]
    day.meals = []
    request = TripRequest(city=plan.city,start_date=plan.start_date,end_date=plan.end_date,travel_days=2,
                          transportation="公共交通",accommodation="自行安排",free_text_input="计划去主题乐园多玩一会儿")
    schedule.mark_required_attractions(plan,request)
    updated=await schedule.refresh_plan_timing(plan)
    day=updated.days[1]
    core=next(s for s in day.attractions if s.name=="主题乐园")
    assert core.must_visit and core.visit_duration < 720 and core.schedule_warning
    assert {m.type for m in day.meals} == {"lunch", "dinner"}
    timeline=sorted([(schedule._minutes(s.start_time),s.visit_duration) for s in [*day.attractions,*day.meals]])
    assert all(start+duration <= following for (start,duration),(following,_) in zip(timeline,timeline[1:]))
    assert not any(row.name==core.name for row in updated.unscheduled_places)


def test_complex_opening_hours_are_not_silent():
    from app.models.schemas import Attraction, Location
    stop=Attraction(name="博物馆",address="测试",location=Location(longitude=121.5,latitude=31.2),
                    visit_duration=120,description="",opening_hours="全年 周一, 周三–周日 10:00–18:00开放 最晚进入17:00；全年 周二 全天不开放；国庆节 10:00–18:00开放")
    assert "可能闭馆" in schedule._opening_warning(stop,"2027-03-02",540,120)
    assert "可能超出开放时段" in schedule._opening_warning(stop,"2027-03-03",540,120)
    assert schedule._opening_warning(stop,"2027-03-03",600,120) is None


def test_generated_phases_merge_and_internal_meals_are_removed():
    from app.models.schemas import TripPlan, TripRequest
    plan=TripPlan.model_validate(make_plan())
    first=plan.days[0].attractions[0]
    first.name="主题乐园"; first.visit_duration=300
    afternoon=first.model_copy(update={"name":"主题乐园（下午场）","visit_duration":240,"schedule_warning":"模型旧提醒"})
    plan.days[0].attractions=[first,afternoon]
    plan.days[1].meals=[Meal(name="主题乐园内餐饮区",type="lunch"),Meal(name="园外餐厅",type="dinner")]
    request=TripRequest(city=plan.city,start_date=plan.start_date,end_date=plan.end_date,travel_days=2,
                        transportation="公共交通",accommodation="自行安排",free_text_input="想去主题乐园")
    schedule.prepare_generated_plan(plan,request)
    assert [(a.name,a.visit_duration,a.must_visit,a.schedule_warning) for a in plan.days[0].attractions]==[("主题乐园",540,True,None)]
    assert [m.name for m in plan.days[1].meals]==["园外餐厅"]


@pytest.mark.asyncio
async def test_smart_move(change):
    change.plan.days[1].attractions.pop()
    change.start=change.end=None
    change.date=change.date.replace(day=2)
    updated=(await schedule.adjust_visit(change))["plan"]
    assert [len(d.attractions) for d in updated.days]==[1,2]
    assert any(s.place_uid=="uid11" and s.pinned_start is None for s in updated.days[1].attractions)


@pytest.mark.asyncio
async def test_meal_duration_round_trip_and_retiming(change):
    plan = await schedule.refresh_plan_timing(change.plan, reorder=True)
    for index, kind, minutes in [(0, "lunch", 45), (1, "dinner", 90)]:
        day = plan.days[index]
        request = VisitAdjustment(plan=plan, date=day.date, uid=f"meal:{kind}", meal_duration=minutes)
        plan = (await schedule.adjust_visit(request))["plan"]
        assert not day.meal_overrides
    restored = type(plan).model_validate_json(plan.model_dump_json())
    await schedule.refresh_plan_timing(restored, reorder=True)
    for day, kind, minutes in zip(restored.days, ("lunch", "dinner"), (45, 90)):
        assert day.meal_overrides == {kind: minutes}
        meal = next(m for m in day.meals if m.placeholder and m.type == kind)
        assert meal.visit_duration == minutes and str(minutes) in meal.description
        assert len(day.attractions) == 2


@pytest.mark.asyncio
async def test_invalid_or_conflicting_meal_adjustment(change):
    plan = await schedule.refresh_plan_timing(change.plan, reorder=True)
    day = plan.days[0]
    for minutes in (15, 31, 135):
        with pytest.raises(ValueError):
            VisitAdjustment(plan=plan, date=day.date, uid="meal:lunch", meal_duration=minutes)
    day.attractions[0].pinned_start = 720
    with pytest.raises(ValueError, match="用餐"):
        await schedule.adjust_visit(VisitAdjustment(plan=plan, date=day.date, uid="meal:lunch", meal_duration=120))
