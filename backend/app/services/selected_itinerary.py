"""Reconcile a generated itinerary with the user's selected destination cards."""

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import zip_longest
from urllib.parse import parse_qs, urlsplit

from ..models.schemas import Attraction, DayPlan, DeferredStop, Location, Meal, SelectedMapPlace, TripPlan, TripRequest, TransferSchedule, UnscheduledPlace, WeatherConflict, WeatherInfo
from .destination_scope import outside_destination
from .schedule_policy import POLICY, TRANSFER, visit_minutes
from .travel_timing import (clock as _clock, day_bounds, departure_budget, departure_mode, distance_km as _distance, estimate_minutes,
                            fetch_route_minutes, minutes as _minutes, route_key, transfer_minutes, travel_mode, trip_anchors, validate_anchors)
from .weather_policy import is_indoor, policies, weather_reason

@dataclass
class DaySlot:
    day: DayPlan
    start: int
    end: int
    indoor_only: bool
    entries: list[tuple[Attraction | Meal, int, int]] = field(default_factory=list)
    limit: int = 100
    terminal_buffer: int = 0
    default_exit_minutes: int = 0
    terminal_mode: str = "transit"
    departure_time: str | None = None
    terminal_route_time: str | None = None
    routes: dict = field(default_factory=dict)
    first_location: Location | None = None
    already_started: bool = False
    completed_meals: set[str] = field(default_factory=set)
    required_meals: set[str] = field(default_factory=set)
    prefer_indoor: bool = False
    target_minutes: float = 0
    minimum_stops: int = 0

    @property
    def capacity(self) -> int:
        return max(0, self.end - self.start)


MEAL_DURATION = POLICY["mealDuration"]
MEAL_WINDOWS = POLICY["mealWindows"]
MEAL_LABELS = {"lunch": "午餐时间", "dinner": "晚餐时间"}
AUTO_MEALS = {-1: "lunch", -2: "dinner", -3: "lunch", -4: "dinner"}
NIGHT_START = 18 * 60
NIGHT_ACTIVITY = re.compile(r"夜游|夜景|夜市|夜场|夜间(?:游|演出|观景)|灯光秀|夜宴", re.I)
NIGHTLIFE = re.compile(r"爵士(?:乐|演出)|Blue\s*Note|Live\s*House|Cocktail|Whisky\s*Bar|酒吧|小酒馆", re.I)
NIGHT_VIEW = re.compile(r"夜景|夜间(?:赏景|观景|演出|灯光)|夜晚(?:赏景|观景|灯光)|傍晚(?:观景|赏景)|晚间(?:演出|音乐)")
NIGHT_LANDMARK = re.compile(r"塔|外滩|滨江|沿江|珠江|什刹海|广场|步行街|商业街|老街|大街|观景台|观景平台|CBD", re.I)


def requested_meals(text: str) -> list[str]:
    """Extract explicit mealtime requests, retaining them through later edits."""
    result = set()
    for clause in re.split(r"[，,。；;！!\n]", text or ""):
        if not re.search(r"安排|保留|预留|留出|单独|独立|每天|每日", clause):
            continue
        for kind, names in (("lunch", "午餐|午饭"), ("dinner", "晚餐|晚饭")):
            if re.search(names, clause) and not re.search(rf"(?:不需要|不必|不用|不要|不安排|无需|取消|省略|不吃)[^，。；;]{{0,8}}(?:{names})", clause):
                result.add(kind)
    return [kind for kind in MEAL_WINDOWS if kind in result]


def wants_night(request: TripRequest) -> bool:
    text = " ".join([request.free_text_input or "", *request.preferences])
    return bool(re.search(r"夜景|夜游|夜市|夜间(?:活动|游览|观景)|晚间(?:活动|游览|观景)|晚上(?:看|游|逛)|灯光秀", text))


def is_night_activity(item) -> bool:
    return isinstance(item, Attraction) and bool(NIGHT_ACTIVITY.search(item.name))


def apply_night_requirements(plan: TripPlan, request: TripRequest):
    """Give truly evening-specific stops a real lower bound in the final scheduler."""
    stops = [item for day in plan.days for item in day.attractions]
    intent = wants_night(request)
    candidates = [item for item in stops if is_night_activity(item) or (intent and NIGHTLIFE.search(item.name))]
    if intent and not candidates:
        described = [item for item in stops if NIGHT_VIEW.search(" ".join(filter(None, (item.description, item.tip))))]
        landmarks = [item for item in stops if NIGHT_LANDMARK.search(item.name)]
        # A generic preference needs one actual evening visit, not every landmark.
        eligible = described or landmarks
        if eligible:
            candidates = [max(eligible, key=lambda item: _minutes(item.start_time) if item.start_time else 0)]
    for item in candidates:
        if item.pinned_start is None:
            item.earliest_start = max(NIGHT_START, item.earliest_start or 0)
            if intent:
                item.must_visit = True
    if intent and not candidates:
        plan.applied_requirements.append("未找到可明确安排夜景的地点，请选择具体夜游或夜景地点后再安排。")


def meal_duration(day, meal_type):
    return day.meal_overrides.get(meal_type, MEAL_DURATION)


def meal_available(start, end, meal_type, duration=MEAL_DURATION):
    first, last = MEAL_WINDOWS[meal_type]
    return max(start, first) + duration <= min(end, last)


def is_real_stop(item):
    return not isinstance(item, Meal) or not item.placeholder


def card_location(card: dict) -> Location | None:
    raw = card.get("location")
    if not raw:
        url = urlsplit(card.get("source_url") or "")
        position = parse_qs(url.query).get("position", [""])[0]
        if url.hostname != "uri.amap.com" or position.count(",") != 1:
            return None
        longitude, latitude = position.split(",")
        raw = {"longitude": longitude, "latitude": latitude}
    try:
        point = Location.model_validate(raw)
    except ValueError:
        return None
    if abs(point.longitude) <= 180 and abs(point.latitude) <= 85 and (point.longitude or point.latitude):
        return point
    return None


def _entry_on_day(slot, entries, item, duration, earliest):
    if isinstance(item, Meal) and item.type == "snack" and not earliest:
        existing = {row[0].type for row in entries if isinstance(row[0], Meal)}
        for meal_type, start, latest in (("lunch", 660, 810), ("dinner", 1020, 1170)):
            available_at = max(slot.start, start)
            hours = _opening_ranges(item, slot.day.date)
            if meal_type not in existing and available_at <= latest and available_at + duration <= slot.end and (
                not hours or any(max(available_at, opens) <= latest and max(available_at, opens) + duration <= min(closes, slot.end)
                                 for opens, closes in hours)
            ):
                item = item.model_copy(update={"type": meal_type})
                earliest = start
                break
    return item, duration, earliest


def _opening_ranges(item, day_date=None, duration=0):
    """An empty list means unknown. A zero-length interval means confirmed closure."""
    hours = (item.opening_hours or "").strip()
    weekdays = "一二三四五六日"
    if day_date:
        weekday = date.fromisoformat(day_date).weekday()
        description = (item.description or "") + " " + hours
        if weekday == 0 and re.search("周一及国定假日闭馆|周二至周日开放", item.description or ""):
            return [(0, 0)]
        if re.search(rf"(?:每)?(?:周|星期){weekdays[weekday]}闭馆(?![，,（( ]*法定节假日除外)", description):
            return [(0, 0)]
    if hours in ("全天开放", "24小时", "24小时开放"):
        return [(0, 1440)]
    ranges = []
    covered = set()
    for clause in re.split("[；;]", hours):
        clause = clause.strip().replace("星期", "周").replace("周天", "周日")
        if not clause:
            continue
        if clause == "节假日营业时间以官方通知为准":
            continue
        days = set()
        while clause.startswith("周"):
            match = re.match(r"周([一二三四五六日])(?:[至到~–—\-]周?([一二三四五六日]))?", clause)
            if not match or not day_date:
                return []
            first = weekdays.index(match[1])
            last = weekdays.index(match[2] or match[1])
            days.update((first+i)%7 for i in range((last-first)%7+1))
            clause = clause[match.end():].lstrip(" ,，、")
        if days:
            covered.update(days)
        else:
            days = set(range(7))
        if clause in ("全天关闭", "全天不开放", "闭馆"):
            if not day_date or weekday in days:
                return [(0, 0)]
            continue
        cutoff = re.search(r"最晚进入(\d{1,2}:\d{2})$", clause)
        if cutoff:
            clause = clause[:cutoff.start()].strip()
        clause = clause.removesuffix("开放")
        pattern = r"([01]?\d:[0-5]\d|2[0-3]:[0-5]\d)\s*[-–—至~～]\s*([01]?\d:[0-5]\d|2[0-3]:[0-5]\d|24:00)"
        if re.sub(pattern, "", clause).strip(" ,，、"):
            return []
        for first, last in re.findall(pattern, clause):
            start, end = _minutes(first), _minutes(last)
            if start == end:
                return []
            if not day_date or weekday in days:
                close = end if start < end else 1440
                if cutoff and duration:
                    close = min(close, _minutes(cutoff[1]) + duration)
                ranges.append((start, close))
            if start > end and (not day_date or (weekday-1)%7 in days):
                ranges.append((0, end))
    return sorted(ranges) or ([(0, 0)] if covered else [])


