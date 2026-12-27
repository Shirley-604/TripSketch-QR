"""基于 LangGraph 的旅行规划状态图。"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from typing import Any, Literal

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from .state import TripState
from ..models.schemas import (
    Attraction,
    DayPlan,
    Location,
    Meal,
    ReferenceSource,
    TripPlan,
    TripRequest,
    WeatherInfo,
)
from ..services.amap_service import AmapService, get_amap_service
from ..services.destination_scope import city_key, has_foreign_reference, outside_destination
from ..services.selected_itinerary import _constraints, apply_card_selection, apply_weather_decisions, prepare_generated_plan, refresh_plan_timing
from ..services.shanghai_snapshot import get_cached_selection
from ..services.shanghai_prices import official_price
from ..services.trip_weather import trip_weather
from ..services.weather_policy import policies, apply_weather
from ..services.llm_service import LLMService, get_llm_service
from ..services.xiaohongshu_service import (
    XiaohongshuSearchService,
    get_xiaohongshu_search_service,
)


PLANNER_SYSTEM_PROMPT = """你是严谨的旅行规划专家。
请根据用户需求和提供的真实检索上下文生成旅行计划。
只输出一个合法 JSON 对象，不要输出 Markdown 代码块或额外解释。
要求：
1. 完整可游览日通常安排 2-3 个景点，并考虑距离、开放时间和游览时长。按各天扣除交通和独立午餐、晚餐后的可用时长分配景点，游览时段不能包含餐次或与餐次重叠。全天主题乐园或长时活动也必须预留景点外的独立餐次，必要时缩短连续游览时长。每个景点在同一天只写一次，不得用上午场、下午场、夜场等后缀拆分同一景点，也不要假定游客可以多次出入。避免首日排满、后续日期过空。候选地点充足时，完整游览日原则上安排到 16:30 至 17:30 或稍晚。
2. 根据当天可用时段安排景点外的独立餐饮，不能把餐饮安排在景点或乐园内部。抵达日和离开日可减少景点、跳过不在时段内的餐次，时间不足可留空。有已选卡片时，景点和餐饮只能使用已选地点，并按可用日期分散安排。
3. 每天提供酒店建议。
4. 根据同行方式、行程节奏、预算和交通方式调整安排。
5. 经纬度、地址和天气应优先采用检索上下文，不要虚构来源。
如果填写了额外要求，另返回 schedule_constraints，格式为
{"days":[{"day":1,"max_places":2,"start_after":"10:30"}],
 "places":[{"name":"所选地点原名","day":2,"start_after":"18:00"}],"reduce_walking":true}。
