import pytest
from app.models.schemas import TripPlan, PricedSelection, PlacePrice
from app.services.plan_costs import reconcile_costs
from app.services.replan_service import replan
from test_replan import make_plan, _request, FakeLLM, _llm_output
from test_trip_planner_graph import make_request
from app.models.schemas import WeatherInfo
from app.services.weather_policy import policies

QUOTE = dict(amount=64,label='核实报价',url='https://example.com/price',checked='2026-12-09')

def test_costs_only_cover_actual_stops_and_preserve_unknown():
    plan=TripPlan.model_validate(make_plan())
    plan.traveler_count=3
    plan.priced_selection=[PricedSelection(name='未安排地点',people=3,price=PlacePrice(**QUOTE)),PricedSelection(name='D1A1',people=3,price=PlacePrice(**QUOTE))]
    reconcile_costs(plan)
    assert '未安排地点' not in {row.name for row in plan.priced_selection}
    assert sum(row.price.amount*row.people for row in plan.priced_selection if row.price)==192
    assert any(row.price is None for row in plan.priced_selection)

@pytest.mark.asyncio
async def test_replan_place_that_cannot_fit_is_not_billed():
    original=make_plan();original['traveler_count']=3
    original['daily_hours']={'start':'09:00','end':'12:00'}
    original['priced_selection']=[dict(name='D2A2',people=3,price=QUOTE)]
    output=_llm_output(['D2A1']);output['dropped']=[dict(name='D2A2',reason='时间不足')]
    plan,_=await replan(_request(plan=original),llm=FakeLLM(output))
    assert not any(row.name=='D2A2' for row in plan.priced_selection)
    assert any(row.name=='D2A2' for row in plan.unscheduled_places)
    assert any(row.name=='D2A2' and row.price.amount==64 for row in plan.price_catalog)

@pytest.mark.asyncio
@pytest.mark.parametrize("old_prices", [None, []])
async def test_empty_old_prices_use_original_traveler_count_for_new_place(old_prices):
    original=make_plan();original['priced_selection']=old_prices;original['traveler_count']=4
    plan,_=await replan(_request(plan=original,new_places=[dict(name='新餐厅',price_evidence=QUOTE)]),llm=FakeLLM(_llm_output(['新餐厅'])))
    row=next(row for row in plan.priced_selection if row.name=='新餐厅')
    assert row.people==4 and row.price.amount*row.people==256

def test_night_rain_does_not_exclude_daytime_outdoors():
    request=make_request()
    forecast=WeatherInfo(date=request.start_date,day_weather='晴',night_weather='小雨',day_temp=24,night_temp=18)
    rule=policies(request,[forecast])[0]
    assert not rule['indoor_only']
    assert any('夜间' in text for text in rule['advice'])


def test_quote_survives_temporary_exclusion_without_being_billed():
    plan=TripPlan.model_validate(make_plan());plan.traveler_count=3
    row=PricedSelection(name='D1A1',people=3,price=PlacePrice(**QUOTE))
    attraction=plan.days[0].attractions.pop(0)
    plan.priced_selection=[row]
    reconcile_costs(plan)
    assert not any(item.name=='D1A1' for item in plan.priced_selection)
    plan.days[0].attractions.append(attraction)
    reconcile_costs(plan)
    restored=next(item for item in plan.priced_selection if item.name=='D1A1')
    assert restored.price.amount==64 and restored.people==3
