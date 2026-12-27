"""Combine city forecasts by local calendar day. Missing dates stay missing."""
import asyncio
import logging
import time
from bisect import bisect_right
from datetime import datetime, timedelta, timezone

import httpx

from ..models.schemas import WeatherInfo
from .amap_service import AmapService, get_amap_service
from .amap_rest_service import AmapRESTService
from .destination_scope import city_key

_LOG = logging.getLogger(__name__)
_CHINA = timezone(timedelta(hours=8))
_CODES = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "冻雨", 57: "冻雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒", 80: "阵雨",
    81: "中雨", 82: "暴雨", 85: "阵雪", 86: "大雪", 95: "雷雨",
    96: "雷雨伴冰雹", 99: "雷雨伴冰雹",
}
# Beaufort lower bounds in m/s, matching the existing level-six wind rule.
_WIND = (0.3, 1.6, 3.4, 5.5, 8.0, 10.8, 13.9, 17.2, 20.8, 24.5, 28.5, 32.7)
_cache: dict[str, tuple[float, list[WeatherInfo]]] = {}


async def _coordinates(client, city, amap):
    if isinstance(amap, AmapRESTService):
        try:
            point = await asyncio.wait_for(amap.geocode(city, city), 1.5)
            if point:
                return point.latitude, point.longitude
        except (TimeoutError, ValueError, KeyError, httpx.HTTPError):
            pass
    name = city_key(city).removesuffix("特别行政区")
    region = {"香港": "HK", "澳门": "MO"}.get(name, "CN")
    if name in {"台北", "新北", "桃园", "台中", "台南", "高雄", "基隆", "新竹", "嘉义"}:
        region = "TW"
    res = await client.get("https://geocoding-api.open-meteo.com/v1/search", params={
        "name": name, "language": "zh", "count": 10, "countryCode": region,
    })
    res.raise_for_status()
    for row in res.json().get("results", []):
        if (row["country_code"] == region and city_key(row["name"]) == name
                and row["feature_code"].startswith(("PPL", "ADM"))):
            return row["latitude"], row["longitude"]
    raise ValueError("城市坐标无法确认")


def parse_open_meteo(data):
    daily, hourly = data["daily"], data["hourly"]
    periods = {}
    for stamp, code in zip(hourly["time"], hourly["weather_code"]):
        if code in _CODES:
            key = (stamp[:10], 6 <= int(stamp[11:13]) < 18)
            periods[key] = max(periods.get(key, 0), code)
    rows = []
    for i, day in enumerate(daily["time"][:16]):
        try:
            wind = daily["wind_speed_10m_max"][i]
            probs = daily.get("precipitation_probability_max") or []
            rows.append(WeatherInfo(
                date=day, source="open-meteo",
                day_weather=_CODES[periods[day, True]], night_weather=_CODES[periods[day, False]],
                day_temp=round(daily["temperature_2m_max"][i]),
                night_temp=round(daily["temperature_2m_min"][i]),
                wind_power=str(bisect_right(_WIND, wind)) if wind is not None else "",
                precipitation_probability=probs[i] if i < len(probs) else None,
            ))
        except (IndexError, KeyError, TypeError, ValueError):
            continue
    return rows


async def _open_meteo(city, amap):
    cached = _cache.get(city)
    if cached and time.monotonic() < cached[0]:
        return cached[1]
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        lat, lon = await _coordinates(client, city, amap)
        res = await client.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": round(lat, 4), "longitude": round(lon, 4), "timezone": "Asia/Shanghai",
            "forecast_days": 16, "hourly": "weather_code", "wind_speed_unit": "ms",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max",
        })
        res.raise_for_status()
        rows = parse_open_meteo(res.json())
    if rows:
        if len(_cache) >= 256:
            _cache.pop(next(iter(_cache)))
        _cache[city] = time.monotonic() + 300, rows
    return rows


async def _amap(city, amap):
    raw = await (amap or get_amap_service()).weather_text(city)
    return AmapService._parse_weather(raw)


async def _safe(provider, city, amap, timeout):
    try:
        return await asyncio.wait_for(provider(city, amap), timeout)
    except Exception as exc:
        # Never log request URLs containing credentials.
        _LOG.warning("%s unavailable (%s)", provider.__name__, type(exc).__name__)
        return []


async def trip_weather(city, amap=None, *, timeout=7, start=None, end=None):
    today = datetime.now(_CHINA).date()
    last = (today + timedelta(days=15)).isoformat()
    if amap is None:
        try:
            amap = get_amap_service()
        except ValueError:
            pass
    if start and start > last:
        return []
    if end and end < today.isoformat():
        # No reason to request the extension for dates outside its forecast window.
        return await _safe(_amap, city, amap, timeout)
    short, extended = await asyncio.gather(
        _safe(_amap, city, amap, timeout), _safe(_open_meteo, city, amap, timeout))
    distant = (today + timedelta(days=4)).isoformat()
    merged = {w.date: w for w in extended}
    for w in short:
        if not w.date or w.date >= distant or not w.day_weather or not w.night_weather:
            continue
        extra = merged.get(w.date)
        merged[w.date] = w.model_copy(update={
            "source": "amap",
            "precipitation_probability": extra.precipitation_probability if extra else None,
        })
    return [merged[d].model_copy(update={"long_range": d >= distant})
            for d in sorted(merged) if today.isoformat() <= d <= last]
