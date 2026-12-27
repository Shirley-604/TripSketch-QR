import json
import time
import httpx
import pytest
from app.services.xhs_mcp import (
    XhsMCP, _CACHE, _NOTE_CACHE, _PREFETCH_INFLIGHT, _wall_to_monotonic,
)


@pytest.fixture(autouse=True)
def isolate_note_caches(monkeypatch):
    # 单元测试不读写 SQLite 持久化缓存，保证用例之间互不污染。
    monkeypatch.setattr('app.services.xhs_mcp._load_persisted_note', lambda note_id: None)
    monkeypatch.setattr('app.services.xhs_mcp._persist_note_detail', lambda note_id, note: None)
    _CACHE.clear()
    _NOTE_CACHE.clear()
    _PREFETCH_INFLIGHT.clear()
    yield
    _CACHE.clear()
    _NOTE_CACHE.clear()
    _PREFETCH_INFLIGHT.clear()


def _wait_prefetch(query, expected_rows, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = _CACHE.get(query)
        if state and len(state['rows']) == expected_rows:
            return state
        time.sleep(0.02)
    return _CACHE.get(query)


@pytest.mark.parametrize("reason,expected", [
    ("xhs_login_page_300011", "300011"),
    ("xhs_login_page_error", "登录错误页"),
    ("xhs_login_page_error:123456", "错误码 123456"),
    ("xhs_login_page_error:300012", "网络存在风险"),
    ("xhs_qr_unavailable", "未显示登录二维码"),
])
def test_qr_error_redacts_private_details(reason, expected):
    def handler(request):
        return httpx.Response(500, json={"details": reason + " private-info"})
    with pytest.raises(ValueError, match=expected) as exc:
        XhsMCP(httpx.MockTransport(handler)).qrcode()
    assert "private-info" not in str(exc.value)


@pytest.mark.parametrize("state,expected", [
    ("network_restricted","300012"), ("save_failed","保存"), ("rejected","错误页"),
    ("closed","结束"), ("expired","超时"), ("confirmed",None), ("",None)
])
def test_scan_problem(state, expected):
    def handler(request):
        assert request.url.path == "/api/v1/login/scan"
        return httpx.Response(200,json={"success":True,"data":{"state":state, "private":"example"}})
    result = XhsMCP(httpx.MockTransport(handler)).scan_problem()
    if expected:
        assert expected in result and "example" not in result
    else:
        assert result is None


def test_search_fetches_full_body_and_keeps_original_link(monkeypatch):
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    calls=[]
    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith('/login/status'):
            data={'is_logged_in':True}
        elif request.url.path.endswith('/feeds/search'):
            data={'feeds':[{'id':'note123','xsecToken':'public-link-token','noteCard':{'displayTitle':'只有标题'}}]}
        else:
            body=json.loads(request.content)
            assert body=={'feed_id':'note123','xsec_token':'public-link-token','load_all_comments':False}
            data={'data':{'note':{'title':'真实游记','desc':'故宫值得去，周末人较多','imageList':[{'urlDefault':'https://example.com/photo.jpg'}]}}}
        return httpx.Response(200,json={'success':True,'data':data})
    service=XhsMCP(httpx.MockTransport(handler))
    notes,notices,meta=service.search_bodies('北京故宫',3)
    assert notes[0]['desc']=='故宫值得去，周末人较多'
    assert 'xsec_token=public-link-token' in notes[0]['url']
    assert notes[0]['image_url']=='https://example.com/photo.jpg'
    assert not notices
    assert meta['note_count']==1 and meta['complete'] is False
    service.search_bodies('北京故宫',3)
    assert calls == ["/api/v1/feeds/search", "/api/v1/feeds/detail"]


def test_not_logged_in_does_not_search(monkeypatch):
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: None)
    _CACHE.clear()
    def handler(request):
        assert request.url.path.endswith('/login/status')
        return httpx.Response(200,json={'success':True,'data':{'is_logged_in':False}})
    notes,notices,meta=XhsMCP(httpx.MockTransport(handler)).search_bodies('上海',3)
    assert not notes and '扫码登录' in notices[0]
    assert meta['complete'] is False


