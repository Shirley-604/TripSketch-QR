"""动态重规划服务。

冻结锚点之前已经完成的行程与已去地点，只把剩余未去地点和新添加地点
重新安排到锚点之后的日期；模型输出后做确定性校验，保证已旅游部分不被改动。
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any, Awaitable, Callable

from ..models.schemas import (
    Attraction,
    DayPlan,
    DeferredStop,
    Location,
    Meal,
    PricedSelection,
    UnscheduledPlace,
    WeatherConflict,
    ReplanRequest,
    SelectedMapPlace,
    TripPlan,
    TripRequest,
    PLACE_STATUS_SKIPPED,
    PLACE_STATUS_VISITED,
    SKIPPED_REMOVE,
)
from .destination_scope import city_key, has_foreign_reference, outside_destination
from .llm_service import LLMService, get_llm_service
from .schedule_policy import POLICY, TRANSFER, visit_minutes
from .selected_itinerary import (
    _card_item, _entry_on_day, _event_dates, _improve_days, _schedule, _slots, capacity_reason, card_location,
    compact_entry, compact_required_visit, duration_of, refresh_plan_timing, requested_meals, trip_schedule_request,
)
from .travel_timing import distance_km
from .weather_policy import is_indoor, policies, weather_reason

# 每日可活动窗口与默认时间预算（分钟）。
_DAY_START_MIN = POLICY["dayStart"]

logger = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]

REPLAN_SYSTEM_PROMPT = """你是严谨的旅行重规划专家。
用户正在旅途中，已经完成的行程是只读的，绝对不能修改、删除或重新输出。
你只能在给定的剩余日期与时间预算内，重新安排候选地点。
要求：
1. 只输出一个合法 JSON 对象，不要 Markdown 代码块或额外解释。
2. 每个候选地点最多安排一次，不得虚构候选之外的地点。
3. 给候选地点提供日期和先后顺序建议。时间预算供参考，最终会按转场和营业时间另行核验。
4. 结合距离、类别、开放时间、行程节奏和天气安排，减少跨区折返。
5. 只返回候选原名和日期，不生成餐饮占位、城市切换或额外建议。
6. 输出结构：{"days":[{"date":"YYYY-MM-DD","attractions":[{"name":"地点名"}],"meals":[]}],"dropped":[{"name":"候选原名","reason":"时间不足"}]}
7. reason 只能是：时间不足、转场时间、营业时段、天气。
"""

REPAIR_SYSTEM_PROMPT = """你是旅行重规划 JSON 修复器。
请根据校验错误修复重规划结果，只输出完整、合法的 JSON 对象，
不得输出 Markdown、解释文字，且不得改动只读的已完成行程。
"""


class ReplanContext:
    """一次重规划拆分出的结构化中间结果。"""

    def __init__(self) -> None:
        self.plan: TripPlan | None = None
        self.frozen_days: list[DayPlan] = []
        self.anchor_day: DayPlan | None = None
        self.anchor_frozen: list[Attraction] = []
        self.frozen_attractions: dict[str, list[Attraction]] = {}
        self.anchor_budget: int = 0
        self.future_days: list[DayPlan] = []
        self.future_budgets: list[int] = []
        self.candidates: list[Attraction] = []
        self.frozen_names: set[str] = set()
        self.excluded_names: set[str] = set()
        self.new_map_places: list[SelectedMapPlace] = []
        self.new_prices: dict[str, Any] = {}
        self.meal_candidates: dict[str, Meal] = {}
        self.windows: dict[str, tuple[int, int]] = {}
        self.allowed_dates: dict[str, set[str]] = {}
        self.blocked: dict[str, str] = {}
        self.slots = {}
        self.frozen_meals: dict[str, list[Meal]] = {}
        self.removed_names: set[str] = set()


def _parse_hhmm(value: str | None) -> int:
    """把 HH:MM 解析为当天分钟数；非法时返回当日活动起点。"""
    if not value:
        return _DAY_START_MIN
    try:
        hour, minute = value.strip().split(":")[:2]
        parsed = int(hour) * 60 + int(minute)
    except (ValueError, TypeError):
        return _DAY_START_MIN
    return max(0, min(parsed, 24 * 60))


def ensure_uids(plan: TripPlan) -> None:
    """给缺少稳定标识的景点补 place_uid，用于勾选与重排。"""
    counter = 0
    for day in plan.days:
        for attraction in day.attractions:
            if not attraction.place_uid:
                attraction.place_uid = f"p{counter:04d}"
            counter += 1
        for index, meal in enumerate(day.meals):
            if meal.placeholder:
                continue
            if not meal.place_uid:
                meal.place_uid = f"m{day.day_index}-{index}"


def _new_place_to_attraction(raw: dict[str, Any], index: int) -> Attraction:
    """把卡片页新添加的地点转换为可参与重排的景点。"""
    category = str(raw.get("category") or "景点")
    return Attraction(
        name=str(raw.get("name", f"新地点{index}")),
        address=str(raw.get("address") or ""),
        location=card_location(raw) or Location(longitude=0, latitude=0),
        visit_duration=max(30, int(raw.get("visit_duration") or visit_minutes(category))),
        description=str(raw.get("description", "")),
        category=category,
        rating=raw.get("rating"),
        image_url=raw.get("image_url"),
        ticket_price=int(raw.get("ticket_price") or raw.get("estimated_cost") or 0),
        place_uid=f"new{index:04d}",
        status="pending",
        must_visit=bool(raw.get("must_visit")),
        preferred_date=raw.get("preferred_date"),
        event_start=raw.get("event_start"),
        event_end=raw.get("event_end"),
        opening_hours=raw.get("opening_hours"),
        tip=raw.get("avoidance_summary") or raw.get("tip"),
    )


def build_context(request: ReplanRequest) -> ReplanContext:
    """拆分冻结部分与候选池，并计算每个可调整日期的时间预算。"""
    plan = TripPlan.model_validate(request.plan)
    if not plan.required_meals:
        plan.required_meals = requested_meals(str(request.constraints.get("free_text_input") or ""))
    ensure_uids(plan)
    action_map = {action.place_uid: action for action in request.place_actions}

    ctx = ReplanContext()
    ctx.plan = plan
    candidate_names: set[str] = set()

    def exclude(item: Attraction | Meal, declared_city: str = "") -> bool:
        if outside_destination(plan.city, item.name, item.address or "", item.location, declared_city=declared_city):
            ctx.excluded_names.add(item.name)
            return True
        return False

    used_uids = {item.place_uid for day in plan.days for item in [*day.attractions, *day.meals]}

    def available_uid() -> str:
        index = len(used_uids)
        while f"new{index:04d}" in used_uids:
            index += 1
        uid = f"new{index:04d}"
        used_uids.add(uid)
        return uid

    def preferred(action) -> str | None:
        return action.target_date.isoformat() if action.target_date else None

    def collect(attraction: Attraction, day_date: str) -> None:
        action = action_map.get(attraction.place_uid)
        status = action.status if action else attraction.status or "pending"
        if status == PLACE_STATUS_VISITED:
            attraction.status = PLACE_STATUS_VISITED
            ctx.frozen_names.add(attraction.name)
            ctx.frozen_attractions.setdefault(day_date, []).append(attraction)
            return
        if status == PLACE_STATUS_SKIPPED and action and action.skipped_action == SKIPPED_REMOVE:
            ctx.removed_names.add(attraction.name)
            return
        if exclude(attraction) or attraction.name in ctx.frozen_names or attraction.name in candidate_names:
            return
        if status == PLACE_STATUS_SKIPPED and action:
            attraction.preferred_date = preferred(action)
            attraction.required_date = None
        attraction.status = "pending"
        candidate_names.add(attraction.name)
        ctx.candidates.append(attraction)

    if not plan.days:
        return ctx
    templates = {slot.day.date: slot for slot in _slots(plan, trip_schedule_request(plan), set())}
    anchor_seen = False
    for day in plan.days:
        if day.date < request.anchor_date or day.schedule_locked:
            # 锚点之前的整天全部冻结，原样保留。
            for attraction in day.attractions:
                attraction.status = PLACE_STATUS_VISITED
                ctx.frozen_names.add(attraction.name)
            ctx.frozen_names.update(meal.name for meal in day.meals)
            day.schedule_locked = True
            ctx.frozen_days.append(day)
            continue
        slot = templates[day.date]
        for field in ("start_hotel", "end_hotel", "departure_hub"):
            setattr(day, field, getattr(slot.day, field))
        slot.day = day
        ctx.slots[day.date] = slot
        day_start, day_end = slot.start, slot.end
        if not anchor_seen:
            anchor_seen = True
            ctx.anchor_day = day
            anchor_time = request.anchor_time if day.date == request.anchor_date else None
            anchor_minute = _parse_hhmm(anchor_time) if anchor_time else day_start
            start = max(anchor_minute, day_start)
            day.replan_not_before = anchor_minute if anchor_time else day.replan_not_before
            ctx.windows[day.date] = (start, day_end)
            for attraction in day.attractions:
                action = action_map.get(attraction.place_uid)
                status = action.status if action else attraction.status or "pending"
                if status == PLACE_STATUS_VISITED:
                    attraction.status = PLACE_STATUS_VISITED
                    ctx.anchor_frozen.append(attraction)
                    ctx.frozen_names.add(attraction.name)
                elif status == PLACE_STATUS_SKIPPED and action and action.skipped_action == SKIPPED_REMOVE:
                    ctx.removed_names.add(attraction.name)
                    continue
                elif not exclude(attraction) and attraction.name not in candidate_names and attraction.name not in ctx.frozen_names:
                    if status == PLACE_STATUS_SKIPPED and action:
                        attraction.preferred_date = preferred(action)
                        attraction.required_date = None
                    attraction.status = "pending"
                    candidate_names.add(attraction.name)
                    ctx.candidates.append(attraction)
            continue
        # 锚点之后的未来日期可整体重排。
        ctx.future_days.append(day)
        ctx.windows[day.date] = (day_start, day_end)
        ctx.future_budgets.append(0)
        for attraction in day.attractions:
            collect(attraction, day.date)

    # 餐饮默认保留原日；只有明确要求改期或移除的餐饮才变动。
    for day in [ctx.anchor_day, *ctx.future_days]:
        if day is None:
            continue
        if day.hotel and outside_destination(plan.city, day.hotel.name, day.hotel.address, day.hotel.location):
            day.hotel = None
        retained = []
        for meal in day.meals:
            if meal.placeholder:
                continue
            action = action_map.get(meal.place_uid)
            if (not action or action.status != PLACE_STATUS_VISITED) and exclude(meal):
                continue
            if (action and action.status == PLACE_STATUS_VISITED) or (not action and meal.status == PLACE_STATUS_VISITED):
                meal.status = "visited"
                ctx.frozen_meals.setdefault(day.date, []).append(meal)
                ctx.frozen_names.add(meal.name)
                continue
            if not action or action.status != PLACE_STATUS_SKIPPED:
                retained.append(meal)
                candidate_names.add(meal.name)
                continue
            if action.skipped_action == SKIPPED_REMOVE:
                ctx.removed_names.add(meal.name)
                continue
            if meal.name in candidate_names:
                continue
            item = _new_place_to_attraction(meal.model_dump(), len(ctx.candidates))
            item.place_uid = meal.place_uid
            item.category = "美食"
            item.preferred_date = preferred(action)
            meal.preferred_date = item.preferred_date
            meal.required_date = None
            item.visit_duration = duration_of(meal)
            ctx.meal_candidates[item.place_uid] = meal
            candidate_names.add(meal.name)
            ctx.candidates.append(item)
        day.meals = retained
        slot = ctx.slots[day.date]
        slot.start, slot.end = ctx.windows[day.date]
        completed = [*(ctx.anchor_frozen if day == ctx.anchor_day else ctx.frozen_attractions.get(day.date, [])),
                     *ctx.frozen_meals.get(day.date, [])]
        if completed:
            timed = [item for item in completed if item.start_time]
            if timed:
                recent = max(timed, key=lambda item: _parse_hhmm(item.start_time) + duration_of(item))
                slot.start = max(slot.start, _parse_hhmm(recent.start_time) + duration_of(recent))
                slot.first_location = recent.location
                slot.already_started = True
            elif completed:
                slot.already_started = True
                slot.first_location = completed[-1].location
            ctx.windows[day.date] = (slot.start, slot.end)
        slot.completed_meals.update(meal.type for meal in ctx.frozen_meals.get(day.date, []))
        reserved = sum(duration_of(meal) + TRANSFER for meal in retained)
        budget = max(0, slot.capacity - reserved)
        if day == ctx.anchor_day:
            ctx.anchor_budget = budget
        else:
            ctx.future_budgets[ctx.future_days.index(day)] = budget

    saved_stops = {row.name: row.stop for row in plan.map_selection if row.stop}
    saved_stops.update({row.name: row.attraction for row in plan.weather_conflicts})
    saved_stops.update({row.stop.name: row.stop for row in plan.travel_deferred})
    map_places = {row.name: row for row in plan.map_selection}
    prices = {row.name: row.price for row in [*plan.price_catalog, *(plan.priced_selection or [])]}
    legacy_names = {row.name for row in plan.unscheduled_places
                    if row.name not in saved_stops and plan.weather_decisions.get(row.name) != "exclude"}
    legacy_cards = {}
    if legacy_names and city_key(plan.city) == "上海":
        from .shanghai_snapshot import get_cached_cards_by_name
        legacy_cards = get_cached_cards_by_name(legacy_names)

    def add_stop(stop: Attraction | Meal) -> bool:
        if stop.name in ctx.frozen_names | ctx.removed_names | candidate_names or exclude(stop):
            return False
        stop = stop.model_copy(deep=True)
        stop.place_uid = available_uid()
        stop.status = "pending"
        stop.start_time = None
        if isinstance(stop, Meal):
            ctx.meal_candidates[stop.place_uid] = stop
            item = _new_place_to_attraction(stop.model_dump(), 0)
            item.place_uid = stop.place_uid
            item.category = "美食"
            item.visit_duration = duration_of(stop)
        else:
            item = stop
        candidate_names.add(item.name)
        ctx.candidates.append(item)
        return True

    retry_names = {row.name for row in plan.unscheduled_places} | {row.name for row in plan.weather_conflicts}
    excluded_by_weather = {row.name for row in plan.unscheduled_places if row.reason == "已按你的选择因天气排除"}
    unverified_events = {row.name for row in plan.unscheduled_places if "活动日期" in row.reason}
    for name in sorted(retry_names):
        action = action_map.get(f"unscheduled:{name}")
        if action and action.skipped_action == SKIPPED_REMOVE:
            ctx.removed_names.add(name)
            continue
        if name in excluded_by_weather or plan.weather_decisions.get(name) == "exclude" or (not ctx.windows and not action):
            continue
        stop = saved_stops.get(name)
        if stop is None:
            if name in unverified_events and name not in legacy_cards:
                continue
            card = {**legacy_cards.get(name, {}), "name": name}
            if map_place := map_places.get(name):
                card.update(source_url=map_place.source_url, location=map_place.location.model_dump() if map_place.location else card.get("location"))
            if price := prices.get(name):
                card["ticket_price"] = int(price.amount)
            stop = _card_item(card, None)
        if action:
            stop = stop.model_copy(update={"preferred_date": preferred(action), "required_date": None})
        add_stop(stop)

    for raw in request.new_places:
        if not isinstance(raw.get("name"), str) or not raw["name"].strip():
            continue
        stop = _card_item(raw, None)
        if exclude(stop, str(raw.get("city") or "")) or not add_stop(stop):
            continue
        plan.weather_decisions.pop(stop.name, None)  # Explicitly reselected after a previous exclusion.
        ctx.new_map_places.append(SelectedMapPlace(name=stop.name, source_url=str(raw.get("source_url") or ""),
                                                  location=card_location(raw), stop=stop))
        if raw.get("price_evidence"):
            ctx.new_prices[stop.name] = raw["price_evidence"]

    dates = set(ctx.windows)
    policy_request = TripRequest(
        city=plan.city, start_date=plan.start_date, end_date=plan.end_date, travel_days=len(plan.days),
        transportation=plan.days[0].transportation, accommodation=plan.days[0].accommodation,
    ) if plan.days else None
    bad_dates = {row["date"] for row in policies(policy_request, plan.weather_info) if row["confirm_outdoor"]} if policy_request else set()
    weather = {forecast.date: forecast for forecast in plan.weather_info}
    conflicts = {row.name: row for row in plan.weather_conflicts}
    for item in ctx.candidates:
        allowed = _event_dates(item.model_dump(), dates)
        if item.required_date:
            allowed = allowed & {item.required_date}
        if not allowed:
            if item.required_date and item.required_date not in dates:
                ctx.blocked[item.name] = f"要求的 {item.required_date} 已不在可调整日期内"
            else:
                ctx.blocked[item.name] = "活动日期与剩余行程不重合或尚未确认" if dates else "没有可调整的行程日期"
        elif item.category != "美食" and not is_indoor(item, plan.city):
            unsafe = allowed & bad_dates
            decision = plan.weather_decisions.get(item.name)
            if decision != "keep":
                allowed = allowed - unsafe  # _event_dates may return the shared date set.
            if not allowed and unsafe:
                if decision == "exclude":
                    ctx.blocked[item.name] = "已按你的选择因天气排除"
                else:
                    ctx.blocked[item.name] = "等待确认天气"
                    conflicts[item.name] = WeatherConflict(
                        name=item.name, attraction=item, dates=sorted(unsafe), reason=weather_reason(item, sorted(unsafe), weather),
                    )
        if allowed:
            conflicts.pop(item.name, None)
        ctx.allowed_dates[item.name] = allowed
    plan.weather_conflicts = list(conflicts.values())
    return ctx


def _build_user_prompt(ctx: ReplanContext, request: ReplanRequest) -> str:
    constraints = request.constraints or {}
    frozen_lines = [
        f"- {day.date}（只读）：" + "、".join(a.name for a in day.attractions)
        for day in ctx.frozen_days
    ]
    if ctx.anchor_day:
        prefix = "、".join(a.name for a in ctx.anchor_frozen) or "无"
        frozen_lines.append(
            f"- {ctx.anchor_day.date}（今天，已去部分只读）：{prefix}"
        )
    candidate_lines = [
        f"- {a.name}：类别 {a.category}，游览约 {a.visit_duration} 分钟，地址 {a.address or '待核实'}；可安排日期 {', '.join(sorted(ctx.allowed_dates[a.name])) or '无'}"
        for a in ctx.candidates
    ]
    slots: list[str] = []
    if ctx.anchor_day:
        slots.append(f"- {ctx.anchor_day.date}（今天剩余时间）：预算 {ctx.anchor_budget} 分钟")
    for day, budget in zip(ctx.future_days, ctx.future_budgets):
        slots.append(f"- {day.date}：预算 {budget} 分钟")
    weather = [
        f"- {w.get('date')}：{w.get('day_weather', '')} {w.get('day_temp', '')}"
        for w in request.plan.get("weather_info", [])
        if w.get("date", "") >= request.anchor_date
    ]
    return f"""目的地城市：{request.plan["city"]}。只安排本次目的地内的给定候选，出发地、返程地点以及已完成记录仅供参考。