def _opening_warning(item: Attraction, day_date: str, start: int, duration: int) -> str | None:
    """Opening hours are advisory. Retain the original source for the traveler."""
    ranges = _opening_ranges(item, day_date, duration)
    raw = (item.opening_hours or "").strip()
    if not ranges and raw:
        # Common Amap text contains annual prefixes and holiday exceptions. Use
        # its ordinary weekly hours for a warning, never as a holiday guarantee.
        clauses = [part.strip().removeprefix("全年").strip() for part in re.split("[；;]", raw)]
        weekly = [part for part in clauses if part.startswith(("周", "星期"))]
        if weekly:
            ranges = _opening_ranges(item.model_copy(update={"opening_hours": "；".join(weekly)}), day_date, duration)
    if ranges == [(0, 0)]:
        return f"开放时间提醒：{day_date} 按常规营业信息可能闭馆或不开放，请出行前确认。"
    if ranges and not any(begin <= start and start + duration <= end for begin, end in ranges):
        return f"开放时间提醒：计划 {_clock(start)}–{_clock(start + duration)} 可能超出开放时段，请核对景点公告（{raw}）。"
    if not ranges and raw:
        return f"开放时间提醒：当前营业信息无法完整核验，计划 {_clock(start)}–{_clock(start + duration)} 可能超时或遇到闭馆，请出行前确认（{raw}）。"
    return None


def _route_options(slot: DaySlot, entries: list, *, ordered=False, count=1, respect_opening=True):
    if len(entries) > slot.limit:
        return []
    day = slot.day
    mode = travel_mode(day.transportation)
    origin = slot.first_location
    if origin is None and day.start_hotel and not slot.already_started:
        origin = day.start_hotel.location
    terminal = day.departure_hub or day.end_hotel
    terminal_mode = slot.terminal_mode if day.departure_hub else mode
    hotel_change = bool(day.start_hotel and day.end_hotel and day.start_hotel.location != day.end_hotel.location)
    locations = [row[0].location for row in entries] + [origin]
    initial = len(entries)
    transfers = [
        [transfer_minutes(point, target, mode, slot.routes, unknown=TRANSFER)
         if index != initial or origin else (0, True) for target in locations[:-1]]
        for index, point in enumerate(locations)
    ]
    home_legs = [(0, True)] * len(locations)
    if terminal and (entries or slot.first_location or day.departure_hub or hotel_change):
        home_legs = [transfer_minutes(
            point or (day.start_hotel.location if index == initial and not entries and day.start_hotel else None),
            terminal.location, terminal_mode, slot.routes,
            unknown=slot.default_exit_minutes if day.departure_hub else TRANSFER,
            prefer_subway=bool(day.departure_hub),
            travel_date=day.date if slot.terminal_route_time else None, travel_time=slot.terminal_route_time,
        ) for index, point in enumerate(locations)]

    meal_windows = {"lunch": (660, 810), "dinner": (1020, 1170)}
    restrictions = [
        (meal_windows.get(item.type, (0, 1439)) if isinstance(item, Meal) else (0, 1439),
         _opening_ranges(item, day.date, duration) if respect_opening or isinstance(item, Meal) else [])
        for item, duration, _ in entries
    ]
    served = slot.completed_meals | {item.type for item, _, _ in entries if isinstance(item, Meal)}
    best = []
    seen = {}

    def search(previous, pending, meals, cursor, cost, steps):
        if len(best) == count and cost > best[-1][0]:
            return
        if count == 1 and not ordered:
            state = (previous, pending, meals)
            prior = seen.setdefault(state, [])
            if any(earlier <= cursor and cheaper <= cost for earlier, cheaper in prior):
                return
            seen[state] = [(earlier, cheaper) for earlier, cheaper in prior
                           if cursor > earlier or cost > cheaper] + [(cursor, cost)]
        if not pending and not meals:
            home_time, home_estimated = home_legs[previous]
            if steps and cursor + home_time > slot.end:
                return
            result = (cost + home_time, cursor, tuple(steps), home_time, home_estimated)
            best.append(result)
            best.sort()
            del best[count:]
            return
        for index in meals[:1]:
            first, last = MEAL_WINDOWS[AUTO_MEALS[index]]
            start = max(cursor, first)
            length = meal_duration(day, AUTO_MEALS[index])
            if start + length <= min(last, slot.end):
                search(previous, pending, meals[1:], start + length, cost, (*steps, (index, start)))
        for index in (pending[:1] if ordered else pending):
            _, duration, earliest = entries[index]
            (first, last), ranges = restrictions[index]
            pin = entries[index][0].pinned_start
            if pin is not None:
                first = last = pin
            transfer = transfers[previous][index][0]
            arrival = cursor + transfer
            remaining = tuple(i for i in pending if i != index)

            def visit(at, remaining_meals, path):
                start = max(at, earliest, first)
                if ranges:
                    start = next((max(start, begin) for begin, end in ranges
                                  if max(start, begin) + duration <= end), 1440)
                if start <= last and start + duration <= slot.end:
                    search(index, remaining, remaining_meals, start + duration, cost + transfer,
                           (*path, (index, start)))

            visit(arrival, meals, steps)
            if meals and transfer:
                meal_index = meals[0]
                meal_first, meal_last = MEAL_WINDOWS[AUTO_MEALS[meal_index]]
                meal_start = max(arrival, meal_first)
                length = meal_duration(day, AUTO_MEALS[meal_index])
                if meal_start + length <= min(meal_last, slot.end):
                    # Eat near the next visit after its transfer, without adding a stop to the route.
                    visit(meal_start + length, meals[1:], (*steps, (meal_index - 2, meal_start)))

    if len(entries) <= 8 or ordered:
        pending = tuple(range(initial))
        lunch = (-1,) if "lunch" not in served and meal_available(slot.start, slot.end, "lunch", meal_duration(day, "lunch")) else ()
        dinner_available = "dinner" not in served and meal_available(slot.start, slot.end, "dinner", meal_duration(day, "dinner"))
        mandatory_dinner = dinner_available and "dinner" in slot.required_meals
        search(initial, pending, (*lunch, -2) if mandatory_dinner else lunch, slot.start, 0, ())
        if not best and not entries:
            search(initial, pending, (), slot.start, 0, ())
        if best and dinner_available and not mandatory_dinner:
            dinner_start = MEAL_WINDOWS["dinner"][0]
            evening_visit = best[0][1] >= dinner_start
            full_day = len(entries) >= 2 and slot.start <= 750 and best[0][1] >= dinner_start - 60
            if evening_visit or full_day or "dinner" in day.meal_overrides:
                before_dinner = best[:]
                best.clear()
                seen.clear()
                search(initial, pending, (*lunch, -2), slot.start, 0, ())
                if not best and not evening_visit:
                    best.extend(before_dinner)
    else:
        # Keep the existing order as a candidate, and try a nearby-stop heuristic for larger days.
        best.extend(_route_options(slot, entries, ordered=True, respect_opening=respect_opening))
        greedy = []
        remaining = set(range(initial))
        previous = initial
        while remaining:
            index = min(remaining, key=lambda i: (max(restrictions[i][0][0], entries[i][2]), transfers[previous][i][0], i))
            greedy.append(index)
            remaining.remove(index)
            previous = index
        for cost, cursor, steps, home_time, estimated in _route_options(slot, [entries[i] for i in greedy], ordered=True, respect_opening=respect_opening):
            best.append((cost, cursor, tuple((greedy[i] if i >= 0 else i, start) for i, start in steps), home_time, estimated))
        best = sorted(set(best))[:count]
    if not best and respect_opening and any(isinstance(item, Attraction) and ranges for (item, _, _), (_, ranges) in zip(entries, restrictions)):
        # Prefer a verified schedule; if the opening window is the only obstacle,
        # keep a feasible timeline and expose the opening risk to the user.
        return _route_options(slot, entries, ordered=ordered, count=count, respect_opening=False)
    return best