只填写用户明确表达的约束，缺失字段省略；不要从普通偏好推断硬限制。对用户明确想去、必去或此行主要目标的具体景点，设置该景点的 must_visit=true，不把一般推荐标为必去。
6. 必须包含 budget、weather_info 和 overall_suggestions。overall_suggestions 用换行列出 2–5 条与实际行程相关的建议，每条可有一到两句话。结合已安排的地点说明预约、转场或到达日与返程日时间安排。信息不足时可以少写，避免凑数。价格、门票费用及预算说明全部放在 budget_notes。不要重复逐日天气提醒。
7. 小红书内容只作为灵感与避坑参考，不得逐字复制。
8. city 必须与用户指定的目的地一致。只在目的地安排游览、餐饮和住宿；出发地、换乘地、返程地点仅用于交通说明。
9. 用户明确要求每天预留午餐、晚餐时，在可用时窗内每天各安排独立餐次，不得因下午游览结束较早而省略晚餐；若抵离或时间限制确实无法容纳，要在说明中写明。夜景、夜游、夜间演出须在18:00以后安排并核对开放或场次，不能在白天以夜游替代；尽量在已核实的夜景地点安排一次真正的晚间游览。不要把模型自行选择的精简游览时间作为用户设定的 day_hours，也不要在建议中写与最终日程不一致的活动时刻。
"""

REPAIR_SYSTEM_PROMPT = """你是 JSON 结构修复器。
请根据校验错误修复旅行计划，只输出完整、合法的 JSON 对象。
不得输出 Markdown、解释文字或省略字段。修复时须保留用户给定的抵达和离开时间约束。
"""


class LangGraphTripPlanner:
    """固定四分支 fan-out/fan-in 的异步旅行规划图。"""

    SELECTED_WEATHER_TIMEOUT = 7.0
    CONTEXT_NODES = ("attractions", "xiaohongshu", "weather", "hotels")

    def __init__(
        self,
        amap_service: AmapService | None = None,
        xiaohongshu_service: XiaohongshuSearchService | None = None,
        llm_service: LLMService | None = None,
    ) -> None:
        self.amap = amap_service or get_amap_service()
        self.xiaohongshu = (
            xiaohongshu_service or get_xiaohongshu_search_service()
        )
        self.llm = llm_service or get_llm_service()
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(TripState)

        builder.add_node("initialize", self._initialize)
        builder.add_node("attractions", self._collect_attractions)
        builder.add_node("xiaohongshu", self._collect_xiaohongshu)
        builder.add_node("weather", self._collect_weather)
        builder.add_node("hotels", self._collect_hotels)
        builder.add_node("plan", self._generate_plan)
        builder.add_node("validate", self._validate_plan)
        builder.add_node("repair", self._repair_plan)
        builder.add_node("validate_repair", self._validate_repaired_plan)
        builder.add_node("finalize", self._finalize)

        builder.add_edge(START, "initialize")

        # fan-out：四个互不依赖的 I/O 节点进入同一个 super-step。
        for node in self.CONTEXT_NODES:
            builder.add_edge("initialize", node)

        # fan-in：显式等待四个节点全部完成后再执行规划。
        builder.add_edge(list(self.CONTEXT_NODES), "plan")
        builder.add_edge("plan", "validate")
        builder.add_conditional_edges(
            "validate",
            self._route_after_validation,
            {"finalize": "finalize", "repair": "repair"},
        )
        builder.add_edge("repair", "validate_repair")
        builder.add_edge("validate_repair", "finalize")
        builder.add_edge("finalize", END)

        return builder.compile()

    async def _initialize(self, state: TripState) -> dict[str, Any]:
        request = TripRequest.model_validate(state["request"])
        get_stream_writer()(
            self._log_event(
                "info",
                "初始化 LangGraph",
                f"已创建 {request.city} {request.travel_days} 天旅行状态，准备并行收集上下文。",
                "init",
            )
        )
        return {
            "workflow_started_at": time.perf_counter(),
            "completed_steps": [],
            "errors": [],
            "timings": {},
        }

    async def _collect_attractions(self, state: TripState) -> dict[str, Any]:
        request = TripRequest.model_validate(state["request"])
        started = time.perf_counter()
        if state.get("selected_context"):
            return {"attractions": "使用用户已选地点及可用的快照资料。", "completed_steps": ["attractions"]}
        keywords = request.preferences[0] if request.preferences else "景点"
        try:
            result = await self.amap.search_text(keywords, request.city)
            elapsed = time.perf_counter() - started
            get_stream_writer()(
                self._log_event(
                    "success",
                    "景点检索完成",
                    f"{self._summarize(result, '已获得候选景点')}（耗时 {elapsed:.2f}s）",
                    "attractions",
                )
            )
            return {
                "attractions": result,
                "completed_steps": ["attractions"],
                "timings": {"attractions": elapsed},
            }
        except Exception as exc:
            return self._context_failure(
                "attractions", "景点检索", exc, started, "暂无景点检索结果"
            )

    async def _collect_weather(self, state: TripState) -> dict[str, Any]:
        request = TripRequest.model_validate(state["request"])
        started = time.perf_counter()
        try:
            forecasts = await self._forecasts(request)
            result = json.dumps([w.model_dump() for w in forecasts], ensure_ascii=False)
            if not forecasts:
                raise ValueError("天气 API 未返回可解析的逐日预报")
            rules = policies(request, forecasts)
            indoor_candidates = ""
            if not state.get("selected_context") and any(r["indoor_only"] for r in rules):
                try:
                    indoor_candidates = await asyncio.wait_for(
                        self.amap.search_text("博物馆|美术馆|科技馆", request.city), timeout=15
                    )
                except Exception:
                    indoor_candidates = "室内候选检索暂不可用；仅使用已有真实室内场馆，否则保留待确认的室内休息时段，不虚构地点。"
            elapsed = time.perf_counter() - started
            get_stream_writer()(
                self._log_event(
                    "success",
                    "天气查询完成",
                    f"{self._summarize(result, '已获得天气数据')}（耗时 {elapsed:.2f}s）",
                    "weather",
                )
            )
            return {
                "weather": result,
                "indoor_candidates": indoor_candidates,
                "weather_forecasts": [w.model_dump() for w in forecasts],
                "weather_rules": policies(request, forecasts),
                "completed_steps": ["weather"],
                "timings": {"weather": elapsed},
            }
        except Exception as exc:
            return self._context_failure(
                "weather", "天气查询", exc, started, "暂无天气数据"
            )

    async def _collect_hotels(self, state: TripState) -> dict[str, Any]:
        request = TripRequest.model_validate(state["request"])
        if "不需要推荐酒店" in request.accommodation:
            return {"hotels": "用户自行安排住宿，不推荐酒店且不计入预算", "completed_steps": ["hotels"]}
        started = time.perf_counter()
        try:
            result = await self.amap.search_text(
                f"{request.accommodation}酒店",
                request.city,
            )
            elapsed = time.perf_counter() - started
            get_stream_writer()(
                self._log_event(
                    "success",
                    "住宿检索完成",
                    f"{self._summarize(result, '已获得住宿候选')}（耗时 {elapsed:.2f}s）",
                    "hotel",
                )
            )
            return {
                "hotels": result,
                "completed_steps": ["hotels"],
                "timings": {"hotels": elapsed},
            }
        except Exception as exc:
            return self._context_failure(
                "hotels", "住宿检索", exc, started, "暂无住宿检索结果"
            )

    async def _collect_xiaohongshu(self, state: TripState) -> dict[str, Any]:
        request = TripRequest.model_validate(state["request"])
        if state.get("selected_context"):
            notes = self._selected_card_notes(request)
            return {
                "xiaohongshu_context": self._format_xiaohongshu_context(notes),
                "reference_sources": self._build_reference_sources(notes),
                "completed_steps": ["xiaohongshu"],
            }
        started = time.perf_counter()
        try:
            notes, notices = await asyncio.to_thread(
                self.xiaohongshu.search_notes,
                city=request.city,
                preferences=request.preferences,
                budget_level=request.budget_level,
                travel_companions=request.travel_companions,
                limit=5,
            )
            context = self._format_xiaohongshu_context(notes)
            references = self._build_reference_sources(notes)
            elapsed = time.perf_counter() - started
            get_stream_writer()(
                self._log_event(
                    "success" if notes else "info",
                    "小红书灵感检索完成",
                    (
                        f"已整理 {len(notes)} 条旅行笔记"
                        if notes
                        else "没有可用笔记，将使用其他上下文继续"
                    )
                    + f"（耗时 {elapsed:.2f}s）",
                    "inspiration",
                )
            )
            return {
                "xiaohongshu_context": context,
                "xiaohongshu_notices": notices,
                "xiaohongshu_notes": notes,
                "reference_sources": references,
                "completed_steps": ["xiaohongshu"],
                "timings": {"xiaohongshu": elapsed},
            }
        except Exception as exc:
            update = self._context_failure(
                "xiaohongshu",
                "小红书检索",
                exc,
                started,
                "",
            )
            update.update(
                {
                    "xiaohongshu_context": "",
                    "xiaohongshu_notices": [str(exc)],
                    "xiaohongshu_notes": [],
                    "reference_sources": [],
                }
            )
            return update

    async def _generate_plan(self, state: TripState) -> dict[str, Any]:
        get_stream_writer()(
            {
                "type": "progress",
                "step": "planner",
                "progress": 70,
                "message": "四个并行分支已汇合，正在生成详细行程...",
            }
        )
        get_stream_writer()(
            self._log_event(
                "info",
                "进入 fan-in 汇合节点",
                self._parallel_summary(state),
                "planner",
            )
        )

        response = ""
        async for chunk in self.llm.astream_text(
            PLANNER_SYSTEM_PROMPT,
            self._build_planner_prompt(state),
        ):
            response += chunk
            get_stream_writer()(
                {
                    "type": "chunk",
                    "step": "planner",
                    "content": chunk,
                }
            )
        return {"planner_response": response}

    async def _validate_plan(self, state: TripState) -> dict[str, Any]:
        try:
            trip_plan = self._parse_trip_plan(state["planner_response"], state)
            get_stream_writer()(
                self._log_event(
                    "success",
                    "结构化校验通过",
                    f"已生成 {len(trip_plan.days)} 天行程，Pydantic 数据结构校验成功。",
                    "planner",
                )
            )
            return {
                "trip_plan": trip_plan.model_dump(),
                "validation_error": "",
            }
        except Exception as exc:
            get_stream_writer()(
                self._log_event(
                    "warning",
                    "结构化校验失败",
                    "将进入一次自动修复分支。",
                    "planner",
                )
            )
            return {
                "validation_error": str(exc),
                "errors": [f"首次结构化校验失败: {exc}"],
            }

    @staticmethod
    def _route_after_validation(
        state: TripState,
    ) -> Literal["finalize", "repair"]:
        return "finalize" if state.get("trip_plan") else "repair"

    async def _repair_plan(self, state: TripState) -> dict[str, Any]:
        get_stream_writer()(
            {
                "type": "progress",
                "step": "planner",
                "progress": 92,
                "message": "正在修复行程 JSON 结构...",
            }
        )
        request = TripRequest.model_validate(state["request"])
        prompt = (
            f"目的地城市：{request.city}；景点、餐饮和住宿须位于目的地。\n"
            f"抵达和离开约束：{self._travel_time_constraints(request)}\n\n"
            f"校验错误：\n{state.get('validation_error', '')}\n\n"
            f"天气约束：{json.dumps(state.get('weather_rules', []), ensure_ascii=False)}\n室内候选：{state.get('indoor_candidates', '')}\n\n"
            f"原始输出：\n{state.get('planner_response', '')}\n\n"
            f"目标 JSON Schema：\n"
            f"{json.dumps(TripPlan.model_json_schema(), ensure_ascii=False)}"
        )
        repaired = ""
        async for chunk in self.llm.astream_text(REPAIR_SYSTEM_PROMPT, prompt):
            repaired += chunk
            get_stream_writer()(
                {"type": "chunk", "step": "planner", "content": chunk}
            )
        return {"planner_response": repaired}

    async def _validate_repaired_plan(self, state: TripState) -> dict[str, Any]:
        try:
            trip_plan = self._parse_trip_plan(state["planner_response"], state)
            get_stream_writer()(
                self._log_event(
                    "success",
                    "自动修复成功",
                    "修复后的旅行计划已通过结构校验。",
                    "planner",
                )
            )
            return {
                "trip_plan": trip_plan.model_dump(),
                "validation_error": "",
            }
        except Exception as exc:
            request = TripRequest.model_validate(state["request"])
            fallback = self._create_fallback_plan(
                request,
                state.get("reference_sources", []),
            )
            get_stream_writer()(
                self._log_event(
                    "warning",
                    "启用降级计划",
                    "自动修复仍未通过校验，已返回可用的基础行程。",
                    "planner",
                )
            )
            return {
                "trip_plan": fallback.model_dump(),
                "validation_error": str(exc),
                "errors": [f"修复后结构化校验失败: {exc}"],
            }

    async def _finalize(self, state: TripState) -> dict[str, Any]:
        total = time.perf_counter() - state["workflow_started_at"]
        request = TripRequest.model_validate(state["request"])
        forecasts = [WeatherInfo.model_validate(item) for item in state.get("weather_forecasts", [])]
        plan = TripPlan.model_validate(state["trip_plan"])
        plan = await refresh_plan_timing(self._apply_schedule_constraints(plan, request, forecasts),
                                         reorder=bool(request.selected_places), transportation=request.transportation)
        return {"timings": {"total": total}, "trip_plan": plan.model_dump()}

    @staticmethod
    def _apply_schedule_constraints(plan: TripPlan, request: TripRequest, forecasts: list[WeatherInfo]) -> TripPlan:
        plan.weather_conflicts = []
        plan.hotel_plan = request.hotel_plan
        plan.departure = request.departure
        plan.daily_hours = request.daily_hours
        plan.itinerary_pace = request.itinerary_pace
        if request.selected_places:
            indoor_dates = {rule["date"] for rule in policies(request, forecasts) if rule["indoor_only"]}
            plan = apply_card_selection(plan, request, indoor_dates, forecasts)
        else:
            prepare_generated_plan(plan, request)
        plan = apply_weather(plan, request, forecasts)
        plan.arrival_time = request.arrival_time
        plan.departure_time = request.departure_time
        plan.traveler_count = request.traveler_count
        plan.total_budget = request.total_budget
        from ..models.schemas import PricedSelection
        from ..services.plan_costs import reconcile_costs
        plan.priced_selection = [PricedSelection(name=card['name'].strip(), people=request.traveler_count,
            price=card.get('price_evidence')) for card in request.selected_places if card.get('name')]
        plan.weather_decisions.update(request.weather_decisions)
        confirmed = {item.name: plan.weather_decisions[item.name] for item in plan.weather_conflicts
                     if item.name in plan.weather_decisions}
        if confirmed:
            return apply_weather_decisions(plan, confirmed, [], allow_partial=True)
        return reconcile_costs(plan)

    @staticmethod
    def _selected_card_notes(request: TripRequest) -> list[dict]:
        notes = []
        for card in request.selected_places:
            url = card.get("insight_url") or (
                card.get("source_url") if card.get("source_type") == "xiaohongshu" else None
            )
            if url and isinstance(card.get("name"), str):
                notes.append({
                    "name": card["name"],
                    "source_name": "小红书",
                    "source_type": "xiaohongshu",
                    "source_url": url,
                    "description": card.get("recommendation_summary") or "",
                    "notes": card.get("avoidance_summary") or "",
                })
        return notes

    async def _resolve_selected_request(self, request: TripRequest) -> TripRequest:
        if city_key(request.city) != "上海" or not request.selected_places:
            return request
        first, last = date.fromisoformat(request.start_date), date.fromisoformat(request.end_date)
        try:
            cards = await asyncio.to_thread(get_cached_selection, request.selected_places, first, last)
        except (OSError, ValueError, sqlite3.Error):
            cards = request.selected_places
        priced_cards = []
        for card in cards:
            name = card.get("name")
            quote = official_price(name, first, last) if isinstance(name, str) else None
            priced_cards.append({**card, "price_evidence": quote, "estimated_cost": quote["amount"]} if quote else card)
        return request.model_copy(update={"selected_places": priced_cards})

    async def _extract_selected_constraints(self, request: TripRequest) -> dict:
        unparsed = []
        _constraints(request, {}, unparsed=unparsed)
        if not unparsed:
            return {}
        prompt = (
            '仅提取用户明确给出的排程限制。输出 JSON 对象 {} 或 '
            '{"days":[{"day":1,"max_places":2,"start_after":"10:30"}],'
            '"places":[{"name":"地点原名","day":2,"start_after":"18:00"}],"reduce_walking":true}。'
            '省略未指定字段。地点必须来自提供的地点列表。不要生成行程或推断未明确的时间。'
        )
        payload = json.dumps({
            "days": request.travel_days,
            "places": [card.get("name") for card in request.selected_places if card.get("name")],
            "requirements": unparsed,
        }, ensure_ascii=False)
        try:
            async with asyncio.timeout(1.2):
                raw = ""
                async for chunk in self.llm.astream_text(prompt, payload):
                    raw += chunk
                    if len(raw) > 4096:
                        return {}
                result = json.loads(raw.strip().removeprefix("```json").removesuffix("```").strip())
                return result if isinstance(result, dict) else {}
        except Exception:
            logging.getLogger(__name__).debug("Selected itinerary constraint extraction unavailable", exc_info=True)
            return {}

    async def _forecasts(self, request: TripRequest) -> list[WeatherInfo]:
        rows = await trip_weather(request.city, self.amap, timeout=self.SELECTED_WEATHER_TIMEOUT,
                                  start=request.start_date, end=request.end_date)
        return [row for row in rows if request.start_date <= row.date <= request.end_date]

    async def _plan_selected_places(self, request: TripRequest) -> TripPlan:
        forecasts, constraints = await asyncio.gather(self._forecasts(request), self._extract_selected_constraints(request))
        plan = TripPlan(
            city=request.city,
            start_date=request.start_date,
            end_date=request.end_date,
            days=[],
            schedule_constraints=constraints,
            overall_suggestions="",
            reference_sources=[
                ReferenceSource.model_validate(source)
                for source in self._build_reference_sources(self._selected_card_notes(request))
            ],
        )
        return await refresh_plan_timing(self._apply_schedule_constraints(plan, request, forecasts),
                                         reorder=bool(request.selected_places), transportation=request.transportation)

    async def plan_trip(self, request: TripRequest) -> TripPlan:
        request = await self._resolve_selected_request(request)
        selected_context = bool(request.selected_places)
        if selected_context:
            return await self._plan_selected_places(request)
        result = await self.graph.ainvoke(
            self._initial_state(request, selected_context),
            config={"max_concurrency": 4},
        )
        return TripPlan.model_validate(result["trip_plan"])

    async def stream_trip(
        self,
        request: TripRequest,
    ) -> AsyncIterator[dict[str, Any]]:
        """把 LangGraph custom/updates 流转换成现有前端 SSE 事件协议。"""
        request = await self._resolve_selected_request(request)
        selected_context = bool(request.selected_places)
        if selected_context:
            yield {
                "type": "progress", "step": "planner", "progress": 70,
                "message": "正在按已选地点安排每日行程…",
            }
            try:
                plan = await self._plan_selected_places(request)
            except ValueError as exc:
                yield {"type": "error", "message": f"生成旅行计划失败: {exc}"}
                return
            yield {"type": "progress", "step": "complete", "progress": 100, "message": "旅行计划生成完成"}
            yield {"type": "result", "data": plan.model_dump()}
            return

        yield {
            "type": "progress",
            "step": "init",
            "progress": 5,
            "message": "正在初始化 LangGraph 旅行规划...",
        }

        completed: set[str] = set()
        final_plan: dict[str, Any] | None = None
        try:
            async for part in self.graph.astream(
                self._initial_state(request, selected_context),
                config={"max_concurrency": 4},
                stream_mode=["updates", "custom"],
                version="v2",
            ):
                if part["type"] == "custom":
                    yield part["data"]
                    continue

                updates = part["data"]
                for node, update in updates.items():
                    if node == "initialize":
                        yield {
                            "type": "progress",
                            "step": "attractions",
                            "progress": 15,
                            "message": "正在准备已选地点和天气…" if selected_context
                            else "已同时启动景点、天气、酒店和小红书节点...",
                        }
                    elif node in self.CONTEXT_NODES:
                        completed.add(node)
                        step = (
                            "inspiration"
                            if node == "xiaohongshu"
                            else "hotel"
                            if node == "hotels"
                            else node
                        )
                        yield {
                            "type": "progress",
                            "step": step,
                            "progress": 15 + len(completed) * 11,
                            "message": "正在准备行程资料…" if selected_context
                            else f"并行上下文已完成 {len(completed)}/4...",
                        }

                    if isinstance(update, dict) and update.get("trip_plan"):
                        final_plan = update["trip_plan"]

            if final_plan is None:
                raise RuntimeError("LangGraph 已结束但没有生成 trip_plan")

            yield {
                "type": "progress",
                "step": "complete",
                "progress": 100,
                "message": "旅行计划生成完成",
            }
            yield {"type": "result", "data": final_plan}
        except Exception as exc:
            yield {"type": "error", "message": f"生成旅行计划失败: {exc}"}

    @staticmethod
    def _initial_state(request: TripRequest, selected_context: bool = False) -> TripState:
        return {
            "request": request.model_dump(),
            "selected_context": selected_context,
            "completed_steps": [],
            "errors": [],
            "timings": {},
        }

    def _context_failure(
        self,
        node: str,
        title: str,
        exc: Exception,
        started: float,
        fallback: str,
    ) -> dict[str, Any]:
        elapsed = time.perf_counter() - started
        get_stream_writer()(
            self._log_event(
                "warning",
                f"{title}降级",
                f"{exc}；工作流将继续。（耗时 {elapsed:.2f}s）",
                "inspiration" if node == "xiaohongshu" else node,
            )
        )
        state_key = "hotels" if node == "hotels" else node
        return {
            state_key: fallback,
            "completed_steps": [node],
            "errors": [f"{title}失败: {exc}"],
            "timings": {node: elapsed},
        }

    @staticmethod
    def _log_event(
        level: str,
        title: str,
        detail: str,
        step: str,
    ) -> dict[str, Any]:
        return {
            "type": "log",
            "level": level,
            "title": title,
            "detail": detail,
            "step": step,
        }

    @staticmethod
    def _summarize(output: str, fallback: str) -> str:
        cleaned = " ".join(output.replace("\n", " ").split())
        return (cleaned[:120] + ("..." if len(cleaned) > 120 else "")) or fallback

    @staticmethod
    def _format_xiaohongshu_context(
        notes: list[dict[str, Any]],
    ) -> str:
        lines: list[str] = []
        for index, note in enumerate(notes, start=1):
            parts = [
                f"{index}. 标题：{note.get('name', '未命名笔记')}",
                f"作者：{note.get('source_name', '未知作者')}",
            ]
            if note.get("description"):
                parts.append(f"摘要：{note['description']}")
            if note.get("reason"):
                parts.append(f"亮点：{note['reason']}")
            if note.get("notes"):
                parts.append(f"互动：{note['notes']}")
            lines.append("；".join(parts))
        return "\n".join(lines)

    @staticmethod
    def _build_reference_sources(
        notes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        sources: list[ReferenceSource] = []
        seen_urls: set[str] = set()
        for note in notes:
            source_url = str(note.get("source_url") or "").strip()
            if not source_url or source_url in seen_urls:
                continue
            seen_urls.add(source_url)
            sources.append(
                ReferenceSource(
                    title=str(note.get("name") or "小红书旅行笔记"),
                    source_name=str(note.get("source_name") or "小红书"),
                    source_url=source_url,
                    description=str(
                        note.get("description")
                        or note.get("reason")
                        or "本次行程参考了这条旅行笔记。"
                    ),
                    image_url=note.get("image_url"),
                    source_type=str(note.get("source_type") or "xiaohongshu"),
                    notes=note.get("notes"),
                )
            )
        return [source.model_dump() for source in sources[:6]]

    @staticmethod
    def _parallel_summary(state: TripState) -> str:
        timings = state.get("timings", {})
        sequential = sum(timings.get(node, 0.0) for node in LangGraphTripPlanner.CONTEXT_NODES)
        parallel = max(timings.values(), default=0.0)
        return (
            "景点、天气、住宿和小红书四个分支已全部完成；"
            f"各节点耗时之和约 {sequential:.2f}s，"
            f"关键路径约 {parallel:.2f}s。"
        )

    @staticmethod
    def _travel_time_constraints(request: TripRequest) -> str:
        constraints = []
        if request.arrival_time:
            constraints.append(f"{request.start_date} {request.arrival_time} 抵达，此前不安排景点或餐饮，抵达后预留进城时间。")
        if request.departure_time:
            constraints.append(f"{request.end_date} {request.departure_time} 离开，景点和餐饮须提前结束，并预留返程交通时间。")
        return " ".join(constraints) or "未指定，照常规划。"

    @staticmethod
    def _build_planner_prompt(state: TripState) -> str:
        request = TripRequest.model_validate(state["request"])
        schema = json.dumps(TripPlan.model_json_schema(), ensure_ascii=False)
        return f"""请生成旅行计划。

