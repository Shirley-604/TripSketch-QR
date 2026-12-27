"""Server-side AMap Web Service adapter. Never return the API key to clients."""
import json
import asyncio
import time
from copy import deepcopy

_CACHE = {}
_INFLIGHT = {}
import httpx
from .amap_service import AmapService
from ..config import get_settings
from ..models.schemas import Location, MapLeg, MapLegRequest, RoutePoint


class AmapRESTService(AmapService):
    def __init__(self):
        self.key = get_settings().amap_api_key
        if not self.key:
            raise ValueError('AMAP_API_KEY未配置')

    async def _request(self, path, *, version='v3', **params):
        key = (self.key, version, path, json.dumps(params, sort_keys=True, ensure_ascii=False))
        cached = _CACHE.get(key)
        if cached and time.monotonic() - cached[0] < 300:
            return deepcopy(cached[1])
        if key not in _INFLIGHT:
            async def fetch():
                try:
                    for delay in (0.4, 0.9, None):
                        try:
                            data = await self._fetch(path, version=version, **params)
                            break
                        except ValueError as exc:
                            if delay is None or "CUQPS_HAS_EXCEEDED_THE_LIMIT" not in str(exc):
                                raise
                            await asyncio.sleep(delay)
                    if len(_CACHE) >= 256:
                        _CACHE.pop(next(iter(_CACHE)))
                    _CACHE[key] = (time.monotonic(), data)
                    return data
                finally:
                    _INFLIGHT.pop(key, None)
            _INFLIGHT[key] = asyncio.create_task(fetch())
        return deepcopy(await asyncio.shield(_INFLIGHT[key]))

    async def _fetch(self, path, *, version='v3', **params):
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                response = await client.get(f'https://restapi.amap.com/{version}/{path}',
                                            params={**params, 'key': self.key})
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError):
            raise ValueError('高德服务连接失败，请稍后重试') from None
        if data.get('status') != '1':
            raise ValueError('高德服务返回错误：'+str(data.get('info', '未知错误')))
        return data

    async def search_text(self, keywords, city, citylimit=True):
        return json.dumps(await self._request('place/text', keywords=keywords, city=city,
                                              citylimit=str(citylimit).lower(), offset=10), ensure_ascii=False)

    async def weather_text(self, city):
        geo = await self._request('geocode/geo', address=city, city=city)
        if not geo.get('geocodes'):
            return json.dumps({'forecasts': []})
        return json.dumps(await self._request('weather/weatherInfo', city=geo['geocodes'][0]['adcode'], extensions='all'), ensure_ascii=False)

    async def geocode(self, address, city=None):
        data = await self._request('geocode/geo', address=address, **({'city': city} if city else {}))
        rows = data.get('geocodes', [])
        if not rows:
            return None
        lng, lat = rows[0]['location'].split(',')
        return Location(longitude=float(lng), latitude=float(lat))

    async def get_poi_detail(self, poi_id):
        return await self._request('place/detail', id=poi_id)

    async def get_tool_count(self):
        await self._request('geocode/geo', address='北京市')
        return 6

    async def plan_route(self, origin_address, destination_address, origin_city=None, destination_city=None, route_type='walking'):
        origin = await self.geocode(origin_address, origin_city)
        destination = await self.geocode(destination_address, destination_city)
        if not origin or not destination:
            return {}
        params = {'origin': f'{origin.longitude},{origin.latitude}', 'destination': f'{destination.longitude},{destination.latitude}'}
        if route_type == 'transit':
            params.update(city=origin_city or destination_city or '', cityd=destination_city or origin_city or '')
        data = await self._request('direction/'+{'walking':'walking','driving':'driving','transit':'transit/integrated'}.get(route_type, 'walking'), **params)
        route = data.get('route', {})
        rows = route.get('transits' if route_type == 'transit' else 'paths', [])
        if not rows:
            return {}
        row = rows[0]
        return {'distance': float(row.get('distance') or 0), 'duration': int(float(row.get('duration') or 0)),
                'route_type': route_type, 'description': '；'.join(step.get('instruction','') for step in row.get('steps', [])) or '高德公交换乘方案'}

    async def _subway_routes(self, params, request):
        try:
            data = await self._request("geocode/regeo", location=params["destination"])
            code = data.get("regeocode", {}).get("addressComponent", {}).get("citycode")
            if not isinstance(code, str) or not code.isdigit():
                return None
            schedule = {}
            if request.travel_date and request.travel_time:
                schedule = {"date": request.travel_date.isoformat(), "time": request.travel_time.replace(":", "-")}
            return await self._request(
                "direction/transit/integrated", version="v5", **params, **schedule,
                city1=code, city2=code, strategy=7, show_fields="cost,polyline", AlternativeRoute=5,
            )
        except ValueError:
            return None

    async def plan_map_leg(self, request: MapLegRequest) -> MapLeg | None:
        from .travel_timing import distance_km

        nearby = request.mode == "transit" and distance_km(request.origin, request.destination) < 1.5
        try:
            leg = await self._map_leg(request)
        except ValueError:
            if not nearby:
                raise
            leg = None
        if nearby and (not leg or not leg.paths):
            try:
                walk = await self._map_leg(request.model_copy(update={"mode": "walking"}))
                if walk and (walk.paths or not leg):
                    return walk.model_copy(update={"mode": "walking"})
            except ValueError:
                pass
        return leg

    async def _map_leg(self, request: MapLegRequest) -> MapLeg | None:
        if request.origin == request.destination:
            return MapLeg(distance=0, duration=0, paths=[])

        def coordinate(point: RoutePoint) -> str:
            return f"{point.longitude:.6f},{point.latitude:.6f}"

        params = {"origin": coordinate(request.origin), "destination": coordinate(request.destination)}
        modes = {"walking": "walking", "driving": "driving", "transit": "transit/integrated"}
        subway = request.mode == "transit" and request.prefer_subway
        data = await self._subway_routes(params, request) if subway else None
        if not data or not (data.get("route") or {}).get("transits"):
            if request.mode == "transit":
                params.update(city=request.city, cityd=request.city)
                if request.travel_date and request.travel_time:
                    params.update(date=request.travel_date.isoformat(), time=request.travel_time)
            data = await self._request(f"direction/{modes[request.mode]}", **params)
        route = data.get("route") or {}
        rows = route.get("transits" if request.mode == "transit" else "paths") or []
        if not rows:
            return None

        def duration(row):
            cost = row.get("cost")
            value = cost.get("duration") if isinstance(cost, dict) else row.get("duration")
            try:
                return int(float(value))
            except (ValueError, TypeError):
                return 0

        def has_subway(row):
            return any("地铁" in (line.get("type") or "")
                       for segment in row.get("segments") or []
                       for line in (segment.get("bus") or {}).get("buslines") or [])

        preferred = [candidate for candidate in rows if subway and has_subway(candidate) and duration(candidate)]
        row = min(preferred, key=duration) if preferred else rows[0]
        if request.mode == "transit":
            sections = []
            for segment in row.get("segments") or []:
                walking = segment.get("walking") or {}
                bus = segment.get("bus") or {}
                taxi = segment.get("taxi") or {}
                sections.extend(walking.get("steps") or [])
                sections.extend((bus.get("buslines") or [])[:1])
                if isinstance(taxi, dict):
                    sections.append(taxi)
        else:
            sections = row.get("steps") or []

        paths = []
        for section in sections:
            polyline = section.get("polyline")
            if not isinstance(polyline, str) or not polyline:
                continue
            try:
                points = []
                for pair in polyline.split(";"):
                    lng, lat = pair.split(",")
                    points.append(RoutePoint(longitude=float(lng), latitude=float(lat)))
            except ValueError:
                continue
            if len(points) > 1:
                paths.append(points)
        fare = None
        if request.mode == "transit":
            try:
                raw_cost = row.get("cost")
                cost = float(raw_cost.get("transit_fee") if isinstance(raw_cost, dict) else raw_cost)
                if 0 <= cost < 1000:
                    fare = cost
            except (TypeError, ValueError):
                pass
        seconds = duration(row)
        if seconds <= 0:
            return None
        return MapLeg(
            fare=fare,
            distance=float(row.get("distance") or 0),
            duration=seconds,
            paths=paths,
        )

    async def static_map(self, longitude, latitude, zoom=12, marker=True, large=False):
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                coordinate = f"{longitude:.6f},{latitude:.6f}"
                params = {"key": self.key, "location": coordinate, "zoom": zoom, "size": "1024*560" if large else "750*400"}
                if marker:
                    params["markers"] = f"mid,0x438453,A:{coordinate}"
                response = await client.get("https://restapi.amap.com/v3/staticmap", params=params)
                response.raise_for_status()
                if not response.headers.get('content-type','').startswith('image/'):
                    data=response.json()
                    raise ValueError('高德静态地图不可用：'+str(data.get('info','未知错误')))
                return response.content, response.headers['content-type']
        except httpx.HTTPError:
            raise ValueError('高德静态地图连接失败') from None
