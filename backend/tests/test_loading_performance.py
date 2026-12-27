import asyncio
import time
import pytest
from app.api.routes import poi
from app.models.schemas import RecommendationRequest, RecommendationResponse
from app.services.amap_rest_service import AmapRESTService, _CACHE, _INFLIGHT
from app.services.xhs_mcp import XhsMCP, _LOCK


@pytest.mark.asyncio
async def test_map_queries_coalesce_and_cache(monkeypatch):
    monkeypatch.setattr('app.config.settings.amap_api_key', 'test-only')
    _CACHE.clear(); _INFLIGHT.clear()
    calls=[]
    async def fetch(self,path,**params):
        calls.append(path)
        await asyncio.sleep(.01)
        return {'status':'1','pois':[{'name':'真实地点'}]}
    monkeypatch.setattr(AmapRESTService,'_fetch',fetch)
    service=AmapRESTService()
    a,b=await asyncio.gather(service._request('place/text',city='北京'),service._request('place/text',city='北京'))
    a['pois'].clear()
    c=await service._request('place/text',city='北京')
    assert len(calls)==1
    assert b['pois'] and c['pois']


@pytest.mark.asyncio
async def test_recommendation_requests_share_extraction(monkeypatch):
    poi._RECOMMENDATION_CACHE.clear();poi._RECOMMENDATION_TASKS.clear()
    calls=[]
    async def fetch(request):
        calls.append(request.city)
        await asyncio.sleep(.01)
        return RecommendationResponse(success=True,data=[],message='完成')
    monkeypatch.setattr(poi,'_get_recommendations',fetch)
    request=RecommendationRequest(city='北京',source='amap')
    await asyncio.gather(poi.get_recommendations(request),poi.get_recommendations(request))
    assert calls==['北京']


def test_foreground_query_waits_for_browser_lock(monkeypatch):
    # 前台请求在浏览器锁被占时阻塞等待，保持串行约束；不再立即返回空列表。
    import threading
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    def fail_request(*args, **kwargs):
        raise ValueError('simulated MCP unavailable')
    monkeypatch.setattr(XhsMCP, 'request', fail_request)
    acquired=threading.Event(); release=threading.Event()
    def hold():
        with _LOCK:
            acquired.set(); release.wait(2)
    worker=threading.Thread(target=hold)
    timer=threading.Timer(0.3, release.set)
    timer.start(); worker.start(); acquired.wait(1)
    try:
        started=time.monotonic()
        # MCP 未运行，拿到锁后的搜索会抛错；关键是调用先等待了锁而非立即返回“其他查询”。
        with pytest.raises(ValueError):
            XhsMCP().search_bodies('未缓存的新词', 3)
        assert time.monotonic()-started >= 0.25
    finally:
        release.set(); worker.join(); timer.join()


@pytest.mark.asyncio
async def test_manual_refresh_does_not_reuse_cached_recommendations(monkeypatch):
    monkeypatch.setattr(poi, '_RECOMMENDATION_CACHE', {})
    monkeypatch.setattr(poi, '_RECOMMENDATION_TASKS', {})
    request = RecommendationRequest(city='上海', source='xiaohongshu')
    key = request.model_dump_json()
    cached = RecommendationResponse(success=True, message='缓存')
    poi._RECOMMENDATION_CACHE[key] = (time.monotonic(), cached)

    async def fetch(_):
        return RecommendationResponse(success=True, message='重新获取')

    monkeypatch.setattr(poi, '_get_recommendations', fetch)
    assert (await poi.get_recommendations(request)).message == '缓存'
    assert (await poi.get_recommendations(request, refresh=True)).message == '重新获取'