def test_qr_login_only_uses_qr_and_status(monkeypatch):
    calls = []
    def handler(request):
        calls.append((request.method, request.url.path))
        data = {"is_logged_in": False, "img": "test", "timeout": "4m0s"} if len(calls) == 1 else {"is_logged_in": True}
        return httpx.Response(200, json={"success": True, "data": data})
    service = XhsMCP(httpx.MockTransport(handler))
    monkeypatch.setattr(service, "has_saved_session", lambda: True)
    assert service.qrcode()["img"] == "test"
    assert service.status()["is_logged_in"] is True
    assert calls == [("GET", "/api/v1/login/qrcode"), ("GET", "/api/v1/login/status")]


def test_missing_body_is_never_replaced_by_search_title(monkeypatch):
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    def handler(request):
        if request.url.path.endswith('/login/status'): data={'is_logged_in':True}
        elif request.url.path.endswith('/feeds/search'):data={'feeds':[{'id':'x','xsecToken':'t','noteCard':{'displayTitle':'假装正文'}}]}
        else:data={'data':{'note':{'title':'只有标题'}}}
        return httpx.Response(200,json={'success':True,'data':data})
    notes,notices,meta=XhsMCP(httpx.MockTransport(handler)).search_bodies('杭州',3)
    assert not notes and notices
    assert meta['note_count']==0


def test_search_and_detail_use_separate_timeouts(monkeypatch):
    import app.services.xhs_mcp as mod
    mod._SHARED_CLIENT = None
    timeouts=[]
    class Client:
        def __init__(self,**kwargs): timeouts.append(kwargs.get('timeout'))
        def request(self,*args,**kwargs):
            timeouts.append(kwargs.get('timeout'))
            return httpx.Response(200,json={'success':True,'data':{}},request=httpx.Request('GET','http://localhost/test'))
    monkeypatch.setattr(mod.httpx,'Client',Client)
    try:
        XhsMCP().request('GET','/feeds/search')
        XhsMCP().request('POST','/feeds/detail',json={'feed_id':'x'})
        assert timeouts[0] >= 60
        assert timeouts[-1] == 25
    finally:
        mod._SHARED_CLIENT = None


def test_note_level_cache_is_shared_across_queries(monkeypatch):
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    _NOTE_CACHE.clear()
    detail_calls=[]
    def handler(request):
        if request.url.path.endswith('/feeds/search'):
            data={'feeds':[{'id':'shared-note','xsecToken':'tok'}]}
        else:
            detail_calls.append(json.loads(request.content)['feed_id'])
            data={'data':{'note':{'desc':'这家咖啡店很不错','title':'探店'}}}
        return httpx.Response(200,json={'success':True,'data':data})
    service=XhsMCP(httpx.MockTransport(handler))
    first,_,_=service.search_bodies('上海 咖啡',2)
    second,_,_=service.search_bodies('上海 探店',2)
    assert first[0]['id'] == second[0]['id'] == 'shared-note'
    # 不同查询命中同一篇笔记，只应驱动浏览器打开一次详情。
    assert detail_calls == ['shared-note']


