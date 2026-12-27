"""POI相关API路由"""

import asyncio
from base64 import b64encode
import time
import json
import logging
import sqlite3
from datetime import date
from typing import Optional
from ...services.note_titles import format_note_title
from ...services.note_places import extract_note_places, summarize_place

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel

from ...models.schemas import RecommendationPlace, RecommendationRequest, RecommendationResponse
from ...services.amap_service import get_amap_service
from ...services.destination_scope import city_key
from ...services.recommendation_store import get_recommendation_store
from ...services.shanghai_photos import get_photo, _image_type
from ...services.shanghai_snapshot import (
    cache_place_insights, get_cached_place_notes, get_snapshot, start_refresh,
)
from ...services.discovery import FOOD_QUERIES, companion_hint, amap_places, exclude_closed_note_places, food_category, merge_places, search_place_cards
from ...services.card_photos import find_photo, remember_photos
from ...services.xiaohongshu_service import get_xiaohongshu_search_service

router = APIRouter(prefix="/poi", tags=["POI"])
logger = logging.getLogger(__name__)
_RECOMMENDATION_CACHE = {}
_RECOMMENDATION_TASKS = {}


class ShanghaiSnapshotDates(BaseModel):
    start_date: date | None = None
    end_date: date | None = None


@router.get("/shanghai-snapshot", summary="读取上海本地推荐快照")
def get_shanghai_snapshot(start_date: date | None = None, end_date: date | None = None):
    return get_snapshot(start_date, end_date)


@router.get("/shanghai-snapshot/photos/{place_id}", summary="读取上海选卡本地实景图片")
def get_shanghai_photo(place_id: int):
    photo = get_photo(place_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="暂无该地点的本地照片")
    content, media_type = photo
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "private, max-age=86400",
                        "X-Photo-Source": "xhs" if source == "小红书" else "amap"})


@router.post("/shanghai-snapshot/refresh", status_code=202, summary="后台更新上海推荐快照")
async def refresh_shanghai_snapshot(dates: ShanghaiSnapshotDates):
    if dates.start_date and dates.end_date and dates.start_date > dates.end_date:
        raise HTTPException(status_code=400, detail="返回日期须不早于出发日期")
    return start_refresh(
        _get_recommendations, dates.start_date, dates.end_date,
        fetch_food_insights=fetch_shanghai_food_insights, fetch_cached_insights=fetch_shanghai_cached_insights,
    )


class POIDetailResponse(BaseModel):
    """POI详情响应"""
    success: bool
    message: str
    data: Optional[dict] = None


@router.get("/search-cards", response_model=list[RecommendationPlace])
async def search_cards(
    city: str = Query(min_length=1, max_length=40), keywords: str = Query(min_length=1, max_length=80),
    start_date: date | None = None, end_date: date | None = None,
):
    try:
        cards = await search_place_cards(city, keywords, start_date.isoformat() if start_date else None,
                                        end_date.isoformat() if end_date else None)
        remember_photos(city, cards)
        return cards
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.post(
    "/recommendations",
    response_model=RecommendationResponse,
    summary="获取旅行推荐地点",
    description="查询高德地点，结合小红书笔记正文补充推荐。"
)
async def get_recommendations(request: RecommendationRequest, refresh: bool = False):
    key = request.model_dump_json()
    if refresh:
        _RECOMMENDATION_CACHE.pop(key, None)
    cached = _RECOMMENDATION_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < 300:
        return cached[1]
    if key not in _RECOMMENDATION_TASKS:
        async def fetch():
            try:
                result = await asyncio.wait_for(_get_recommendations(request), timeout=180)
                # 预取仍在进行的响应不缓存，避免把“未补齐”状态固化 5 分钟。
                if result.data and not result.prefetch_pending:
                    if len(_RECOMMENDATION_CACHE) >= 128:
                        _RECOMMENDATION_CACHE.pop(next(iter(_RECOMMENDATION_CACHE)))
                    _RECOMMENDATION_CACHE[key] = (time.monotonic(), result)
                return result
            except asyncio.TimeoutError:
                return RecommendationResponse(success=True, data=[], message="小红书查询耗时较长，本次已停止等待；请先挑选高德地点，稍后重试小红书。")
            finally:
                _RECOMMENDATION_TASKS.pop(key, None)
        _RECOMMENDATION_TASKS[key] = asyncio.create_task(fetch())
    return await asyncio.shield(_RECOMMENDATION_TASKS[key])


