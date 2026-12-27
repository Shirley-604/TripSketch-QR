import json
from datetime import datetime, timedelta

import pytest

from app.services import trip_weather as service
from app.models.schemas import WeatherInfo, ReplanRequest
from app.api.routes import trip
from test_replan import make_plan


def dates():
    today = datetime.now(service._CHINA).date()
    return [(today + timedelta(days=i)).isoformat() for i in range(17)]


class Amap:
    async def weather_text(self, city):
        return json.dumps({"forecasts": [{"date": d, "dayweather": "晴", "nightweather": "阴",
                                         "daytemp": 10, "nighttemp": 6} for d in dates()[:4]]})


async def extended(city, amap):
    return [WeatherInfo(date=d, source="open-meteo", day_weather="小雨", night_weather="多云",
                        day_temp=12, night_temp=7, precipitation_probability=i)
            for i, d in enumerate(dates())]


async def outage(*args):
    raise TimeoutError


@pytest.mark.asyncio
async def test_merge_by_date_with_probability_and_cutoff(monkeypatch):
    monkeypatch.setattr(service, "_open_meteo", extended)
    rows = await service.trip_weather("上海", Amap())
    assert [r.date for r in rows] == dates()[:16]
    assert rows[0].precipitation_probability == 0
    assert all(r.source == "amap" and r.day_weather == "晴" and not r.long_range for r in rows[:4])
    assert all(r.source == "open-meteo" and r.long_range for r in rows[4:])


@pytest.mark.asyncio
async def test_partial_and_total_outages(monkeypatch):
    monkeypatch.setattr(service, "_open_meteo", outage)
    short = await service.trip_weather("上海", Amap())
    assert len(short) == 4 and short[0].precipitation_probability is None
    monkeypatch.setattr(service, "_amap", outage)
    assert not await service.trip_weather("上海", Amap())
    monkeypatch.setattr(service, "_open_meteo", extended)
    rows = await service.trip_weather("上海", Amap())
    assert len(rows) == 16 and all(row.source == "open-meteo" for row in rows)


def test_hourly_codes_keep_night_rain_separate_and_skip_nulls():
    day, missing = dates()[:2]
    rows = service.parse_open_meteo({
        "daily": {"time": [day, missing], "temperature_2m_max": [15, None], "temperature_2m_min": [10, 6],
                  "wind_speed_10m_max": [10.8, 4], "precipitation_probability_max": [None, 12]},
        "hourly": {"time": [day+"T08:00", day+"T20:00", missing+"T12:00", missing+"T22:00"],
                   "weather_code": [0, 61, 2, 3]},
    })
    assert len(rows) == 1
    assert (rows[0].day_weather, rows[0].night_weather, rows[0].wind_power) == ("晴", "小雨", "6")
    assert rows[0].precipitation_probability is None


@pytest.mark.asyncio
async def test_replan_keeps_history_and_refreshes_future(monkeypatch):
    original = make_plan()
    first, last = original["start_date"], original["end_date"]
    original["weather_info"] = [WeatherInfo(date=d, day_weather="晴").model_dump() for d in (first, last)]
    async def refresh(city, **kwargs):
        return [WeatherInfo(date=last, source="open-meteo", day_weather="小雨", day_temp=15, night_temp=10)]
    monkeypatch.setattr(trip, "trip_weather", refresh)
    request = ReplanRequest(plan=original, anchor_date=last)
    updated = await trip._refresh_replan_weather(request)
    assert [w["day_weather"] for w in updated.plan["weather_info"]] == ["晴", "小雨"]
    assert "备伞" in updated.plan["days"][1]["weather_advice"]
    async def empty(*args, **kwargs):
        return []
    monkeypatch.setattr(trip, "trip_weather", empty)
    updated = await trip._refresh_replan_weather(request)
    assert [w["date"] for w in updated.plan["weather_info"]] == [first]
    assert "暂无" in updated.plan["days"][1]["weather_advice"]