def test_immediate_return_limits_notes_and_prefetches_rest(monkeypatch):
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    _NOTE_CACHE.clear()
    def handler(request):
        if request.url.path.endswith('/feeds/search'):
            data={'feeds':[
                {'id':'n1','xsecToken':'t1'},
                {'id':'n2','xsecToken':'t2'},
                {'id':'n3','xsecToken':'t3'},
            ]}
        else:
            feed_id=json.loads(request.content)['feed_id']
            data={'data':{'note':{'desc':'正文 '+feed_id,'title':feed_id}}}
        return httpx.Response(200,json={'success':True,'data':data})
    service=XhsMCP(httpx.MockTransport(handler))
    # 固定整体上限为 3，覆盖本地 .env 中 RESULT_LIMIT=2 的配置。
    monkeypatch.setattr(service.settings, 'xiaohongshu_result_limit', 3)
    rows,notices,meta=service.search_bodies('北京 景点',3)
    # 同步阶段只返回前两篇，用户先看到卡片。
    assert [row['id'] for row in rows] == ['n1','n2']
    assert meta['complete'] is False
    state=_wait_prefetch('北京 景点', 3)
    # 后台预取完成后，查询缓存补齐第三篇并标记完成。
    assert [row['id'] for row in state['rows']] == ['n1','n2','n3']
    assert state['complete'] is True


def test_cached_query_is_served_while_browser_lock_held(monkeypatch):
    # 评审意见 P2：后台预取持锁期间，同词请求应直接读缓存而非返回空。
    import threading
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    _CACHE['锁内同词'] = {
        'rows': [{'id': 'cached-note', 'desc': '已有缓存正文'}],
        'saved_at': time.monotonic(), 'target': 2, 'complete': False,
        'candidates': [('cached-note', 'tok'), ('next-note', 'tok2')],
    }
    from app.services.xhs_mcp import _LOCK
    monkeypatch.setattr(XhsMCP, '_schedule_prefetch', lambda *args: False)
    acquired = threading.Event(); release = threading.Event()
    def hold():
        with _LOCK:
            acquired.set(); release.wait(2)
    worker = threading.Thread(target=hold)
    worker.start(); acquired.wait(1)
    try:
        started = time.monotonic()
        rows, notices, meta = XhsMCP().search_bodies('锁内同词', 3)
        # 不等待浏览器锁，立即拿到已缓存的笔记。
        assert time.monotonic() - started < 0.2
        assert rows[0]['id'] == 'cached-note'
        assert not notices
        assert meta['complete'] is False
    finally:
        release.set(); worker.join()


def test_incomplete_cache_hit_reschedules_deduped_prefetch(monkeypatch):
    # 评审意见 P2：预取线程退出后，命中未完成缓存会重新调度补齐且同词去重。
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    _PREFETCH_INFLIGHT.clear()
    _CACHE['待补齐'] = {
        'rows': [{'id': 'n1', 'desc': '第一篇正文'}],
        'saved_at': time.monotonic(), 'target': 2, 'complete': False,
        'candidates': [('n1', 't1'), ('n2', 't2')],
    }
    detail_calls = []
    def handler(request):
        detail_calls.append(json.loads(request.content)['feed_id'])
        return httpx.Response(200, json={'success': True,
            'data': {'data': {'note': {'desc': '第二篇正文', 'title': 'n2'}}}})
    service = XhsMCP(httpx.MockTransport(handler))
    rows, _notices, meta = service.search_bodies('待补齐', 2)
    assert [r['id'] for r in rows] == ['n1']
    # 重复命中不会重复调度同一查询的预取。
    service.search_bodies('待补齐', 2)
    state = _wait_prefetch('待补齐', 2)
    assert [r['id'] for r in state['rows']] == ['n1', 'n2']
    assert state['complete'] is True
    assert detail_calls == ['n2']


def test_sqlite_backfill_preserves_original_saved_at(monkeypatch):
    # 评审意见 P3：SQLite 回填内存时保留原始保存时间，两层缓存同时过期。
    _NOTE_CACHE.clear()
    original_saved_at = time.time() - 6 * 3600 - 1
    payload = {'id': 'old-note', 'desc': '早已过期的正文'}
    monkeypatch.setattr(
        'app.services.xhs_mcp._load_persisted_note',
        lambda note_id: (payload, original_saved_at),
    )
    service = XhsMCP()
    row, error = service._read_note('old-note', 'tok')
    # 换算后的 monotonic 锚点对应同一保存时刻，已超过 TTL，不应再当作有效缓存。
    assert row == payload and error is None
    anchor = _NOTE_CACHE['old-note'][0]
    assert time.monotonic() - anchor > 6 * 3600


