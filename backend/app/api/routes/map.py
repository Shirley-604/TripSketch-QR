"""地图服务API路由"""

from fastapi import APIRouter, HTTPException, Query
from typing import Literal, Optional
from ...models.schemas import (
    MapLeg,
    MapLegRequest,
    POIInfo,
    POISearchRequest,
    POISearchResponse,
    RouteRequest,
    RouteResponse,
    TravelPlace,
    WeatherResponse
)
from ...services.amap_service import get_amap_service
from ...services.amap_rest_service import AmapRESTService
from ...services.trip_weather import trip_weather
from ...services.map_selection import resolve_map_place
from ...services.discovery import search_travel_anchors
from ...config import get_settings

router = APIRouter(prefix="/map", tags=["地图服务"])


@router.get(
    "/poi",
    response_model=POISearchResponse,
    summary="搜索POI",
    description="根据关键词搜索POI(兴趣点)"
)
async def search_poi(
    keywords: str = Query(..., description="搜索关键词", example="故宫"),
    city: str = Query(..., description="城市", example="北京"),
    citylimit: bool = Query(True, description="是否限制在城市范围内")
):
    """
    搜索POI
    
    Args:
        keywords: 搜索关键词
        city: 城市
        citylimit: 是否限制在城市范围内
        
    Returns:
        POI搜索结果
    """
    try:
        # 获取服务实例
        service = get_amap_service()
        
        # 搜索POI
        pois = await service.search_poi(keywords, city, citylimit)
        
        return POISearchResponse(
            success=True,
            message="POI搜索成功",
            data=pois
        )
        
    except Exception as e:
        print(f"❌ POI搜索失败: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"POI搜索失败: {str(e)}"
        )


@router.get(
    "/weather",
    response_model=WeatherResponse,
    summary="查询天气",
    description="查询指定城市的天气信息"
)
async def get_weather(
    city: str = Query(..., description="城市名称", example="北京")
):
    """
    查询天气
    
    Args:
        city: 城市名称
        
    Returns:
        天气信息
    """
    rows = await trip_weather(city)
    return WeatherResponse(success=bool(rows), message="天气查询成功" if rows else "暂无可用预报", data=rows)


@router.post(
    "/route",
    response_model=RouteResponse,
    summary="规划路线",
    description="规划两点之间的路线"
)
async def plan_route(request: RouteRequest):
    """
    规划路线
    
    Args:
        request: 路线规划请求
        
    Returns:
        路线信息
    """
    try:
        # 获取服务实例
        service = get_amap_service()
        
        # 规划路线
        route_info = await service.plan_route(
            origin_address=request.origin_address,
            destination_address=request.destination_address,
            origin_city=request.origin_city,
            destination_city=request.destination_city,
            route_type=request.route_type
        )
        
        return RouteResponse(
            success=True,
            message="路线规划成功",
            data=route_info
        )
        
    except Exception as e:
        print(f"❌ 路线规划失败: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"路线规划失败: {str(e)}"
        )


@router.get(
    "/health",
    summary="健康检查",
    description="检查地图服务是否正常"
)
async def health_check():
    """健康检查"""
    try:
        # 检查服务是否可用
        service = get_amap_service()
        tool_count = await service.get_tool_count()
        
        return {
            "status": "healthy",
            "service": "map-service",
            "mcp_tools_count": tool_count,
            "adapter": "amap-" + get_settings().amap_transport,
        }
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"服务不可用: {str(e)}"
        )


@router.get("/selection/poi", response_model=POIInfo | None, summary="定位已选卡片地点")
async def locate_selected_place(
    city: str = Query(..., min_length=1, max_length=40),
    name: str = Query(..., min_length=1, max_length=160),
    category: str | None = None,
):
    try:
        return await resolve_map_place(AmapRESTService(), city, name, category)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.get("/travel-anchors", response_model=list[TravelPlace])
async def travel_anchors(
    city: str = Query(min_length=1, max_length=40), keywords: str = Query(min_length=1, max_length=80),
    kind: Literal["hotel", "flight", "rail", "metro", "coach", "hub"] = "hub",
):
    try:
        return await search_travel_anchors(city, keywords, kind)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.get("/district", response_model=str | None)
async def district_for_coordinates(
    longitude: float | None = Query(default=None, ge=-180, le=180),
    latitude: float | None = Query(default=None, ge=-85, le=85),
    address: str | None = Query(default=None, max_length=180),
    city: str = Query(min_length=1, max_length=40),
):
    from ...services.destination_scope import city_key
    try:
        service = AmapRESTService()
        if longitude is not None and latitude is not None:
            data = await service._request("geocode/regeo", location=f"{longitude:.6f},{latitude:.6f}")
            component = data.get("regeocode", {}).get("addressComponent", {})
        elif address:
            data = await service._request("geocode/geo", city=city, address=address)
            component = next(iter(data.get("geocodes") or []), {})
        else:
            return None
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    resolved_city = component.get("city") or component.get("province")
    district = component.get("district")
    return district if isinstance(district, str) and isinstance(resolved_city, str) and city_key(resolved_city) == city_key(city) else None


@router.post("/route/coordinates", response_model=MapLeg | None, summary="规划选卡地点之间的路线")
async def plan_map_leg(request: MapLegRequest):
    try:
        return await AmapRESTService().plan_map_leg(request)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@router.get('/static', summary='高德静态地图（密钥保留在服务端）')
async def static_map(
    longitude: float = Query(..., ge=-180, le=180),
    latitude: float = Query(..., ge=-90, le=90),
    zoom: int = Query(12, ge=1, le=17),
    marker: bool = True,
    large: bool = False,
):
    from fastapi import Response
    try:
        content, media_type = await AmapRESTService().static_map(longitude, latitude, zoom, marker=marker, large=large)
        return Response(content=content, media_type=media_type, headers={'Cache-Control': 'private, max-age=300'})
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