用户需求：
- 目的地城市：{request.city}（行程城市字段必须使用此值）
- 日期：{request.start_date} 至 {request.end_date}
- 天数：{request.travel_days}
- 抵达和离开约束：{LangGraphTripPlanner._travel_time_constraints(request)}
- 人数：{request.traveler_count}人；全体总预算上限：{request.total_budget}元人民币
- 用户已选地点（有选择时仅安排这些景点与餐饮，名称与卡片一致，按可用时间分配到各天）：{json.dumps(request.selected_places, ensure_ascii=False)}
- 用户明确不去的地点（不得安排）：{request.excluded_places}
- 同行方式：{request.travel_companions}，儿童年龄：{request.child_ages}，步行偏好：{request.walking_preference}
- 无障碍设施、直梯、休息座椅缺少官方证据时必须标注待核实。
- 行程节奏：{request.itinerary_pace}
- 预算档位：{request.budget_level}
- 交通方式：{request.transportation}
- 住宿偏好：{request.accommodation}
- 兴趣偏好：{request.preferences or ['无']}
- 额外要求：{request.free_text_input or '无'}

高德景点检索：
{state.get('attractions') or '暂无'}

逐日天气约束（必须执行，优先于用户骑行偏好；indoor_only 为真时只选择明确室内场馆，并在名称或 category 标明室内；不得将整座景区标为室内）：
{json.dumps(state.get('weather_rules') or policies(request, []), ensure_ascii=False)}
雨雪禁止自行车、电动车和骑行。高温午后室内，大风取消登高游船；减少跨区转场，室内候选必须核实地址、营业与预约。天气不可用时明确说明，提供晴雨备选而不声称下雨。
高德天气：
{state.get('weather') or '暂无'}