def test_wall_to_monotonic_keeps_original_age():
    wall_saved_at = time.time() - 120.0
    anchor = _wall_to_monotonic(wall_saved_at)
    # 换算误差应在毫秒级，原始存活时长保持不变。
    assert abs((time.monotonic() - anchor) - 120.0) < 0.1


def test_unavailable_note_does_not_discard_other_results(monkeypatch):
    _CACHE.clear()
    monkeypatch.setattr(XhsMCP,'has_saved_session',lambda self:True)
    def handler(request):
        if request.url.path.endswith('/feeds/search'):
            return httpx.Response(200,json={'success':True,'data':{'feeds':[{'id':'bad','xsecToken':'a'},{'id':'good','xsecToken':'b'}]}})
        if json.loads(request.content)['feed_id']=='bad':
            return httpx.Response(500,json={'message':'note unavailable'})
        return httpx.Response(200,json={'success':True,'data':{'data':{'note':{'desc':'颐和园值得去','title':'游记'}}}})
    rows,notices,meta=XhsMCP(httpx.MockTransport(handler)).search_bodies('regression',1)
    assert rows[0]['id']=='good'
    assert notices
    assert meta['note_count']==1


def test_search_place_bodies_reads_up_to_five_notes(monkeypatch):
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    detail_calls=[]
    def handler(request):
        if request.url.path.endswith('/feeds/search'):
            data={'feeds':[{'id':f'p{i}','xsecToken':f't{i}'} for i in range(6)]}
        else:
            feed_id=json.loads(request.content)['feed_id']
            detail_calls.append(feed_id)
            data={'data':{'note':{'desc':f'正文 {feed_id}','title':feed_id}}}
        return httpx.Response(200,json={'success':True,'data':data})
    service=XhsMCP(httpx.MockTransport(handler))
    rows,notices=service.search_place_bodies('上海 咖啡 旅游攻略')
    # 一张卡片最多聚合 5 篇，第 6 个候选不读取。
    assert [r['id'] for r in rows] == [f'p{i}' for i in range(5)]
    assert detail_calls == [f'p{i}' for i in range(5)]
    assert not notices
    state=_CACHE['上海 咖啡 旅游攻略']
    assert state['complete'] is True and state['target'] == 5
    # 再次调用命中完整缓存，不产生新的搜索或详情请求。
    cached_rows,_=service.search_place_bodies('上海 咖啡 旅游攻略')
    assert [r['id'] for r in cached_rows] == [f'p{i}' for i in range(5)]
    assert detail_calls == [f'p{i}' for i in range(5)]


def test_search_place_bodies_skips_failed_notes(monkeypatch):
    monkeypatch.setattr(XhsMCP, "has_saved_session", lambda self: True)
    _CACHE.clear()
    def handler(request):
        if request.url.path.endswith('/feeds/search'):
            data={'feeds':[{'id':'bad','xsecToken':'a'},
                           {'id':'ok1','xsecToken':'b'},
                           {'id':'ok2','xsecToken':'c'}]}
        else:
            feed_id=json.loads(request.content)['feed_id']
            if feed_id=='bad':
                return httpx.Response(500,json={'message':'unavailable'})
            data={'data':{'note':{'desc':f'正文 {feed_id}','title':feed_id}}}
        return httpx.Response(200,json={'success':True,'data':data})
    service=XhsMCP(httpx.MockTransport(handler))
    rows,notices=service.search_place_bodies('北京 美食 旅游攻略')
    # 失败笔记跳过，其余两篇照常返回，卡片仍可生成综合总结。
    assert [r['id'] for r in rows] == ['ok1','ok2']
    assert notices