async def _get_recommendations(request: RecommendationRequest):
    """获取推荐地点"""
    try:
        normalized_source = (request.source or "local").strip().lower()
        if normalized_source not in {"local", "amap", "xiaohongshu", "hybrid"}:
            raise HTTPException(status_code=400, detail="source 仅支持 local、amap、xiaohongshu 或 hybrid")

        recommendations = []
        notices: list[str] = []

        notes = []
        if normalized_source == "local":
            places = get_recommendation_store().get_recommendations(city=request.city, preferences=request.preferences,
                    budget_level=request.budget_level, travel_companions=request.travel_companions, limit=request.limit)
            return RecommendationResponse(success=True, data=places, message="本地示例库")
        has_more = False
        if normalized_source in {"amap", "hybrid"}:
            try:
                recommendations, has_more = await amap_places(request)
            except ValueError as exc:
                notices.append(str(exc))

        prefetch_pending = False
        if normalized_source in {"xiaohongshu", "hybrid"}:
            xiaohongshu_service = get_xiaohongshu_search_service()
            preferences = [request.category or "旅行", companion_hint(request), *request.preferences]
            if request.category == "活动":
                preferences = [f"{request.start_date}至{request.end_date} 音乐节 美食节 脱口秀 快闪 展览", companion_hint(request)]
            elif request.category == "探索":
                preferences = ["小众店铺 特色小店 拍照机位 打卡", companion_hint(request)]
            elif request.category == "美食":
                preferences[0] = f"{FOOD_QUERIES.get(request.food_category, '美食')} 探店 招牌菜"
            xiaohongshu_recommendations, xiaohongshu_notices, xiaohongshu_meta = await asyncio.to_thread(
                xiaohongshu_service.search_notes,
                city=request.city,
                preferences=preferences,
                budget_level=request.budget_level,
                travel_companions=request.travel_companions,
                limit=min(request.limit, 3),
                return_meta=True,
            )
            xiaohongshu_recommendations, extraction_notices = await extract_note_places(xiaohongshu_recommendations, category=request.category, start_date=request.start_date, end_date=request.end_date)
            notices.extend(extraction_notices)
            notes = await exclude_closed_note_places(request.city, xiaohongshu_recommendations)
            if request.category == "美食":
                for note in notes:
                    note["food_category"] = food_category(note["name"], description=note.get("description", ""))
                if request.food_category:
                    notes = [row for row in notes if row["food_category"] == request.food_category]
            notices.extend(xiaohongshu_notices)
            prefetch_pending = bool(xiaohongshu_meta and not xiaohongshu_meta.get("complete"))

        recommendations = merge_places(recommendations, notes, request.limit)
        remember_photos(request.city, recommendations)
        amap_count = sum(p.get("source_type") == "amap" for p in recommendations)
        count_parts = []
        if amap_count:
            count_parts.append(f"高德 {amap_count} 个地点")
        if len(notes):
            count_parts.append(f"小红书提取 {len(notes)} 个地点")
        message = "；".join([*count_parts, *notices])
        return RecommendationResponse(
            success=True,
            message=message,
            data=recommendations,
            prefetch_pending=prefetch_pending,
            page=request.page,
            has_more=has_more,
        )
    except Exception as e:
        if isinstance(e, HTTPException):
            raise e
        print(f"❌ 获取推荐地点失败: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"获取推荐地点失败: {str(e)}"
        )


@router.get(
    "/detail/{poi_id}",
    response_model=POIDetailResponse,
    summary="获取POI详情",
    description="根据POI ID获取详细信息,包括图片"
)
async def get_poi_detail(poi_id: str):
    """
    获取POI详情
    
    Args:
        poi_id: POI ID
        
    Returns:
        POI详情响应
    """
    try:
        amap_service = get_amap_service()
        
        # 调用高德地图POI详情API
        result = amap_service.get_poi_detail(poi_id)
        
        return POIDetailResponse(
            success=True,
            message="获取POI详情成功",
            data=result
        )
        
    except Exception as e:
        print(f"❌ 获取POI详情失败: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"获取POI详情失败: {str(e)}"
        )