已完成行程（只读，禁止修改）：
{chr(10).join(frozen_lines) or '无'}

待安排候选地点：
{chr(10).join(candidate_lines) or '无候选'}

可安排日期与时间预算：
{chr(10).join(slots)}

未来天气参考：
{chr(10).join(weather) or '暂无'}

旅行约束：
- 同行方式：{constraints.get('travel_companions', '个人旅行')}
- 行程节奏：{constraints.get('itinerary_pace', '适中')}
- 交通方式：{constraints.get('transportation', '公共交通')}
- 兴趣偏好：{constraints.get('preferences', [])}
- 额外要求：{constraints.get('free_text_input', '无')}
- 首日到达时间：{request.plan.get('arrival_time') or '未指定'}；返程离开时间：{request.plan.get('departure_time') or '未指定'}。仅在可用时段内安排，并预留往返车站或机场的交通时间。
"""


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if "```json" in cleaned:
        start = cleaned.find("```json") + 7
        end = cleaned.find("```", start)
        cleaned = cleaned[start:end].strip()
    elif "```" in cleaned:
        start = cleaned.find("```") + 3
        end = cleaned.find("```", start)
        cleaned = cleaned[start:end].strip()
    elif "{" in cleaned and "}" in cleaned:
        cleaned = cleaned[cleaned.find("{"): cleaned.rfind("}") + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("模型输出顶层 JSON 不是对象")
    return data


def _candidate_map(ctx: ReplanContext) -> dict[str, Attraction]:
    return {a.name: a for a in ctx.candidates}


def _day_entries(ctx, day_date, attractions):
    slot = ctx.slots[day_date]
    entries = [(meal, duration_of(meal), meal.earliest_start or 0) for meal in slot.day.meals]
    for item in attractions:
        stop = ctx.meal_candidates.get(item.place_uid, item)
        entries.append(_entry_on_day(slot, entries, stop, duration_of(stop), item.earliest_start or 0))
    return entries


def _fill_slots(ctx, slots, model_order, notices):
    model_dates = {item.name: day for day, items, _ in slots for item in items}
    included = {item.name for item in model_order}
    entries = sorted([*model_order, *(item for item in ctx.candidates if item.name not in included)], key=lambda item: (
        not item.must_visit, not item.preferred_date, len(ctx.allowed_dates[item.name]),
    ))
    result = [(day, [], budget) for day, _, budget in slots]
    pending = []

    def rank(item, choice):
        date, kept, _ = choice
        day = ctx.slots[date].day
        anchors = [place for place in (day.start_hotel, day.end_hotel, day.departure_hub) if place]
        proximity = sum(distance_km(item.location, place.location) for place in anchors)
        cluster = min((distance_km(item.location, other.location) for other in kept), default=4)
        if item.preferred_date:
            preference = date != item.preferred_date
            offset = abs((parse_date(date) - parse_date(item.preferred_date)).days)
        else:
            preference, offset = False, 0
        return (preference, offset, bool(item.preferred_date and date < item.preferred_date),
                proximity * 0.4 + cluster + len(kept) * 1.5
                + (3 if date != model_dates.get(item.name) else 0), date)

    for item in entries:
        choices = [row for row in result if row[0] in ctx.allowed_dates[item.name]]
        choices.sort(key=lambda choice: rank(item, choice))
        for day, kept, _ in choices:
            if _schedule(ctx.slots[day], _day_entries(ctx, day, [*kept, item])):
                kept.append(item)
                break
        else:
            if item.must_visit:
                compacted = []
                for day, kept, _ in choices:
                    entries = _day_entries(ctx, day, [*kept, item])
                    compact = compact_entry(ctx.slots[day], entries[:-1], entries[-1])
                    if compact:
                        compacted.append((kept, compact))
                if compacted:
                    kept, compact = max(compacted, key=lambda row: row[1][1])
                    kept.append(compact[0])
                    notices.append(f"「{item.name}」保留为约 {compact[1]} 分钟的游览，餐次独立安排。")
                    continue
            pending.append((item, choices))

    if 1 < len(result) <= 7 and len(entries) <= 24:
        routes = []
        placed = {}
        allowed = {}
        for day, kept, _ in result:
            slot = ctx.slots[day]
            slot.entries = _day_entries(ctx, day, kept)
            routes.append(slot)
            for meal in slot.day.meals:
                allowed[meal.name] = {day}
            for item in kept:
                placed[item.name] = item
                allowed[item.name] = {day} if item.preferred_date else ctx.allowed_dates[item.name]
        _improve_days(routes, allowed)
        for day, kept, _ in result:
            kept[:] = [placed[item.name] for item, _, _ in ctx.slots[day].entries if item.name in placed]

    for item, choices in pending:
        choices.sort(key=lambda choice: rank(item, choice))
        fitting = next(((day, kept) for day, kept, _ in choices
                        if _schedule(ctx.slots[day], _day_entries(ctx, day, [*kept, item]))), None)
        if fitting:
            fitting[1].append(item)
            continue
        for day, kept, _ in choices:
            entries = _day_entries(ctx, day, [*kept, item])
            compact = compact_entry(ctx.slots[day], entries[:-1], entries[-1])
            if compact is not None:
                kept.append(compact[0])
                notices.append(f"「{item.name}」安排了约 {compact[1]} 分钟的精简游览。")
                break
        else:
            if item.name not in ctx.blocked:
                ctx.blocked[item.name] = capacity_reason(
                    ((ctx.slots[day], _day_entries(ctx, day, kept)) for day, kept, _ in choices), item.visit_duration,
                )
    return result


def parse_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        return date.min


def _greedy_arrange(ctx: ReplanContext, notices: list[str]):
    slots = [(day.date, [], budget) for day, budget in zip(ctx.future_days, ctx.future_budgets)]
    if ctx.anchor_day:
        slots.insert(0, (ctx.anchor_day.date, [], ctx.anchor_budget))
    return _fill_slots(ctx, slots, [], notices)


def _assemble_plan(
    plan: TripPlan,
    ctx: ReplanContext,
    arranged: list[tuple[str, list[Attraction], int]],
    notices: list[str],
) -> TripPlan:
    """把冻结部分与重排结果拼回完整计划。"""
    by_date = {date: items for date, items, _budget in arranged}
    new_days: list[DayPlan] = []

    for day in ctx.frozen_days:
        for attraction in day.attractions:
            attraction.status = PLACE_STATUS_VISITED
        new_days.append(day)

    def apply_arrangement(day: DayPlan, frozen: list[Attraction]) -> None:
        slot = ctx.slots[day.date]
        entries = _day_entries(ctx, day.date, by_date.get(day.date, []))
        saved_outbound = day.hotel_outbound
        while not _schedule(slot, entries, assign=True):
            index = max(range(len(entries)), key=lambda i: (not getattr(entries[i][0], "must_visit", False), not isinstance(entries[i][0], Meal), i))
            item, *_ = entries[index]
            compact = compact_required_visit(slot, entries, index)
            if compact:
                entries[index] = compact
                continue
            entries.pop(index)
            plan.unscheduled_places.append(UnscheduledPlace(name=item.name, reason="保留餐次计入转场后时间不足"))
        frozen_meals = ctx.frozen_meals.get(day.date, [])
        day.attractions[:0] = frozen
        day.meals[:0] = frozen_meals
        if frozen or frozen_meals:
            day.hotel_outbound = saved_outbound

    if ctx.anchor_day:
        anchor = ctx.anchor_day
        apply_arrangement(anchor, ctx.anchor_frozen)
        for attraction in anchor.attractions[len(ctx.anchor_frozen):]:
            attraction.status = "pending"
        anchor.description = (
            "已完成部分保持不变，剩余时间安排："
            + "、".join(a.name for a in by_date.get(anchor.date, []))
        )
        new_days.append(anchor)

    for day in ctx.future_days:
        frozen = ctx.frozen_attractions.get(day.date, [])
        apply_arrangement(day, frozen)
        for attraction in day.attractions[len(frozen):]:
            attraction.status = "pending"
        day.description = "重规划安排：" + "、".join(item.name for item in by_date.get(day.date, []))
        new_days.append(day)

    plan.days = new_days
    if has_foreign_reference(plan.city, plan.overall_suggestions):
        plan.overall_suggestions = ""
    if has_foreign_reference(plan.city, plan.budget_notes):
        plan.budget_notes = ""
    excluded_names = ctx.excluded_names | ctx.removed_names
    known_names = {item.name for item in ctx.candidates} | ctx.frozen_names
    map_places = {}
    for item in [*plan.map_selection, *ctx.new_map_places]:
        if item.name in excluded_names:
            continue
        if item.name in known_names or not outside_destination(plan.city, item.name):
            map_places.setdefault(item.name, item)
    plan.map_selection = list(map_places.values())
    if plan.priced_selection is None:
        plan.priced_selection = []
    if plan.priced_selection is not None:
        people = plan.traveler_count or (plan.priced_selection[0].people if plan.priced_selection else 1)
        remaining = {line.name: line for line in plan.priced_selection if line.name not in excluded_names}
        for item in ctx.new_map_places:
            if item.name not in remaining:
                remaining[item.name] = PricedSelection(name=item.name, people=people, price=ctx.new_prices.get(item.name))
        plan.priced_selection = list(remaining.values())
    plan.unscheduled_places = [
        item for item in plan.unscheduled_places
        if item.name not in excluded_names and not outside_destination(plan.city, item.name)
    ]
    active = {item.name for day in plan.days for item in [*day.attractions, *day.meals] if not isinstance(item, Meal) or not item.placeholder}
    unresolved = {item.name: item for item in plan.unscheduled_places if item.name not in active}
    for item in ctx.candidates:
        if item.name not in active and item.name not in excluded_names:
            unresolved[item.name] = UnscheduledPlace(
                name=item.name, reason=ctx.blocked.get(item.name, "剩余可用时间不足"), visit_duration=item.visit_duration,
            )
    plan.unscheduled_places = list(unresolved.values())
    plan.travel_deferred = [row for row in plan.travel_deferred if row.stop.name not in excluded_names and row.stop.name not in active]
    plan.weather_conflicts = [item for item in plan.weather_conflicts if item.name not in excluded_names | active]
    deferred = {row.stop.name: row for row in plan.travel_deferred}
    for item in ctx.candidates:
        map_place = map_places.get(item.name)
        if map_place is None and item.name in unresolved:
            map_place = SelectedMapPlace(name=item.name, location=card_location(item.model_dump()))
            plan.map_selection.append(map_place)
        stop = ctx.meal_candidates.get(item.place_uid, item)
        if map_place is not None:
            map_place.stop = stop
        allowed = ctx.allowed_dates[item.name]
        if item.name in unresolved and allowed:
            selected = item.preferred_date if item.preferred_date in allowed else min(allowed)
            deferred[item.name] = DeferredStop(date=selected, stop=stop)
    plan.travel_deferred = list(deferred.values())
    plan.price_catalog = [row for row in plan.price_catalog if row.name not in excluded_names]
    plan.weather_decisions = {name: value for name, value in plan.weather_decisions.items() if name not in excluded_names}
    from .plan_costs import reconcile_costs
    reconcile_costs(plan)
    return plan


def _parse_mutable(
    data: dict[str, Any], ctx: ReplanContext
) -> tuple[list[tuple[str, list[Attraction], int]], list[str]]:
    """读取模型对已知地点的日期建议，实际排程始终覆盖全部候选。"""
    notices: list[str] = []
    pool = _candidate_map(ctx)
    raw_slots: list[tuple[str, list[Attraction], int]] = []
    if ctx.anchor_day:
        raw_slots.append((ctx.anchor_day.date, [], ctx.anchor_budget))
    for day, budget in zip(ctx.future_days, ctx.future_budgets):
        raw_slots.append((day.date, [], budget))
    slot_dates = [date for date, _items, _b in raw_slots]
    placed: set[str] = set()

    for output_day in data.get("days", []):
        date = output_day.get("date")
        if date not in slot_dates:
            continue
        slot_index = slot_dates.index(date)
        for item in [*output_day.get("attractions", []), *output_day.get("meals", [])]:
            name = item.get("name", "") if isinstance(item, dict) else str(item)
            if name in ctx.frozen_names:
                logger.debug("忽略模型对只读地点 %s 的安排", name)
                continue
            attraction = pool.get(name)
            if attraction is None:
                continue
            if name in placed:
                logger.debug("忽略模型对地点 %s 的重复建议", name)
                continue
            raw_slots[slot_index][1].append(attraction)
            placed.add(name)

    if not isinstance(data.get("days"), list):
        raise ValueError("重规划建议缺少日期清单")
    return _fill_slots(ctx, raw_slots, [item for _, items, _ in raw_slots for item in items], notices), notices


async def replan(
    request: ReplanRequest,
    llm: LLMService | None = None,
    emit: Emit | None = None,
) -> tuple[TripPlan, list[str]]:
    """重规划主入口，返回新计划与提示信息。"""
    ctx = build_context(request)
    base_plan = ctx.plan
    if base_plan.traveler_count is None:
        people = request.constraints.get('traveler_count')
        if isinstance(people, int) and 1 <= people <= 50:
            base_plan.traveler_count = people

    async def notify(event: dict[str, Any]) -> None:
        if emit is not None:
            await emit(event)

    notices = []
    if ctx.removed_names:
        notices.append(f"已按你的选择移除 {len(ctx.removed_names)} 个地点。")
    if ctx.excluded_names:
        notices.append(f"已移除 {len(ctx.excluded_names)} 个与目的地不符的待安排地点。")

    if not ctx.candidates:
        empty_slots: list[tuple[str, list[Attraction], int]] = []
        if ctx.anchor_day:
            empty_slots.append((ctx.anchor_day.date, [], ctx.anchor_budget))
        for day, budget in zip(ctx.future_days, ctx.future_budgets):
            empty_slots.append((day.date, [], budget))
        notices.append("已完成的行程保持不变，暂无需要重排的候选地点。")
        plan = _assemble_plan(base_plan, ctx, empty_slots, notices)
        await notify({"type": "progress", "progress": 100,
                      "message": "没有需要重新安排的地点，已应用调整。"})
        return await refresh_plan_timing(plan, mutable_after=request.anchor_date), notices

    await notify({"type": "progress", "progress": 20,
                  "message": f"已冻结已完成行程，正在重排 {len(ctx.candidates)} 个候选地点……"})
    prompt = _build_user_prompt(ctx, request)
    response = ""
    try:
        llm = llm or get_llm_service()
        async for chunk in llm.astream_text(
            REPLAN_SYSTEM_PROMPT, prompt
        ):
            response += chunk
        await notify({"type": "progress", "progress": 70, "message": "正在校验重规划结果……"})
        arranged, model_notices = _parse_mutable(_extract_json(response), ctx)
        notices.extend(model_notices)
        plan = _assemble_plan(base_plan, ctx, arranged, notices)
    except Exception as exc:
        # 结构或校验失败：一次修复尝试。
        try:
            repair = ""
            async for chunk in llm.astream_text(
                REPAIR_SYSTEM_PROMPT + "\n" + REPLAN_SYSTEM_PROMPT,
                f"{prompt}\n校验错误：{exc}\n原始输出：{response}",
            ):
                repair += chunk
            arranged, repair_notices = _parse_mutable(_extract_json(repair), ctx)
            notices.extend(repair_notices)
            plan = _assemble_plan(base_plan, ctx, arranged, notices)
        except Exception:
            # 修复仍失败：确定性兜底，保证一定返回可用计划。
            logger.debug("模型日期建议不可用，继续确定性排程", exc_info=True)
            arranged = _greedy_arrange(ctx, notices)
            plan = _assemble_plan(base_plan, ctx, arranged, notices)

    await notify({"type": "progress", "progress": 100, "message": "剩余行程重规划完成。"})
    updated = await refresh_plan_timing(plan, reorder=True, mutable_after=request.anchor_date)
    assigned = {stop.name: day for day in updated.days for stop in [*day.attractions, *day.meals]}
    for item in ctx.candidates:
        day = assigned.get(item.name)
        if item.preferred_date and day and day.date != item.preferred_date:
            notices.append(f"「{item.name}」在 {item.preferred_date} 无法安排，已改到第 {day.day_index + 1} 天（{day.date}）。")
    return updated, notices
