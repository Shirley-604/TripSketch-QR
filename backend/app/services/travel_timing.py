"""Shared hotel and departure constraints for initial planning and subsequent edits."""

import asyncio
from math import ceil, cos, hypot, radians

from ..models.schemas import DailyHours, DayPlan, DepartureConfig, HotelPlanConfig, MapLegRequest, RoutePoint
from .amap_rest_service import AmapRESTService
from .destination_scope import city_key, outside_destination
from .schedule_policy import POLICY


def clock(minutes: int) -> str:
    minutes = max(0, minutes)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def minutes(value: str) -> int:
    hour, minute = map(int, value.split(":")[:2])
    return hour * 60 + minute


def located(point) -> bool:
    return bool(point and (point.longitude or point.latitude) and
                abs(point.longitude) <= 180 and abs(point.latitude) <= 85)


def distance_km(left, right) -> float:
    if not located(left) or not located(right):
        return 6
    mid_latitude = radians((left.latitude + right.latitude) / 2)
    return hypot((left.longitude - right.longitude) * 111 * cos(mid_latitude),
                 (left.latitude - right.latitude) * 111)


def estimate_minutes(origin, destination, mode: str, *, unknown: int = 30) -> int:
    if not located(origin) or not located(destination):
        return unknown
    distance = distance_km(origin, destination)
    if distance < 0.05:
        return 0
    settings = POLICY["routeEstimate"]["walking" if distance < 0.2 else mode]
    return ceil(distance * settings["stretch"] * 60 / settings["speed"] + settings["overhead"])


def travel_mode(transportation: str) -> str:
    if transportation == "步行":
        return "walking"
    if transportation in {"自驾", "打车"}:
        return "driving"
    return "transit"


def departure_mode(departure: DepartureConfig, transportation: str) -> str:
    return "transit" if departure.method == "metro" else departure.transfer_mode or travel_mode(transportation)


def route_key(origin, destination, mode, prefer_subway=False, travel_date=None, travel_time=None):
    if not located(origin) or not located(destination):
        return None
    return (mode, prefer_subway and mode == "transit", travel_date, travel_time,
            round(origin.longitude, 6), round(origin.latitude, 6),
            round(destination.longitude, 6), round(destination.latitude, 6))


def transfer_minutes(origin, destination, mode, routes, *, unknown=30,
                     prefer_subway=False, travel_date=None, travel_time=None):
    key = route_key(origin, destination, mode, prefer_subway, travel_date, travel_time)
    if distance_km(origin, destination) < 0.2:
        return estimate_minutes(origin, destination, "walking"), True
    if key in routes:
        return routes[key], False
    return estimate_minutes(origin, destination, mode, unknown=unknown), True


def departure_budget(departure: DepartureConfig, departure_time: str | None, transportation: str = "") -> tuple[int, int]:
    method = POLICY["departure"][departure.method]
    if not departure_time:
        return 0, 0
    if departure.hub:
        return method["buffer"] + (POLICY["hubWalkingBuffer"] if departure_mode(departure, transportation) == "transit" else 0), 0
    return method["buffer"], method["total"] - method["buffer"]


def day_bounds(index: int, count: int, arrival: str | None, departure_time: str | None,
               departure: DepartureConfig, transportation: str = "", *,
               pace: str = "适中", hours: DailyHours | None = None) -> tuple[int, int]:
    start, end = POLICY["paceHours"].get(pace, POLICY["paceHours"]["适中"])
    if hours:
        start, end = minutes(hours.start), minutes(hours.end)
    if index == 0 and arrival:
        start = max(start, minutes(arrival) + POLICY["arrivalDepartureBuffer"])
    if index == count - 1 and departure_time:
        deadline = minutes(departure_time) - sum(departure_budget(departure, departure_time, transportation))
        end = min(end, deadline)
    return start, end


def trip_anchors(day: DayPlan, dates: list[str], hotels: HotelPlanConfig, departure: DepartureConfig):
    index = dates.index(day.date)

    def hotel_at(day_date: str):
        return hotels.hotel if hotels.mode == "same" else hotels.nights.get(day_date)

    day.start_hotel = hotel_at(dates[max(0, index - 1)]) if len(dates) > 1 or hotels.mode == "same" else None
    day.end_hotel = hotel_at(day.date) if index < len(dates) - 1 else None
    day.departure_hub = departure.hub if index == len(dates) - 1 else None


def validate_anchors(city: str, hotels: HotelPlanConfig, departure: DepartureConfig) -> None:
    for place in [hotels.hotel, *hotels.nights.values(), departure.hub]:
        if place and (not located(place.location) or city_key(city) != city_key(place.city)
                      or outside_destination(city, place.name, place.address, place.location)):
            raise ValueError(f"{place.name}的定位不在当前目的地")


async def fetch_route_minutes(city, legs):
    """Look up a bounded batch, falling back to estimates for any unavailable leg."""
    try:
        service = AmapRESTService()
    except ValueError:
        return {}
    throttle = asyncio.Semaphore(4)

    async def lookup(key):
        mode, prefer_subway, travel_date, travel_time, longitude, latitude, target_longitude, target_latitude = key
        async with throttle:
            try:
                leg = await asyncio.wait_for(service.plan_map_leg(MapLegRequest(
                    city=city, mode=mode, prefer_subway=prefer_subway, travel_date=travel_date, travel_time=travel_time,
                    origin=RoutePoint(longitude=longitude, latitude=latitude),
                    destination=RoutePoint(longitude=target_longitude, latitude=target_latitude),
                )), timeout=2.25)
            except (TimeoutError, ValueError):
                return key, None
        return key, ceil(leg.duration / 60) if leg is not None else None

    keys = list(dict.fromkeys(key for key in legs if key))
    if not keys:
        return {}
    tasks = [asyncio.create_task(lookup(key)) for key in keys]
    try:
        done, _ = await asyncio.wait(tasks, timeout=2.25)
        return {key: duration for task in done for key, duration in [task.result()] if duration is not None}
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