室内替代候选（雨天优先使用，核实是否室内及开放时间）：
{state.get('indoor_candidates') or '无补充候选'}

高德酒店检索：
{state.get('hotels') or '暂无'}

小红书旅行灵感：
{state.get('xiaohongshu_context') or '暂无'}

规划约束：
1. 根据逐日天气实际调整路线：雨雪优先室内，高温避开午后户外，大风避免登高。天气日期不覆盖旅行日期时明确说明无法预测，提供晴雨两套替代建议，禁止编造未来天气。
2. 限时活动必须安排在其event_start至event_end之间；活动须来自小红书正文明确举办日期，不得当成常设景点。地标指非传统景区的网红打卡点。已选餐厅放入 meals，已选景点放入 attractions；按地理距离和营业时段排序。容量不足时在总体建议中列出未安排地点和原因。
3. 预算所有分项按全体人数计算，以人民币计；尽量不超过用户总预算，无法满足时明确缺口和删减建议。用户未要求酒店时不额外推荐酒店，住宿成本不计入预算。
4. 明确小红书信息属于笔记建议，价格和营业信息需核实。

必须符合以下 JSON Schema：
{schema}
"""

    @staticmethod
    def _extract_json(response: str) -> dict[str, Any]:
        text = response.strip()
        if "```json" in text:
            start = text.find("```json") + 7
            end = text.find("```", start)
            text = text[start:end].strip()
        elif "```" in text:
            start = text.find("```") + 3
            end = text.find("```", start)
            text = text[start:end].strip()
        elif "{" in text and "}" in text:
            text = text[text.find("{") : text.rfind("}") + 1]
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("模型输出的顶层 JSON 不是对象")
        return data

    def _parse_trip_plan(
        self,
        response: str,
        state: TripState,
    ) -> TripPlan:
        data = self._extract_json(response)
        trip_plan = TripPlan.model_validate(data)
        request = TripRequest.model_validate(state["request"])
        if city_key(trip_plan.city) != city_key(request.city):
            if not request.selected_places:
                raise ValueError(f"行程城市必须为{request.city}")
            # Selected cards can still be scheduled even if the model used another city.
            trip_plan = self._create_fallback_plan(request, state.get("reference_sources", []))
        for day in trip_plan.days:
            if any(outside_destination(request.city, item.name, item.address or "", item.location)
                   for item in [*day.attractions, *day.meals, *([day.hotel] if day.hotel else [])]):
                if not request.selected_places:
                    raise ValueError(f"行程包含与{request.city}不符的地点")
        if has_foreign_reference(request.city, trip_plan.overall_suggestions):
            trip_plan.overall_suggestions = ""
        if has_foreign_reference(request.city, trip_plan.budget_notes):
            trip_plan.budget_notes = ""
        trip_plan.city = request.city
        if not trip_plan.reference_sources:
            trip_plan.reference_sources = [
                ReferenceSource.model_validate(source)
                for source in state.get("reference_sources", [])
            ]
        return trip_plan

    @staticmethod
    def _create_fallback_plan(
        request: TripRequest,
        reference_sources: list[dict[str, Any]],
    ) -> TripPlan:
        start_date = datetime.strptime(request.start_date, "%Y-%m-%d")
        days: list[DayPlan] = []
        for day_index in range(request.travel_days):
            current_date = start_date + timedelta(days=day_index)
            boundaries = []
            if day_index == 0 and request.arrival_time:
                boundaries.append(f"{request.arrival_time} 抵达后自由活动")
            if day_index == request.travel_days - 1 and request.departure_time:
                boundaries.append(f"预留返程交通时间，{request.departure_time} 离开")
            if boundaries:
                days.append(DayPlan(
                    date=current_date.strftime("%Y-%m-%d"),
                    day_index=day_index,
                    description="；".join(boundaries),
                    transportation=request.transportation,
                    accommodation=request.accommodation,
                ))
                continue
            days.append(
                DayPlan(
                    date=current_date.strftime("%Y-%m-%d"),
                    day_index=day_index,
                    description=f"第 {day_index + 1} 天基础行程",
                    transportation=request.transportation,
                    accommodation=request.accommodation,
                    attractions=[
                        Attraction(
                            name=f"{request.city}待确认景点 {index + 1}",
                            address=f"{request.city}（请出发前确认地址）",
                            location=Location(longitude=0, latitude=0),
                            visit_duration=120,
                            description="外部服务暂时不可用，请出发前核实开放信息。",
                            category="景点",
                        )
                        for index in range(2)
                    ],
                    meals=[
                        Meal(
                            type=meal_type,
                            name=f"当地{label}",
                            description="请结合当日位置选择附近餐厅。",
                        )
                        for meal_type, label in (
                            ("breakfast", "早餐"),
                            ("lunch", "午餐"),
                            ("dinner", "晚餐"),
                        )
                    ],
                )
            )
        return TripPlan(
            city=request.city,
            start_date=request.start_date,
            end_date=request.end_date,
            days=days,
            weather_info=[],
            overall_suggestions="当前返回的是降级行程，请在出发前核实景点、天气和住宿信息。",
            reference_sources=[
                ReferenceSource.model_validate(source)
                for source in reference_sources
            ],
        )


_trip_planner_graph: LangGraphTripPlanner | None = None


def get_trip_planner_graph() -> LangGraphTripPlanner:
    global _trip_planner_graph
    if _trip_planner_graph is None:
        _trip_planner_graph = LangGraphTripPlanner()
        print("✅ LangGraph 旅行规划图编译完成")
    return _trip_planner_graph