def _schedule(slot: DaySlot, entries: list, *, assign=False, ordered=False) -> bool:
    options = _route_options(slot, entries, ordered=ordered)
    if not options:
        return False
    if not assign:
        return True
    _, cursor, steps, home_time, home_estimated = options[0]
    day = slot.day
    mode = travel_mode(day.transportation)
    timeline = []
    for position, (index, start) in enumerate(steps):
        if index >= 0:
            timeline.append((entries[index][0], start))
            continue
        meal_type = AUTO_MEALS[index]
        preceding = next((entries[i][0].name for i, _ in reversed(steps[:position]) if i >= 0), None)
        following = next((entries[i][0].name for i, _ in steps[position + 1:] if i >= 0), None)
        if not preceding and day.start_hotel and not slot.already_started:
            preceding = day.start_hotel.name
        neighbor = following if index < -2 else preceding or following
        detail = f"可在「{neighbor}」附近的景点外独立餐饮地点用餐" if neighbor else "可在住宿地附近的独立餐饮地点用餐"
        length = meal_duration(day, meal_type)
        timeline.append((Meal(type=meal_type, name=MEAL_LABELS[meal_type], placeholder=True,
                              description=f"约 {length} 分钟 · {detail}", visit_duration=length), start))
    real_steps = [(index, start) for index, start in steps if index >= 0]
    outbound = None
    if real_steps and day.start_hotel and not slot.already_started:
        first_index, _ = real_steps[0]
        transfer, estimated = transfer_minutes(day.start_hotel.location, entries[first_index][0].location, mode, slot.routes)
        leading_meals = [start + meal_duration(day, AUTO_MEALS[index]) for index, start in steps[:steps.index(real_steps[0])] if index in (-1, -2)]
        outbound = TransferSchedule(mode=mode, minutes=transfer, estimated=estimated,
                                    start_time=_clock(max(leading_meals, default=slot.start)))
    hotel_change = bool(day.start_hotel and day.end_hotel and day.start_hotel.location != day.end_hotel.location)
    target = day.departure_hub or day.end_hotel

    day.attractions = []
    day.meals = []
    day.meal_reservations_applied = True
    for item, start in timeline:
        item.start_time = _clock(start)
        if isinstance(item, Meal):
            day.meals.append(item)
        else:
            item.opening_warning = _opening_warning(item, day.date, start, duration_of(item))
            day.attractions.append(item)
    day.description = "、".join(item.name for item, _ in timeline if is_real_stop(item)) or "暂无所选地点安排，可自由活动。"
    day.hotel_outbound = outbound
    day.hotel_return = TransferSchedule(mode=mode, minutes=home_time, estimated=home_estimated,
                                        start_time=_clock(cursor)) if day.end_hotel and (real_steps or slot.first_location or hotel_change) else None
    day.departure_transfer = None
    if slot.departure_time or day.departure_hub:
        # Travel to the hub by the departure deadline, even on a day without a visit.
        if slot.departure_time:
            departure_start = _minutes(slot.departure_time) - slot.terminal_buffer - (home_time if target else slot.default_exit_minutes)
        else:
            departure_start = cursor
        day.departure_transfer = TransferSchedule(
            mode=slot.terminal_mode, minutes=home_time if target else slot.default_exit_minutes,
            estimated=home_estimated, start_time=_clock(departure_start), buffer=slot.terminal_buffer,
            route_time=slot.terminal_route_time,
            walking_buffer=POLICY["hubWalkingBuffer"] if day.departure_hub and slot.departure_time
            and slot.terminal_mode == "transit" else 0,
        )
    end = max(0, slot.end - home_time)
    day.schedule_start = _clock(min(slot.start, end))
    day.schedule_end = _clock(end)
    day.schedule_window_end = _clock(slot.end)
    if slot.start >= end and not timeline:
        day.description = "当天抵达、返程或其他时间限制与可游览时段不重合，暂无可安排的活动。"
    missing = slot.required_meals - slot.completed_meals - {meal.type for meal in day.meals}
    for kind in MEAL_WINDOWS:
        if kind in missing:
            label = MEAL_LABELS[kind]
            day.description += f" 当日可用时段及转场无法预留独立{label}，请另行安排。"
    return True


def compact_entry(slot, entries, entry):
    item, duration, earliest = entry
    if item.pinned_start is not None or not isinstance(item, Attraction) or item.category == "活动" or duration < 60:
        return None
    if item.must_visit:
        return compact_required_visit(slot, [*entries, entry], len(entries))
    compact = max(30, duration - 30)
    candidate = (item.model_copy(update={"visit_duration": compact}), compact, earliest)
    return candidate if _schedule(slot, [*entries, candidate]) else None


def compact_required_visit(slot, entries, index, *, ordered=False):
    """Maximize one continuous core visit around independent meal slots."""
    item, duration, earliest = entries[index]
    if not isinstance(item, Attraction) or not item.must_visit or item.pinned_start is not None or item.category == "活动":
        return None
    upper = min(duration - 1, slot.capacity) // 15 * 15
    for minutes in range(upper, 29, -15):
        warning = f"为保留独立午餐、晚餐及转场时间，原建议 {duration} 分钟的游览已调整为 {minutes} 分钟。"
        candidate = (item.model_copy(update={"visit_duration": minutes, "schedule_warning": warning}), minutes, earliest)
        if _schedule(slot, [*entries[:index], candidate, *entries[index + 1:]], ordered=ordered):
            return candidate
    return None


def _is_required_name(name: str, request: TripRequest, suggested: dict) -> bool:
    if name in request.excluded_places or not (request.free_text_input or "").strip():
        return False
    aliases = {name, name.removeprefix(request.city.removesuffix("市"))}
    aliases = {value for value in aliases if len(value) >= 2}
    for clause in re.split(r"[，。；;\n,！!、]", request.free_text_input or ""):
        if any(alias in clause for alias in aliases) and not re.search(r"不去|不想去|不要去|别去|跳过|取消|排除", clause):
            return True
    places = suggested.get("places", [])
    return isinstance(places, list) and any(isinstance(row, dict) and _key(str(row.get("name", ""))) == _key(name) for row in places)


def mark_required_attractions(plan: TripPlan, request: TripRequest):
    for day in plan.days:
        for item in day.attractions:
            item.must_visit = item.name not in request.excluded_places and (item.must_visit or _is_required_name(item.name, request, plan.schedule_constraints))


def prepare_generated_plan(plan: TripPlan, request: TripRequest):
    """Keep one visit per venue and independent, external meals in model plans."""
    plan.required_meals = requested_meals(request.free_text_input or "")
    # Model-inferred daily cutoffs must not suppress an explicitly requested meal.
    # Preserve the user's own time controls or explicitly stated times.
    if plan.required_meals and not request.daily_hours and not re.search(r"\d{1,2}[:：]\d{2}|\d{1,2}点", request.free_text_input or ""):
        for day_date, hours in list(plan.day_hours.items()):
            if any(not meal_available(_minutes(hours.start), _minutes(hours.end), kind) for kind in plan.required_meals):
                plan.day_hours.pop(day_date)
    phase = re.compile(r"\s*[（(](?:上午|下午|晚上|夜间|夜场|早场|晨间|午场|傍晚)[^()（）]*[）)]\s*$")
    venue_names = {phase.sub("", item.name).strip() for day in plan.days for item in day.attractions}
    for day in plan.days:
        if plan.required_meals:
            day.schedule_start = None
        grouped = {}
        attractions = []
        for item in day.attractions:
            item.opening_warning = item.schedule_warning = None
            base = phase.sub("", item.name).strip()
            key = _key(base)
            previous = grouped.get(key)
            if (previous and not (item.category == "活动" or previous.category == "活动")
                    and (item.name != base or previous.name != base)
                    and (item.address == previous.address or _distance(item.location, previous.location) <= 0.2)):
                previous.name = base
                previous.visit_duration += item.visit_duration
                previous.must_visit = previous.must_visit or item.must_visit
                previous.ticket_price = max(previous.ticket_price, item.ticket_price)
                continue
            grouped[key] = item
            attractions.append(item)
        day.attractions = attractions
        kept_meals = []
        for meal in day.meals:
            meal.opening_warning = None
            detail = " ".join(filter(None, (meal.name, meal.address, meal.description)))
            inside = re.search(r"(?:景点|景区|乐园|园区)内(?:部)?(?:的)?(?:餐饮|餐厅|餐馆|用餐|午餐|晚餐|美食)", detail)
            inside = inside or any(f"{name}内" in detail or f"{name}内部" in detail for name in venue_names if name)
            if not meal.placeholder and inside:
                plan.overall_suggestions = plan.overall_suggestions.replace(meal.name, "景点外独立用餐")
                continue
            kept_meals.append(meal)
        day.meals = kept_meals
    mark_required_attractions(plan, request)
    apply_night_requirements(plan, request)


def capacity_reason(options, duration):
    options = list(options)
    if not options:
        return "没有可调整的行程日期"
    if all(len(entries) >= slot.limit for slot, entries in options):
        return "可选日期已达到每日地点数量上限"

    def remaining(option):
        slot, entries = option
        routes = _route_options(slot, entries)
        return max(0, slot.end - routes[0][1] - routes[0][3]) if routes else 0

    slot, _ = best = max(options, key=remaining)
    free = remaining(best)
    if free >= duration:
        return f"第 {slot.day.day_index + 1} 天约剩 {free} 分钟，加入后无法同时满足转场或开放时段"
    return f"第 {slot.day.day_index + 1} 天约剩 {free} 分钟，该地点约需 {duration} 分钟，另需转场"


