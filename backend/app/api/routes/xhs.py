"""只开放本机登录和只读连接检查，不转发发帖或互动接口。"""
import asyncio
import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from ...config import get_settings
from ...services.xhs_mcp import XhsMCP
router = APIRouter(prefix='/xiaohongshu', tags=['小红书连接'])

@router.get('/status')
async def status(response: Response, scanning: bool = False):
    response.headers['Cache-Control'] = 'no-store'
    settings = get_settings()
    model_configured = bool(settings.llm_api_key or settings.openai_api_key)
    state = dict(connected=False, logged_in=None, model_configured=model_configured)
    service = XhsMCP()
    try:
        async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
            health = await client.get(service.settings.xiaohongshu_mcp_url.rstrip('/') + '/health')
            health.raise_for_status()
            if health.json().get('data', {}).get('status') != 'healthy':
                return {**state, 'message': '本机小红书服务尚未就绪'}
    except (httpx.HTTPError, ValueError):
        return {**state, 'message': '无法确认本机小红书服务在线，请检查启动窗口'}
    state['connected'] = True
    try:
        if scanning:
            problem = await asyncio.to_thread(service.scan_problem)
            if problem:
                return {**state, 'logged_in': False, 'scan_ended': True, 'message': problem}
        result = await asyncio.to_thread(service.status)
        confirmed = result.get('is_logged_in')
        if not isinstance(confirmed, bool):
            raise ValueError('本机服务未返回明确的登录状态')
        state['logged_in'] = confirmed
    except ValueError as exc:
        state['message'] = str(exc)
    return state


@router.post('/qrcode')
async def qrcode(request: Request, response: Response):
    if request.headers.get('origin') not in (None, 'http://127.0.0.1:5173', 'http://localhost:5173'):
        raise HTTPException(status_code=403, detail='请在本机旅绘页面获取二维码')
    response.headers['Cache-Control'] = 'no-store'
    try:
        result = await asyncio.to_thread(XhsMCP().qrcode)
        return {'logged_in': bool(result.get('is_logged_in')), 'image': result.get('img', ''), 'timeout': result.get('timeout', '')}
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
