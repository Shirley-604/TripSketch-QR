"""旅行规划API路由"""

import asyncio
from contextlib import suppress
import json
from datetime import date
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from ...models.schemas import (
    TripRequest,
    TripPlan,
    WeatherDecisionsRequest,
    TripPlanResponse,
    ReplanRequest,
    ReplanResponse,
    VisitAdjustment,
    TravelSettingsRequest,
    ErrorResponse
)
from ...graph.trip_planner_graph import get_trip_planner_graph
from ...services.replan_service import replan
from ...services.trip_weather import trip_weather
from ...services.weather_policy import policies
from ...services.destination_scope import city_key
from ...services.selected_itinerary import adjust_visit, apply_weather_decisions, is_legacy_weather_exclusion, refresh_plan_timing, trip_schedule_request
from ...services.shanghai_snapshot import get_snapshot

router = APIRouter(prefix="/trip", tags=["旅行规划"])


def _format_sse(data: dict, event: str = "message") -> str:
    """格式化SSE事件"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post(
    "/plan",
    response_model=TripPlanResponse,
    summary="生成旅行计划",
    description="根据用户输入的旅行需求,生成详细的旅行计划"
)
async def plan_trip(request: TripRequest):
    """
    生成旅行计划

    Args:
        request: 旅行请求参数

    Returns:
        旅行计划响应
    """
    try:
        print(f"\n{'='*60}")
        print(f"📥 收到旅行规划请求:")
        print(f"   城市: {request.city}")
        print(f"   日期: {request.start_date} - {request.end_date}")
        print(f"   天数: {request.travel_days}")
        print(f"{'='*60}\n")

        print("🔄 获取 LangGraph 工作流实例...")
        planner = get_trip_planner_graph()

        print("🚀 开始生成旅行计划...")
        trip_plan = await planner.plan_trip(request)

        print("✅ 旅行计划生成成功,准备返回响应\n")

        return TripPlanResponse(
            success=True,
            message="旅行计划生成成功",
            data=trip_plan
        )

    except Exception as e:
        print(f"❌ 生成旅行计划失败: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"生成旅行计划失败: {str(e)}"
        )


@router.post(
    "/plan/stream",
    summary="流式生成旅行计划",
    description="根据用户输入的旅行需求,流式返回旅行计划进度和最终结果"
)
async def plan_trip_stream(request: TripRequest):
    """流式生成旅行计划"""
    try:
        print(f"\n{'='*60}")
        print("📥 收到流式旅行规划请求")
        print(f"   城市: {request.city}")
        print(f"   日期: {request.start_date} - {request.end_date}")
        print(f"   天数: {request.travel_days}")
        print(f"{'='*60}\n")

        planner = get_trip_planner_graph()

        async def event_generator():
            async for event_data in planner.stream_trip(request):
                event_type = event_data.get("type", "message")
                yield _format_sse(event_data, event=event_type)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    except Exception as e:
        print(f"❌ 流式生成旅行计划失败: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"流式生成旅行计划失败: {str(e)}"
        )


@router.post("/weather-decisions", response_model=TripPlan, summary="确认受天气影响的地点")
async def confirm_weather_places(request: WeatherDecisionsRequest):
    plan = request.plan
    catalog = []
    try:
        if city_key(plan.city) == "上海" and any(is_legacy_weather_exclusion(item.reason) for item in plan.unscheduled_places):
            snapshot = get_snapshot(date.fromisoformat(plan.start_date), date.fromisoformat(plan.end_date))
            catalog = [card for group in snapshot["categories"].values() for card in group]
        return await refresh_plan_timing(apply_weather_decisions(plan, request.decisions, catalog))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/adjust-visit", summary="预览单个地点调时后的完整行程")
async def preview_visit(request: VisitAdjustment):
    try:
        return await adjust_visit(request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/travel-settings", response_model=TripPlan, summary="更新已订酒店与返程安排")
async def update_travel_settings(request: TravelSettingsRequest):
    plan = request.plan
    if len(plan.days) == 1 and request.departure_time and plan.arrival_time and request.departure_time <= plan.arrival_time:
        raise HTTPException(status_code=422, detail="同一天出行时，离开时间须晚于到达时间。")
    global_change = (plan.hotel_plan != request.hotel_plan or plan.departure != request.departure
                     or plan.departure_time != request.departure_time)
    plan.hotel_plan = request.hotel_plan
    plan.departure = request.departure
    plan.departure_time = request.departure_time
    affected_dates = set()
    if request.day_hours is not None:
        for day in plan.days:
            if day.schedule_locked:
                continue
            previous = plan.day_hours.get(day.date) or plan.daily_hours
            if day.date in request.day_hours:
                plan.day_hours[day.date] = request.day_hours[day.date]
            else:
                plan.day_hours.pop(day.date, None)
            updated = plan.day_hours.get(day.date) or plan.daily_hours
            if previous != updated:
                affected_dates.add(day.date)
    try:
        if global_change:
            return await refresh_plan_timing(plan, reorder=True)
        if affected_dates:
            return await refresh_plan_timing(plan, reorder=True, affected_dates=affected_dates)
        return plan
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


async def _refresh_replan_weather(request: ReplanRequest) -> ReplanRequest:
    """Preserve historical weather and refresh only the mutable days."""
    plan = TripPlan.model_validate(request.plan)
    rows = await trip_weather(plan.city, start=request.anchor_date, end=plan.end_date)
    plan.weather_info = [w for w in plan.weather_info if w.date < request.anchor_date] + [
        w for w in rows if request.anchor_date <= w.date <= plan.end_date
    ]
    rules = {rule["date"]: rule for rule in policies(trip_schedule_request(plan), plan.weather_info)}
    for day in plan.days:
        if day.date >= request.anchor_date and day.date in rules:
            day.weather_advice = "；".join(rules[day.date]["advice"])
    return request.model_copy(update={"plan": plan.model_dump()})


@router.post(
    "/replan",
    response_model=ReplanResponse,
    summary="动态重规划剩余行程",
    description="冻结已完成行程，根据勾选状态与新地点重排剩余日期"
)
async def replan_trip(request: ReplanRequest):
    """动态重规划剩余行程。"""
    try:
        plan, notices = await replan(await _refresh_replan_weather(request))
        return ReplanResponse(
            success=True,
            message="剩余行程重规划完成",
            data=plan,
            notices=notices,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重规划失败: {str(e)}")


@router.post(
    "/replan/stream",
    summary="流式动态重规划",
    description="流式返回重规划进度与最终剩余行程"
)
async def replan_trip_stream(request: ReplanRequest):
    """流式动态重规划。"""
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: dict) -> None:
        await queue.put(event)

    async def worker() -> None:
        try:
            plan, notices = await replan(await _refresh_replan_weather(request), emit=emit)
            await queue.put({
                "type": "result",
                "data": plan.model_dump(),
                "notices": notices,
            })
        except Exception as exc:
            await queue.put({"type": "error", "message": f"重规划失败: {exc}"})

    async def event_generator():
        task = asyncio.create_task(worker())
        try:
            while True:
                item = await queue.get()
                yield _format_sse(item, event=item.get("type", "message"))
                if item.get("type") in {"result", "error"}:
                    break
        finally:
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/health",
    summary="健康检查",
    description="检查旅行规划服务是否正常"
)
async def health_check():
    """健康检查"""
    try:
        planner = get_trip_planner_graph()
        
        return {
            "status": "healthy",
            "service": "trip-planner",
            "service_mode": "langgraph",
            "graph_compiled": planner.graph is not None,
        }
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"服务不可用: {str(e)}"
        )