def _improve_days(slots, allowed_dates):
    """Try bounded moves and swaps while preserving date, weather and time constraints."""
    for _ in range(2):
        improved = False
        for i, left in enumerate(slots):
            for right in slots[i + 1:]:
                if len(left.entries) > 8 or len(right.entries) > 8:
                    continue
                baseline = _day_pair_score(left, left.entries, right, right.entries)
                if baseline is None:
                    continue
                best = (baseline, left.entries, right.entries)
                for li, le in enumerate(left.entries):
                    if isinstance(le[0], Meal) or right.day.date not in allowed_dates[le[0].name]:
                        continue
                    for ri, re in enumerate(right.entries):
                        if isinstance(re[0], Meal) or left.day.date not in allowed_dates[re[0].name]:
                            continue
                        replaced_left, replaced_right = list(left.entries), list(right.entries)
                        replaced_left[li], replaced_right[ri] = re, le
                        score = _day_pair_score(left, replaced_left, right, replaced_right)
                        if score is not None and score < best[0]:
                            best = (score, replaced_left, replaced_right)
                for source, target in ((left, right), (right, left)):
                    if len(source.entries) <= max(1, source.minimum_stops):
                        continue
                    for index, entry in enumerate(source.entries):
                        if isinstance(entry[0], Meal) or target.day.date not in allowed_dates[entry[0].name]:
                            continue
                        fewer = source.entries[:index] + source.entries[index + 1:]
                        more = [*target.entries, entry]
                        new_left, new_right = (fewer, more) if source is left else (more, fewer)
                        score = _day_pair_score(left, new_left, right, new_right)
                        if score is not None and score < best[0]:
                            best = (score, new_left, new_right)
                if best[0] < baseline:
                    _, left.entries, right.entries = best
                    improved = True
        if not improved:
            break