@router.get(
    "/search",
    summary="搜索POI",
    description="根据关键词搜索POI"
)
async def search_poi(keywords: str, city: str = "北京"):
    """
    搜索POI

    Args:
        keywords: 搜索关键词
        city: 城市名称

    Returns:
        搜索结果
    """
    try:
        amap_service = get_amap_service()
        result = amap_service.search_poi(keywords, city)

        return {
            "success": True,
            "message": "搜索成功",
            "data": result
        }

    except Exception as e:
        print(f"❌ 搜索POI失败: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"搜索POI失败: {str(e)}"
        )


@router.get("/photo", summary="查询经质检的小红书或高德地点照片")
async def get_attraction_photo(name: str, city: str = "", raw: bool = False):
    photo, source = await find_photo(city, name)
    if raw:
        if not photo:
            return Response(status_code=204)
        return Response(photo, media_type=_image_type(photo), headers={"Cache-Control": "private, max-age=86400",
                        "X-Photo-Source": "xhs" if source == "小红书" else "amap"})
    url = f"data:{_image_type(photo)};base64,{b64encode(photo).decode()}" if photo else None
    return {"success": True, "data": {"name": name, "photo_url": url, "source": source}}


class PlaceInsightsRequest(BaseModel):
    city: str
    name: str
    category: str | None = None


@router.post("/place-insights", summary="提取小红书用户帖中的推荐与避雷")
async def get_place_insights(request: PlaceInsightsRequest):
    try:
        return await asyncio.wait_for(_get_place_insights(request), timeout=180)
    except asyncio.TimeoutError:
        return {"success": True, "data": None, "message": "笔记读取超时，请稍后按需重试；不影响挑选地点"}


async def fetch_shanghai_cached_insights(name: str, category: str, notes: list[dict]):
    return await _get_place_insights(
        PlaceInsightsRequest(city="上海", name=name, category=category), cache=False, notes=notes,
    )


async def fetch_shanghai_food_insights(name: str):
    request = PlaceInsightsRequest(city="上海", name=name, category="美食")
    cached = await asyncio.to_thread(get_cached_place_notes, name)
    return await _get_place_insights(
        request, cache=False, notes=cached if len(cached) >= 2 else None, note_limit=3,
    )


async def _get_place_insights(
    request: PlaceInsightsRequest, *, cache: bool = True, notes: list[dict] | None = None,
    note_limit: int = 5,
):
    notices = []
    if notes is None and city_key(request.city) == "上海":
        stored = await asyncio.to_thread(get_cached_place_notes, request.name)
        if stored:
            notes = stored[:note_limit]
    if notes is None:
        notes, notices = await asyncio.to_thread(
            get_xiaohongshu_search_service().search_place_notes,
            city=request.city, name=request.name, category=request.category, limit=note_limit,
        )
    if not notes:
        return {"success": True, "data": None,
                "message": "；".join(notices) or "未找到该地点可引用的小红书正文"}
    summary, summary_notices = await summarize_place(request.name, notes, category=request.category)
    if summary is None:
        return {"success": True, "data": None,
                "message": "；".join(notices + summary_notices) or "综合总结暂不可用"}
    sources: list[dict] = []
    for note in notes:
        url = note.get("source_url")
        if not url or any(item["url"] == url for item in sources):
            continue
        author = note.get("source_name", "")
        sources.append({
            "title": format_note_title(note.get("name"), note.get("description")),
            "author": author,
            "url": url,
        })
    data = {
        "recommendation_summary": summary["recommendation_summary"],
        "avoidance_summary": summary["avoidance_summary"],
        "source_count": len(notes),
        "sources": sources,
        "source_name": f"小红书 · 综合 {len(notes)} 篇笔记",
        "source_url": sources[0]["url"] if sources else "",
    }
    if cache and request.city.strip() in {"上海", "上海市"}:
        try:
            await asyncio.to_thread(cache_place_insights, request.name, data, category=request.category)
        except (OSError, ValueError, sqlite3.Error):
            logger.warning("Unable to save Shanghai place insights", exc_info=True)
    return {"success": True, "data": data, "message": f"综合 {len(notes)} 篇小红书笔记正文整理"}