def _activity_capacity(slot, reference_points):
    anchors = (slot.day.start_hotel, slot.day.departure_hub or slot.day.end_hotel)
    mode = travel_mode(slot.day.transportation)
    hotel_time = sum(
        sorted(estimate_minutes(point, anchor.location, mode) for point in reference_points)[len(reference_points) // 2]
        for anchor in anchors if anchor and reference_points
    )
    reserved = 0
    for meal in MEAL_WINDOWS:
        length = meal_duration(slot.day, meal)
        if meal_available(slot.start, slot.end, meal, length):
            reserved += length
    return max(1, slot.capacity - hotel_time - reserved)


def _load_cost(slot, entries, travel_cost):
    used = sum(duration for _, duration, _ in entries) + travel_cost
    target = max(60, slot.target_minutes)
    balance = 55 * ((used - slot.target_minutes) / target) ** 2
    floor = max(0, slot.minimum_stops - len(entries)) * 140
    weather_cost = sum(18 for item, *_ in entries if slot.prefer_indoor
                       and isinstance(item, Attraction) and not is_indoor(item))
    return balance + floor + weather_cost


def _day_pair_score(left, left_entries, right, right_entries):
    left_options = _route_options(left, left_entries)
    right_options = _route_options(right, right_entries)
    if not left_options or not right_options:
        return None
    left_travel, right_travel = left_options[0][0], right_options[0][0]
    def conflicts(slot, entries, option):
        return _known_opening_conflicts(slot, entries, option[2])
    return (conflicts(left, left_entries, left_options[0]) + conflicts(right, right_entries, right_options[0]),
            left_travel + right_travel + _load_cost(left, left_entries, left_travel)
            + _load_cost(right, right_entries, right_travel))


def _known_opening_conflicts(slot, entries, steps):
    count = 0
    for index, start in steps:
        if index >= 0 and isinstance(entries[index][0], Attraction):
            item, duration, _ = entries[index]
            ranges = _opening_ranges(item, slot.day.date, duration)
            if ranges and not any(begin <= start and start + duration <= end for begin, end in ranges):
                count += 1
    return count


def _constraints(request: TripRequest, suggested: dict, *, unparsed: list[str] | None = None) -> tuple[dict, dict, dict, bool]:
    text = request.free_text_input or ""
    starts, limits, places = {}, {}, {}
    less_walking = request.walking_preference != "正常步行" or bool(re.search(r"少走路|少步行|减少步行|不想走太多", text))
    if not text.strip():
        return starts, limits, places, less_walking

    def integer(value):
        if value == "两":
            return 2
        if isinstance(value, str) and len(value) == 1 and value in "一二三四五六七八九":
            return "一二三四五六七八九".index(value) + 1
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return 0

    def clock(value):
        text = str(value)
        return _minutes(text) if re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", text) else 0

    days = range(1, request.travel_days + 1)
    day_pattern = r"第\s*([一二三四五六七八九]|\d{1,2})\s*天"
    if suggested.get("reduce_walking") is True:
        less_walking = True
    for row in suggested.get("days", []) if isinstance(suggested.get("days"), list) else []:
        if not isinstance(row, dict):
            continue
        day = integer(row.get("day"))
        if day not in days:
            continue
        count = integer(row.get("max_places"))
        start = clock(row.get("start_after"))
        if 1 <= count <= 12:
            limits[day] = count
        if start:
            starts[day] = start
    for row in suggested.get("places", []) if isinstance(suggested.get("places"), list) else []:
        if isinstance(row, dict) and isinstance(row.get("name"), str):
            day = integer(row.get("day"))
            places[_key(row["name"])] = (day if day in days else 0, clock(row.get("start_after")))

    for clause in re.split(r"[，。；;\n,！!、]|并且|同时|另外", text):
        clause = clause.strip()
        if not clause:
            continue
        recognized = bool(re.fullmatch(r"(?:请|尽量|希望|想)?(?:少走路|少步行|减少步行|不想走太多)", clause))
        day_match = re.search(day_pattern, clause)
        day = integer(day_match[1]) if day_match else 0
        targets = [day] if day in days else list(days) if "每天" in clause else []
        count_match = re.search(r"(?:最多|不超过|只安排)\s*(?:安排|去|选)?\s*([一二三四五六七八九两]|\d+)\s*(?:个|处|家)", clause)
        start_match = re.search(
            r"(?:不早于|晚于|从)\s*(\d{1,2})(?:[:：](\d{2})|点(?:(\d{1,2})分?)?)", clause,
        ) or re.search(r"(\d{1,2})(?:[:：](\d{2})|点(?:(\d{1,2})分?)?)\s*(?:以后|之后|后)\s*(?:再)?出发", clause)
        for index in targets or (list(days) if not day_match and (count_match or start_match) else []):
            if count_match and 1 <= integer(count_match[1]) <= 12:
                recognized = True
                limits[index] = integer(count_match[1])
            elif "轻松" in clause:
                recognized = True
                limits[index] = 2
            if start_match and int(start_match[1]) < 24:
                recognized = True
                starts[index] = int(start_match[1]) * 60 + min(59, int(start_match[2] or start_match[3] or 0))
        for card in request.selected_places:
            name = card.get("name", "")
            if name and name in clause:
                recognized = recognized or bool(day or re.search(r"晚上|夜间|傍晚|下午", clause))
                existing_day, existing_start = places.get(_key(name), (0, 0))
                earliest = 1080 if re.search(r"晚上|夜间|傍晚", clause) else 780 if "下午" in clause else existing_start
                places[_key(name)] = (day if day in days else existing_day, earliest)
        if unparsed is not None and not recognized:
            unparsed.append(clause)
    return starts, limits, places, less_walking


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _event_dates(card: dict, all_dates: set[str]) -> set[str]:
    if card.get("category") != "活动":
        return all_dates
    try:
        first = date.fromisoformat(card["event_start"]).isoformat()
        last = date.fromisoformat(card["event_end"]).isoformat()
    except (KeyError, TypeError, ValueError):
        return set()
    return {day for day in all_dates if first <= day <= last}


def card_duration(card: dict) -> int:
    value = card.get("visit_duration")
    if type(value) is int and 15 <= value <= 720:
        return value
    return POLICY["visitDurationByPlace"].get(card.get("name"), visit_minutes(card.get("category")))


def _card_item(card: dict, match: Attraction | Meal | None) -> Attraction | Meal:
    name = card["name"].strip()
    description = str(card.get("description") or card.get("reason") or "")
    category = str(card.get("category") or "景点")
    point = card_location(card) or getattr(match, "location", None)
    details = dict(
        name=name, tip=card.get("avoidance_summary") or getattr(match, "tip", None),
        opening_hours=card.get("opening_hours"), preferred_date=card.get("preferred_date"),
    )
    explicit_address = card.get("address")
    if category == "美食":
        return Meal(type="snack", address=explicit_address or getattr(match, "address", None),
                    location=point, description=description, visit_duration=card_duration(card), **details)
    return Attraction(
        address=explicit_address or getattr(match, "address", None) or
        (description if card.get("source_type") == "amap" else "") or "地址待核实",
        location=point or Location(longitude=0, latitude=0),
        visit_duration=card_duration(card),
        description=description,
        category=category,
        poi_id=card.get("poi_id") or getattr(match, "poi_id", ""),
        event_start=card.get("event_start"), event_end=card.get("event_end"),
        image_url=card.get("image_url") or getattr(match, "image_url", None),
        **details,
    )


def _slots(plan: TripPlan, request: TripRequest, indoor_dates: set[str]) -> list[DaySlot]:
    by_date = {day.date: day for day in plan.days}
    first = date.fromisoformat(request.start_date)
    slots = []
    dates = [(first + timedelta(days=index)).isoformat() for index in range(request.travel_days)]
    for index, day_date in enumerate(dates):
        previous = by_date.get(day_date)
        hotel = previous.hotel if previous else None
        if hotel and outside_destination(request.city, hotel.name, hotel.address, hotel.location):
            hotel = None
        day = DayPlan(
            date=day_date, day_index=index, description="",
            transportation=previous.transportation if previous else request.transportation,
            accommodation=previous.accommodation if previous else request.accommodation,
            hotel=hotel,
        )
        start, end = day_bounds(
            index, len(dates), request.arrival_time, request.departure_time, request.departure, day.transportation,
            pace=request.itinerary_pace, hours=plan.day_hours.get(day_date) or request.daily_hours,
        )
        if previous:
            day.meal_overrides = previous.meal_overrides.copy()
            day.schedule_not_before = previous.schedule_not_before
            day.schedule_stop_limit = previous.schedule_stop_limit
            day.replan_not_before = previous.replan_not_before
            start = max(start, day.schedule_not_before or 0, day.replan_not_before or 0)
        trip_anchors(day, dates, request.hotel_plan, request.departure)
        last_day = index == len(dates) - 1
        buffer, exit_minutes = departure_budget(request.departure, request.departure_time, request.transportation) if last_day else (0, 0)
        # With a hub, the generic transfer allowance is used only when the last stop has no coordinates.
        fallback = POLICY["departure"][request.departure.method]
        slots.append(DaySlot(
            day, start, end, day_date in indoor_dates, limit=day.schedule_stop_limit or 100, terminal_buffer=buffer,
            required_meals=set(plan.required_meals),
            default_exit_minutes=(fallback["total"] - fallback["buffer"]) if day.departure_hub else exit_minutes,
            terminal_mode=departure_mode(request.departure, request.transportation),
            departure_time=request.departure_time if last_day else None,
        ))
    return slots


def is_legacy_weather_exclusion(reason: str) -> bool:
    return reason.endswith("的天气条件不适合该地点")


def apply_card_selection(
    plan: TripPlan, request: TripRequest, indoor_dates: set[str], forecasts: list[WeatherInfo] | None = None,
) -> TripPlan:
    validate_anchors(request.city, request.hotel_plan, request.departure)
    if not request.selected_places:
        return plan

    plan.required_meals = requested_meals(request.free_text_input or "")
    plan.daily_hours = request.daily_hours
    plan.itinerary_pace = request.itinerary_pace
    matches = {}
    for day in plan.days:
        for item in [*day.attractions, *day.meals]:
            if outside_destination(request.city, item.name, item.address or "", item.location):
                continue
            matches.setdefault(_key(item.name), (item, day.date))

    slots = _slots(plan, request, indoor_dates)
    starts, limits, constraints, less_walking = _constraints(request, plan.schedule_constraints)
    weather_rules = {row["date"]: row for row in policies(request, forecasts or [])}
    for slot in slots:
        rule = weather_rules[slot.day.date]
        slot.prefer_indoor = rule["prefer_indoor"]
        if rule["avoid_cycling"] and slot.day.transportation != "自驾":
            slot.day.transportation = "地铁、公交优先；必要时正规出租车，缩短露天步行"
    plan.schedule_constraints = {}
    plan.applied_requirements = []
    for index, slot in enumerate(slots, 1):
        if starts.get(index, 0) > slot.start:
            slot.day.schedule_not_before = starts[index]
            slot.start = starts[index]
            plan.applied_requirements.append(f"第 {index} 天 {slot.start // 60:02d}:{slot.start % 60:02d} 后出发")
        if index in limits:
            slot.day.schedule_stop_limit = limits[index]
            slot.limit = limits[index]
            plan.applied_requirements.append(f"第 {index} 天最多 {slot.limit} 个地点")
        if less_walking and slot.day.transportation != "自驾":
            slot.day.transportation = "地铁、公交优先，缩短步行"
    if less_walking:
        plan.applied_requirements.append("相近地点集中安排，减少步行转场")
    dates = {slot.day.date for slot in slots}
    excluded = {_key(name) for name in request.excluded_places}
    candidates = []
    plan.unscheduled_places = []
    plan.travel_deferred = []
    plan.weather_conflicts = []
    weather = {forecast.date: forecast for forecast in forecasts or []}
    plan.map_selection = []
    for card in request.selected_places:
        name = card.get("name")
        if not isinstance(name, str) or not name.strip() or _key(name) in excluded:
            continue
        excluded.add(_key(name))
        address = card.get("address") or (card.get("description") if card.get("source_type") == "amap" else "")
        if outside_destination(
            request.city, name, str(address or ""),
            declared_city=str(card.get("city") or ""),
        ):
            continue
        match, suggested_date = matches.get(_key(name), (None, None))
        item = _card_item(card, match)
        if isinstance(item, Attraction):
            item.must_visit = bool(card.get("must_visit")) or _key(item.name) in constraints or _is_required_name(item.name, request, {})
        plan.map_selection.append(SelectedMapPlace(
            name=item.name, source_url=str(card.get("source_url") or ""), location=card_location(card),
            stop=item,
        ))
        event_dates = _event_dates(card, dates)
        if not event_dates:
            plan.unscheduled_places.append(UnscheduledPlace(name=item.name, reason="活动日期与旅行日期不重合或尚未确认",
                                                             visit_duration=duration_of(item)))
            continue
        preferred = card.get("preferred_date")
        requested_day, earliest = constraints.get(_key(name), (0, 0))
        if is_night_activity(item) or (isinstance(item, Attraction) and wants_night(request) and NIGHTLIFE.search(item.name)):
            earliest = max(earliest, NIGHT_START)
        fixed_date = preferred or (slots[requested_day - 1].day.date if requested_day else None)
        item.preferred_date = fixed_date
        item.required_date = fixed_date if requested_day and not preferred else None
        item.earliest_start = earliest or None
        if fixed_date and fixed_date not in event_dates:
            if item.required_date:
                plan.unscheduled_places.append(UnscheduledPlace(name=item.name, reason=f"要求的 {fixed_date} 不在活动日期内",
                                                                 visit_duration=duration_of(item)))
                continue
            plan.applied_requirements.append(f"「{item.name}」优先日期 {fixed_date} 不可用，已尝试其他日期。")
            fixed_date = None
        if fixed_date:
            event_dates = {fixed_date}
        duration = duration_of(item)
        fitting = [slot for slot in slots if slot.day.date in event_dates]
        unsuitable = []
        if isinstance(item, Attraction) and not is_indoor(item, request.city):
            unsuitable = [slot for slot in fitting if slot.indoor_only]
            fitting = [slot for slot in fitting if not slot.indoor_only]
        if item.required_date or earliest:
            detail = f"{item.required_date} " if item.required_date else ""
            if earliest:
                detail += f"{_clock(earliest)} 后"
            plan.applied_requirements.append(f"「{item.name}」的时间要求：{detail.strip()}")
        candidates.append((item, fitting, unsuitable, duration, suggested_date, fixed_date, earliest))

    allowed_dates = {item.name: {slot.day.date for slot in fitting} for item, fitting, *_ in candidates}
    candidate_count = len(candidates)
    eligible = [candidate for candidate in candidates if candidate[1]]
    capacities = [
        _activity_capacity(slot, [item.location for item, *_ in eligible
                                  if slot.day.date in allowed_dates[item.name] and item.location])
        for slot in slots
    ]
    available_minutes = sum(capacities)
    total_minutes = sum(duration for _, _, _, duration, *_ in eligible) + TRANSFER * max(0, len(eligible) - len(slots))
    for slot, capacity in zip(slots, capacities):
        slot.target_minutes = total_minutes * capacity / available_minutes
        fitting_count = sum(slot.day.date in allowed_dates[item.name] for item, *_ in eligible)
        minimum = 2 if capacity >= 180 and len(eligible) >= 2 * len(slots) else 1
        slot.minimum_stops = min(minimum, slot.limit, fitting_count)

    def priority(candidate):
        item, fitting, _, duration, _, fixed_date, earliest = candidate
        return not getattr(item, "must_visit", False), not fixed_date, len(fitting), -earliest, isinstance(item, Meal), -duration

    # Place date-constrained visits first. Within each priority group, establish
    # geographically distinct stops early so every usable day can form a cluster.
    candidates.sort(key=priority)
    pending = []
    while candidates:
        first_priority = priority(candidates[0])[:5]
        group = [candidate for candidate in candidates if priority(candidate)[:5] == first_priority]
        seeds = [slot.entries[0][0].location for slot in slots if slot.entries]
        candidate = max(group, key=lambda row: min((_distance(row[0].location, point) for point in seeds), default=0))
        candidates.remove(candidate)
        item, fitting, unsuitable, duration, suggested_date, fixed_date, earliest = candidate
        ranked = []
        for slot in fitting:
            entry = _entry_on_day(slot, slot.entries, item, duration, earliest)
            entries = [*slot.entries, entry]
            options = _route_options(slot, entries)
            if not options:
                continue
            previous = _route_options(slot, slot.entries)[0][0]
            travel = options[0][0]
            score = (travel - previous) * (1.25 if less_walking else 1)
            score += _load_cost(slot, entries, travel) - _load_cost(slot, slot.entries, previous)
            # When the balance is comparable, prefer the day with shorter hotel commutes.
            ranked.append(((_known_opening_conflicts(slot, entries, options[0][2]), bool(slot.entries), len(slot.entries) >= slot.minimum_stops, score,
                            slot.day.date != suggested_date, slot.day.day_index), slot, entry))
        if not ranked:
            if isinstance(item, Attraction) and item.must_visit:
                shortened = []
                for slot in fitting:
                    entry = _entry_on_day(slot, slot.entries, item, duration, earliest)
                    compact = compact_entry(slot, slot.entries, entry)
                    if compact:
                        shortened.append((slot, compact))
                if shortened:
                    slot, compact = max(shortened, key=lambda row: row[1][1])
                    slot.entries.append(compact)
                    continue
            pending.append((item, fitting, unsuitable, duration, fixed_date, earliest))
            continue
        _, slot, entry = min(ranked, key=lambda row: row[0])
        slot.entries.append(entry)

    if len(slots) <= 7 and candidate_count <= 24:
        _improve_days(slots, allowed_dates)
    for item, fitting, unsuitable, duration, fixed_date, earliest in pending:
        entries = [(slot, _entry_on_day(slot, slot.entries, item, duration, earliest)) for slot in fitting]
        open_slot = next(((slot, entry) for slot, entry in entries if _schedule(slot, [*slot.entries, entry])), None)
        if open_slot:
            slot, entry = open_slot
            slot.entries.append(entry)
            continue
        for slot, entry in entries:
            compact = compact_entry(slot, slot.entries, entry)
            if compact:
                slot.entries.append(compact)
                plan.applied_requirements.append(f"「{item.name}」安排了约 {compact[1]} 分钟的精简游览。")
                break
        else:
            conflict_dates = [slot.day.date for slot in unsuitable
                              if _schedule(slot, [*slot.entries, _entry_on_day(slot, slot.entries, item, duration, earliest)])]
            if isinstance(item, Attraction) and conflict_dates:
                plan.weather_conflicts.append(WeatherConflict(
                    name=item.name, attraction=item, dates=sorted(conflict_dates), earliest=earliest,
                    reason=weather_reason(item, conflict_dates, weather),
                ))
                continue
            reason = capacity_reason(((slot, slot.entries) for slot in fitting), duration)
            plan.unscheduled_places.append(UnscheduledPlace(name=item.name, reason=reason, visit_duration=duration))
            if fitting:
                plan.travel_deferred.append(DeferredStop(date=fitting[0].day.date, stop=item))

    for slot in slots:
        _schedule(slot, slot.entries, assign=True)
    plan.city = request.city
    plan.start_date = slots[0].day.date
    plan.end_date = slots[-1].day.date
    plan.days = [slot.day for slot in slots]
    return plan


def apply_weather_decisions(
    plan: TripPlan, decisions: dict[str, str], catalog: list[dict], *, allow_partial: bool = False,
) -> TripPlan:
    if not plan.days:
        raise ValueError("行程没有可安排的日期")
    request = trip_schedule_request(plan)
    indoor_dates = {rule["date"] for rule in policies(request, plan.weather_info) if rule["indoor_only"]}
    weather = {forecast.date: forecast for forecast in plan.weather_info}
    conflicts = {item.name: item for item in plan.weather_conflicts}
    cards = {_key(card["name"]): card for card in catalog}
    for item in plan.unscheduled_places:
        if not is_legacy_weather_exclusion(item.reason) or item.name in conflicts:
            continue
        card = cards.get(_key(item.name), {"name": item.name})
        attraction = _card_item(card, None)
        if isinstance(attraction, Attraction):
            allowed = _event_dates(card, {day.date for day in plan.days})
            conflicts[item.name] = WeatherConflict(
                name=item.name, attraction=attraction, dates=sorted(allowed),
                reason=weather_reason(attraction, sorted(allowed & indoor_dates), weather),
            )
    if not decisions or not decisions.keys() <= conflicts.keys() or (not allow_partial and decisions.keys() != conflicts.keys()):
        raise ValueError("请为每个待确认的地点选择保留或排除")

    slots = _slots(plan, request, indoor_dates)
    days = {day.date: day for day in plan.days}
    for slot in slots:
        slot.day = days[slot.day.date]
        for item in filter(is_real_stop, [*slot.day.attractions, *slot.day.meals]):
            duration = duration_of(item)
            slot.entries.append((item, duration, _minutes(item.start_time) if item.start_time else 0))

    excluded = {name for name, choice in decisions.items() if choice == "exclude"}
    plan.unscheduled_places = [item for item in plan.unscheduled_places if item.name not in decisions]
    for conflict in sorted((conflicts[name] for name in decisions), key=lambda item: len(item.dates)):
        name = conflict.name
        if name in excluded:
            plan.unscheduled_places.append(UnscheduledPlace(name=name, reason="已按你的选择因天气排除"))
            continue
        duration = max(30, conflict.attraction.visit_duration)
        entry = (conflict.attraction, duration, conflict.earliest or 0)
        available = [
            slot for slot in slots if slot.day.date in conflict.dates and _schedule(slot, [*slot.entries, entry])
        ]
        if not available:
            plan.unscheduled_places.append(UnscheduledPlace(name=name, reason="已选择保留，可用活动时间不足"))
            continue
        slot = min(available, key=lambda day: (day.indoor_only, len(day.entries), day.day.date))
        slot.entries.append(entry)
        _schedule(slot, slot.entries, assign=True)
        forecast = weather.get(slot.day.date)
        if (slot.indoor_only or (forecast and "雨" in forecast.day_weather)) and not is_indoor(conflict.attraction, plan.city):
            advice = f"{name}已按你的选择保留；出发前核对天气、开放情况和现场预警。"
            slot.day.weather_advice = " ".join(filter(None, (slot.day.weather_advice, advice)))

    plan.weather_decisions.update(decisions)
    plan.travel_deferred = [row for row in plan.travel_deferred if row.stop.name not in excluded]
    plan.weather_conflicts = [row for name, row in conflicts.items() if name not in decisions]
    plan.map_selection = [item for item in plan.map_selection if item.name not in excluded]
    if plan.priced_selection is not None:
        plan.priced_selection = [item for item in plan.priced_selection if item.name not in excluded]
    from .plan_costs import reconcile_costs
    return reconcile_costs(plan)


def trip_schedule_request(plan: TripPlan, transportation: str | None = None) -> TripRequest:
    return TripRequest(
        city=plan.city, start_date=plan.start_date, end_date=plan.end_date, travel_days=len(plan.days),
        arrival_time=plan.arrival_time, departure_time=plan.departure_time,
        hotel_plan=plan.hotel_plan, departure=plan.departure,
        daily_hours=plan.daily_hours, itinerary_pace=plan.itinerary_pace,
        transportation=transportation or plan.days[0].transportation,
        accommodation=plan.days[0].accommodation,
    )


def duration_of(item: Attraction | Meal) -> int:
    return item.visit_duration or visit_minutes("美食" if isinstance(item, Meal) else item.category)


def _existing_entries(day, reorder):
    ordered = sorted(filter(is_real_stop, [*day.attractions, *day.meals]), key=lambda item: (
        max(_minutes(item.start_time) if item.start_time else 0, item.earliest_start or 0),
        item.start_time or "",
    ))
    meals = {"breakfast": 0, "lunch": 660, "dinner": 1020, "snack": 0}
    return [(item, duration_of(item), max(
        item.earliest_start or 0,
        (meals.get(item.type, 0) if isinstance(item, Meal) else 0) if reorder
        else _minutes(item.start_time) if item.start_time else 0,
    )) for item in ordered]


def _route_pairs(slot, entries):
    mode = travel_mode(slot.day.transportation)
    start = slot.first_location or (slot.day.start_hotel.location if slot.day.start_hotel and not slot.already_started else None)
    points = [start, *(row[0].location for row in entries)]
    connections = [route_key(origin, target, mode) for origin, target in zip(points, points[1:])]
    terminal = []
    # Include a fallback endpoint if the final visit has to be removed.
    terminal_origins = points[-2:][::-1] if entries else points
    if slot.day.departure_hub:
        terminal.extend(route_key(
            origin, slot.day.departure_hub.location, slot.terminal_mode, prefer_subway=True,
            travel_date=slot.day.date if slot.terminal_route_time else None, travel_time=slot.terminal_route_time,
        ) for origin in terminal_origins)
    elif slot.day.end_hotel:
        terminal.extend(route_key(origin, slot.day.end_hotel.location, mode) for origin in terminal_origins)
    return [*connections[:1], *terminal[:1], *connections[1:], *terminal[1:]]


async def refresh_plan_timing(plan: TripPlan, *, reorder=False, transportation=None, mutable_after=None, edit_dates=None, affected_dates=None) -> TripPlan:
    """Apply the confirmed transfer times before returning or saving a plan."""
    from .plan_costs import reconcile_costs

    if not plan.days:
        return plan
    request = trip_schedule_request(plan, transportation)
    validate_anchors(plan.city, plan.hotel_plan, plan.departure)
    reviewed = []
    overruns = {}
    deferred = {row.stop.name: row for row in plan.travel_deferred}
    planned_names = {item.name for day in plan.days for item in [*day.attractions, *day.meals] if is_real_stop(item)}
    indoor_dates = {rule["date"] for rule in policies(request, plan.weather_info) if rule["indoor_only"]}
    scope = edit_dates if edit_dates is not None else affected_dates
    for index, (day, slot) in enumerate(zip(plan.days, _slots(plan, request, set()))):
        if scope is not None and day.date not in scope:
            # Preserve the existing schedule when only another date was edited.
            # Older saved plans may lack advisory metadata for an unchanged stop.
            if affected_dates is not None and not day.schedule_locked:
                for item in day.attractions:
                    if item.status != "visited" and item.start_time and item.opening_hours and not item.opening_warning:
                        item.opening_warning = _opening_warning(item, day.date, _minutes(item.start_time), duration_of(item))
            continue
        if day.schedule_locked or (mutable_after and day.date < mutable_after):
            continue
        if index and plan.days[index - 1].schedule_locked and plan.days[index - 1].end_hotel:
            slot.day.start_hotel = plan.days[index - 1].end_hotel
        for field in ("start_hotel", "end_hotel", "departure_hub"):
            setattr(day, field, getattr(slot.day, field))
        slot.day = day
        if day.schedule_start and not reorder:
            slot.start = max(slot.start, _minutes(day.schedule_start))
        frozen_attractions = [item for item in day.attractions if item.status == "visited"]
        frozen_meals = [item for item in day.meals if item.status == "visited" and is_real_stop(item)]
        slot.completed_meals.update(item.type for item in frozen_meals)
        fixed = sorted([*frozen_attractions, *frozen_meals], key=lambda item: item.start_time or "")
        entries = [row for row in _existing_entries(day, reorder) if row[0] not in fixed]
        if fixed:
            slot.first_location = fixed[-1].location
            slot.already_started = True
            slot.start = max(slot.start, max(_minutes(item.start_time) + duration_of(item)
                                             for item in fixed if item.start_time) if any(item.start_time for item in fixed) else 0)
        if reorder and not edit_dates:
            for name, row in deferred.items():
                if row.date != day.date or name in planned_names:
                    continue
                choice = plan.weather_decisions.get(name)
                if choice == "exclude" or (day.date in indoor_dates and isinstance(row.stop, Attraction)
                                            and choice != "keep" and not is_indoor(row.stop, plan.city)):
                    continue
                entry = _entry_on_day(slot, entries, row.stop, duration_of(row.stop), row.stop.earliest_start or 0)
                if _schedule(slot, [*entries, entry]):
                    entries.append(entry)
                    planned_names.add(name)
        if day.departure_hub and slot.departure_time and slot.terminal_mode == "transit":
            origin = entries[-1][0].location if entries else slot.first_location or (day.start_hotel.location if day.start_hotel else None)
            expected = estimate_minutes(origin, day.departure_hub.location, "transit", unknown=slot.default_exit_minutes)
            slot.terminal_route_time = _clock(_minutes(slot.departure_time) - slot.terminal_buffer - expected)
        shortlist = []
        if reorder:
            for _, _, steps, *_ in _route_options(slot, entries, count=3):
                shortlist.append([entries[index] for index, _ in steps if index >= 0])
        reviewed.append((slot, entries, shortlist, frozen_attractions, frozen_meals))

    needs_live_routes = bool(plan.departure.hub or plan.hotel_plan.hotel or plan.hotel_plan.nights or
                             any(place.location for place in plan.map_selection))
    needs_live_routes = needs_live_routes or bool(edit_dates)
    def candidate_legs():
        # Start with the current routes across all dates, then quote alternatives.
        for layer in zip_longest(*(_route_pairs(slot, entries) for slot, entries, *_ in reviewed)):
            yield from layer
        for slot, _, shortlist, *_ in reviewed:
            for option in shortlist:
                yield from _route_pairs(slot, option)

    requested_keys = dict.fromkeys(key for key in candidate_legs() if key) if needs_live_routes else {}
    routes = await fetch_route_minutes(plan.city, requested_keys) if requested_keys else {}
    for slot, entries, shortlist, frozen_attractions, frozen_meals in reviewed:
        slot.routes = routes
        day = slot.day
        saved_outbound = day.hotel_outbound
        day.route_saved_minutes = 0
        scored = []
        if reorder and shortlist:
            scored = [(result[0][0], result[0][1], index, option) for index, option in enumerate(shortlist)
                      if (result := _route_options(slot, option, ordered=True))]
            baseline = _route_options(slot, entries, ordered=True)
            if scored:
                cost, _, _, alternative = min(scored)
                if not baseline or baseline[0][0] >= cost:
                    entries = alternative
                if baseline:
                    day.route_saved_minutes = max(0, baseline[0][0] - cost)
        ordered = not reorder or bool(scored)
        while not _schedule(slot, entries, assign=True, ordered=ordered):
            if edit_dates:
                terminal = day.departure_hub or day.end_hotel
                for item, duration, _ in entries:
                    if item.pinned_start is None:
                        continue
                    travel = 0
                    if terminal:
                        travel, _ = transfer_minutes(
                            item.location, terminal.location,
                            slot.terminal_mode if day.departure_hub else travel_mode(day.transportation),
                            slot.routes, unknown=slot.default_exit_minutes if day.departure_hub else TRANSFER,
                            prefer_subway=bool(day.departure_hub),
                            travel_date=day.date if slot.terminal_route_time else None, travel_time=slot.terminal_route_time,
                        )
                    if item.pinned_start + duration > slot.end - travel:
                        label = "返程" if slot.departure_time else "回酒店" if day.end_hotel else "当日结束"
                        raise ValueError(f"「{item.name}」晚于{label}截止时间，按当前路线需在 {_clock(slot.end-travel)} 前结束游览。")
            if edit_dates or any(row[0].pinned_start is not None for row in entries):
                raise ValueError(f"{day.date} 无法同时满足游览、用餐、转场和返程时间，请错开已锁定地点或更换日期。")
            # Protect explicit selections and meals when removing an overrun.
            index = max(range(len(entries)), key=lambda i: (
                not getattr(entries[i][0], "must_visit", False), not entries[i][0].preferred_date, not isinstance(entries[i][0], Meal), i,
            ))
            item, *_ = entries[index]
            fewer = entries[:index] + entries[index + 1:]
            core = getattr(item, "must_visit", False)
            shorter = compact_required_visit(slot, entries, index, ordered=ordered) if core else (
                compact_entry(slot, fewer, entries[index]) if reorder else None
            )
            if shorter:
                entries = [*entries[:index], shorter, *entries[index + 1:]] if core else [*fewer, shorter]
                if not core:
                    ordered = False
                note = f"「{item.name}」安排了约 {shorter[1]} 分钟的精简游览。"
                if note not in plan.applied_requirements:
                    plan.applied_requirements.append(note)
                continue
            entries = fewer
            deferred[item.name] = overruns[item.name] = DeferredStop(date=day.date, stop=item)
            if not any(row.name == item.name for row in plan.unscheduled_places):
                reason = capacity_reason([(slot, entries)], duration_of(item))
                plan.unscheduled_places.append(UnscheduledPlace(name=item.name, reason=reason, visit_duration=duration_of(item)))
        restored = {item.name for item, *_ in entries} & deferred.keys()
        if restored:
            plan.unscheduled_places = [row for row in plan.unscheduled_places if row.name not in restored]
            for name in restored:
                deferred.pop(name, None)
        slot.entries = entries
        if frozen_attractions or frozen_meals:
            day.attractions[:0] = frozen_attractions
            day.meals[:0] = frozen_meals
            day.hotel_outbound = saved_outbound
        if day.departure_hub and day.departure_transfer and day.departure_transfer.start_time == "00:00":
            note = "返程当天无法在当前时段内完成返程，请核对离开时间与前往枢纽的安排。"
            if note not in day.weather_advice:
                day.weather_advice = " ".join(filter(None, (day.weather_advice, note)))
    # Retry overflowing flexible stops across mutable days. Quote the missing legs
    # for the proposed orders in one bounded, request-local batch.
    alternatives = {}
    missing = {}
    staged = {slot.day.date: slot.entries for slot, *_ in reviewed}
    for name, row in overruns.items():
        item = row.stop
        if item.required_date or item.preferred_date:
            continue
        choices = []
        for slot, *_ in reviewed:
            target = slot.day.date
            if target == row.date:
                continue
            if isinstance(item, Attraction):
                if (item.event_start and target < item.event_start) or (item.event_end and target > item.event_end):
                    continue
                if target in indoor_dates and not is_indoor(item, plan.city) and plan.weather_decisions.get(name) != "keep":
                    continue
            old = staged[target]
            entry = _entry_on_day(slot, old, item, duration_of(item), item.earliest_start or 0)
            entries = [*old, entry]
            options = _route_options(slot, entries)
            if options:
                cost, cursor, steps, *_ = options[0]
                order = [entries[index] for index, _ in steps if index >= 0]
                choices.append(((target < row.date, len(old), cost, cursor), slot, order))
        if choices:
            choices.sort(key=lambda choice: choice[0])
            alternatives[name] = [slot for _, slot, _ in choices]
            _, slot, order = choices[0]
            staged[slot.day.date] = order
            for _, candidate_slot, candidate_order in choices:
                if needs_live_routes:
                    missing.update(dict.fromkeys(key for key in _route_pairs(candidate_slot, candidate_order)
                                                 if key and key not in requested_keys))

    if missing:
        try:
            routes.update(await asyncio.wait_for(fetch_route_minutes(plan.city, missing), timeout=0.65))
        except TimeoutError:
            pass

    revised = set()
    for name, slots in alternatives.items():
        item = overruns[name].stop
        for slot in slots:
            entry = _entry_on_day(slot, slot.entries, item, duration_of(item), item.earliest_start or 0)
            entries = [*slot.entries, entry]
            if _schedule(slot, entries):
                slot.entries = entries
                revised.add(slot.day.date)
                deferred.pop(name, None)
                plan.unscheduled_places = [row for row in plan.unscheduled_places if row.name != name]
                break

    for slot, _, _, frozen_attractions, frozen_meals in reviewed:
        day = slot.day
        if day.date not in revised:
            continue
        saved_outbound = day.hotel_outbound
        _schedule(slot, slot.entries, assign=True)
        if frozen_attractions or frozen_meals:
            day.attractions[:0] = frozen_attractions
            day.meals[:0] = frozen_meals
            day.hotel_outbound = saved_outbound

    plan.travel_deferred = list(deferred.values())
    night_stops = [(day, item) for day in plan.days for item in day.attractions if item.earliest_start is not None and item.earliest_start >= NIGHT_START and (is_night_activity(item) or item.must_visit)]
    if night_stops:
        actual = "；".join(f"{day.date} {item.start_time}–{_clock(_minutes(item.start_time) + item.visit_duration)}「{item.name}」" for day, item in night_stops if item.start_time)
        if actual:
            prefix = "【夜景实际安排】"
            previous = [line for line in plan.overall_suggestions.splitlines() if not line.startswith(prefix)]
            plan.overall_suggestions = "\n".join([f"{prefix}{actual}，具体开放或演出时段出发前确认。", *previous])
    # The model may have described a longer visit before the final time fit.
    # Show the actual shortened time instead of keeping an obsolete claim.
    for day in plan.days:
        for item in day.attractions:
            if item.must_visit and item.schedule_warning:
                note = f"核心景点「{item.name}」保留在{day.date} {item.start_time}，游览约 {item.visit_duration} 分钟，午晚餐独立安排。"
                plan.applied_requirements = [row for row in plan.applied_requirements if item.name not in row]
                plan.applied_requirements.append(note)
                prefix = f"【核心景点调整】{item.name}"
                actual = f"{prefix}按最终日程为 {day.date} {item.start_time}–{_clock(_minutes(item.start_time) + item.visit_duration)}。{item.schedule_warning}"
                previous = [line for line in plan.overall_suggestions.splitlines() if not line.startswith(prefix)]
                plan.overall_suggestions = "\n".join([actual, *previous])
    return reconcile_costs(plan)


async def adjust_visit(change):
    plan = change.plan.model_copy(deep=True)
    target = next((day for day in plan.days if day.date == change.date.isoformat()), None)
    if change.meal_duration is not None:
        kind = change.uid.removeprefix("meal:")
        meal = next((item for item in target.meals if item.placeholder and item.type == kind), None) if target else None
        if not meal or kind not in MEAL_LABELS or change.uid != f"meal:{kind}":
            raise ValueError("未找到该日的用餐安排。")
        if target.schedule_locked or meal.status == "visited":
            raise ValueError("已完成的行程不能调整。")
        target.meal_overrides[kind] = change.meal_duration
        updated = await refresh_plan_timing(plan, reorder=True, edit_dates={target.date})
        if not any(item.placeholder and item.type == kind and item.visit_duration == change.meal_duration
                   for item in target.meals):
            raise ValueError("用餐时长与当日安排冲突，请缩短用餐时间。")
        return {"plan": updated, "hours_verified": False, "opening_hours": None}
    matches = [(day, stop) for day in plan.days for stop in [*day.attractions, *day.meals]
               if is_real_stop(stop) and stop.place_uid == change.uid]
    if len(matches) != 1 or not target:
        raise ValueError("未找到对应地点或日期。")
    source, stop = matches[0]
    if source.schedule_locked or target.schedule_locked or stop.status == "visited":
        raise ValueError("已完成的行程不能调整。")
    if isinstance(stop, Attraction):
        if (stop.event_start and stop.event_start > target.date) or (stop.event_end and stop.event_end < target.date):
            raise ValueError("所选日期不在活动举办期间。")
        if source != target and plan.weather_decisions.get(stop.name) != "keep" and not is_indoor(stop, plan.city):
            if any(rule["indoor_only"] and rule["date"] == target.date
                   for rule in policies(trip_schedule_request(plan), plan.weather_info)):
                raise ValueError("当天的天气限制户外活动，请选择其他日期。")
    if not stop.opening_hours and plan.city.rstrip("市") == "上海":
        from .shanghai_snapshot import get_cached_cards_by_name
        cached = await asyncio.to_thread(get_cached_cards_by_name, {stop.name})
        card = cached.get(stop.name)
        if card and card["name"] == stop.name:
            stop.opening_hours = card.get("opening_hours")
    ranges = _opening_ranges(stop, target.date, (change.end or 0) - (change.start or 0))
    if ranges == [(0, 0)] and isinstance(stop, Meal):
        raise ValueError("所选日期闭馆或不营业。")
    start, end = change.start, change.end
    if (start is None) != (end is None):
        raise ValueError("请同时选择开始与结束时间。")
    if start is not None:
        if end - start < 30:
            raise ValueError("游览时间至少为 30 分钟。")
        if ranges and isinstance(stop, Meal) and not any(a <= start and end <= b for a, b in ranges):
            raise ValueError(f"超出开放时间（{stop.opening_hours}）。")
        for other in [*target.attractions, *target.meals]:
            pin = other.pinned_start
            if other is not stop and pin is not None and pin < end and pin + duration_of(other) > start:
                raise ValueError(f"与已锁定的「{other.name}」时间冲突。")
        stop.visit_duration = end - start
        if isinstance(stop, Meal):
            stop.type = "lunch" if 660 <= start <= 810 else "dinner" if 1020 <= start <= 1170 else "snack"
    if source is not target:
        collection = "meals" if isinstance(stop, Meal) else "attractions"
        getattr(source, collection).remove(stop)
        getattr(target, collection).append(stop)
    stop.pinned_start = start
    stop.earliest_start = None
    stop.required_date = stop.preferred_date = target.date
    updated = await refresh_plan_timing(plan, reorder=True, edit_dates={source.date, target.date})
    return {"plan": updated, "hours_verified": bool(ranges) and not stop.opening_warning, "opening_hours": stop.opening_hours}
