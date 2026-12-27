"""本地 xiaohongshu-mcp 的只读适配；不向前端暴露会话凭证。"""
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from ..config import get_settings, PROJECT_ROOT

# 浏览器串行锁：只有真正驱动 MCP（搜索/详情）的代码才需要持有。
_LOCK = threading.RLock()

# 内存状态锁：保护查询缓存结构与预取在途集合；不与浏览器锁嵌套持有。
_STATE_LOCK = threading.Lock()

# 查询级缓存，key 为查询词，value 为状态字典：
# rows（笔记正文行）、saved_at（monotonic 锚点）、target（目标篇数）、
# complete（是否已补齐到目标）、candidates（搜索候选 note_id/token 列表）。
_CACHE: dict[str, dict] = {}
_QUERY_CACHE_TTL = 15 * 60

# 笔记级缓存：同一篇笔记可在不同分类/查询中复用，避免重复驱动浏览器。
_NOTE_CACHE: dict[str, tuple[float, dict]] = {}
_NOTE_CACHE_TTL = 6 * 3600

# 先同步返回的笔记数量；其余候选在后台预取。
_IMMEDIATE_NOTE_LIMIT = 2

# 预取线程等待浏览器锁的最长时间；超时让位，等待下次缓存命中重新调度。
_PREFETCH_LOCK_WAIT = 30.0
_PREFETCH_INFLIGHT: set[str] = set()

# 单地点综合总结读取的笔记上限：一张卡片最多聚合 5 篇笔记。
_PLACE_INSIGHT_NOTE_LIMIT = 5

_HTTP_LOCK = threading.Lock()
_SHARED_CLIENT: httpx.Client | None = None


def _cache_db_path() -> Path:
    settings = get_settings()
    db_path = Path(settings.sqlite_db_path)
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / "backend" / db_path
    return db_path.parent / "xhs_note_cache.sqlite3"


def _load_persisted_note(note_id: str) -> tuple[dict, float] | None:
    try:
        with sqlite3.connect(_cache_db_path()) as conn:
            row = conn.execute(
                "SELECT saved_at, payload FROM cached_note_details WHERE note_id = ?",
                (note_id,),
            ).fetchone()
        if not row:
            return None
        saved_at, payload = row
        # SQLite 使用墙上时间判定原始有效期；过期数据不得回填内存。
        if time.time() - float(saved_at) > _NOTE_CACHE_TTL:
            return None
        return json.loads(payload), float(saved_at)
    except (OSError, sqlite3.Error, ValueError):
        return None


def _wall_to_monotonic(wall_saved_at: float) -> float:
    # 以“已存活时长”把墙上时间换算成 monotonic 锚点，保留原始保存时间。
    age = max(0.0, time.time() - float(wall_saved_at))
    return time.monotonic() - age


def _persist_note_detail(note_id: str, note: dict) -> None:
    try:
        path = _cache_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cached_note_details (
                    note_id TEXT PRIMARY KEY,
                    saved_at REAL NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT OR REPLACE INTO cached_note_details (note_id, saved_at, payload) VALUES (?, ?, ?)",
                (note_id, time.time(), json.dumps(note, ensure_ascii=False)),
            )
            conn.commit()
    except (OSError, sqlite3.Error, TypeError, ValueError):
        # 缓存写入失败不影响主流程。
        pass


class XhsMCP:
    def __init__(self, transport=None):
        self.settings = get_settings()
        self.transport = transport
        self._test_client: httpx.Client | None = None
        parsed = urlsplit(self.settings.xiaohongshu_mcp_url)
        if parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}:
            raise ValueError('小红书 MCP 仅允许本机地址')

    def _headers(self):
        return {'Authorization': 'Bearer ' + self.settings.xiaohongshu_mcp_token}

    def _default_timeout(self):
        return max(60, self.settings.xiaohongshu_timeout_seconds)

    def _get_client(self) -> httpx.Client:
        # 测试注入 transport 时使用实例客户端；生产环境复用进程级共享客户端（连接池）。
        if self.transport is not None:
            if self._test_client is None:
                self._test_client = httpx.Client(
                    base_url=self.settings.xiaohongshu_mcp_url,
                    headers=self._headers(),
                    timeout=self._default_timeout(),
                    trust_env=False,
                    transport=self.transport,
                )
            return self._test_client
        global _SHARED_CLIENT
        if _SHARED_CLIENT is None:
            with _HTTP_LOCK:
                if _SHARED_CLIENT is None:
                    _SHARED_CLIENT = httpx.Client(
                        base_url=self.settings.xiaohongshu_mcp_url,
                        headers=self._headers(),
                        timeout=self._default_timeout(),
                        trust_env=False,
                    )
        return _SHARED_CLIENT

    def request(self, method, path, **kwargs):
        stage = {'/login/status': '登录状态检查', '/login/qrcode': '二维码获取', '/feeds/search': '笔记搜索', '/feeds/detail': '正文读取'}.get(path, '请求')
        if path in {'/login/qrcode', '/login/status'}:
            timeout = max(90, self.settings.xiaohongshu_timeout_seconds)
        elif path == '/feeds/detail':
            timeout = kwargs.pop('_timeout', self.settings.xiaohongshu_detail_timeout_seconds)
        else:
            timeout = self._default_timeout()
        try:
            client = self._get_client()
            response = client.request(method, '/api/v1' + path, timeout=timeout, **kwargs)
            response.raise_for_status()
            payload = response.json()
            if not payload.get('success'):
                raise ValueError('小红书服务未成功返回数据，请检查登录状态')
            return payload.get('data') or {}
        except httpx.TimeoutException:
            raise ValueError(f'小红书{stage}超时，请稍后重试') from None
        except httpx.HTTPStatusError as exc:
            try:
                error_text = str(exc.response.json()).lower()
            except ValueError:
                error_text = ""
            if "xhs_login_page_300011" in error_text:
                raise ValueError('小红书网页提示“账号异常，请稍后重试”（300011）。请先在小红书官网检查登录状态。此提示不一定与你的账号有关。') from None
            if "xhs_login_page_error:300012" in error_text:
                raise ValueError('小红书提示当前网络存在风险（300012）。已停止取码，请勿连续刷新。如持续出现，请在小红书 App 的“帮助与客服”反馈。') from None
            if "xhs_login_page_error" in error_text:
                code = re.search(r"xhs_login_page_error:(-?[0-9]{1,8})(?![\w-])", error_text)
                suffix = f'（错误码 {code[1]}）' if code else ''
                raise ValueError(f'小红书返回了登录错误页{suffix}，未提供二维码。请稍后再试，避免连续刷新。') from None
            if "xhs_qr_unavailable" in error_text:
                raise ValueError('小红书网页未显示登录二维码，请检查官网能否正常打开登录页。') from None
            if any(word in error_text for word in ("captcha", "验证码", "安全验证", "风控")):
                raise ValueError(f'小红书{stage}需要在正常页面完成安全验证，完成后再重试') from None
            if any(word in error_text for word in ("not logged in", "未登录", "登录失效", "login required")):
                raise ValueError('小红书登录已失效，请在连接页重新扫码登录') from None
            if exc.response.status_code in (401, 403):
                raise ValueError(f'小红书{stage}授权失败，请在连接页核对账号及服务授权') from None
            raise ValueError(f'小红书{stage}失败（本机 MCP 返回 HTTP {exc.response.status_code}），请稍后重试') from None
        except httpx.RequestError:
            raise ValueError(f'小红书{stage}无法连接本机 MCP，请检查服务状态') from None

    def has_saved_session(self):
        path = self.settings.xiaohongshu_managed_cookies
        if not path:
            return None
        try:
            saved = json.loads(Path(path).read_text(encoding="utf-8"))
            return bool(saved.get("cookies") if isinstance(saved, dict) else saved)
        except (OSError, ValueError):
            return False

    def status(self):
        if self.has_saved_session() is False:
            try:
                with httpx.Client(timeout=3, trust_env=False) as client:
                    client.get(self.settings.xiaohongshu_mcp_url.rstrip('/') + '/health').raise_for_status()
                return {"is_logged_in": False}
            except httpx.HTTPError:
                raise ValueError("本机小红书服务未启动，请运行启动小红书.cmd") from None
        return self.request('GET', '/login/status')

    def qrcode(self):
        return self.request('GET', '/login/qrcode')

    def scan_problem(self):
        """Use the active QR tab's status, never inspect or export its login data."""
        try:
            r = self._get_client().get('/api/v1/login/scan', timeout=4)
            if r.status_code == 404:  # Original builds only provide /login/status.
                return None
            r.raise_for_status()
            state = (r.json().get('data') or {}).get('state')
        except (httpx.HTTPError, ValueError):
            return None
        return {
            'network_restricted': '小红书在扫码后提示当前网络存在风险（300012）。本次登录未完成，请勿反复扫码或申请短信。',
            'rejected': '小红书在扫码后返回了登录错误页，未确认登录。请查看手机上的官方提示。',
            'save_failed': '已检测到扫码成功，但旅绘未能保存登录状态。请检查本机小红书服务的目录权限。',
            'closed': '扫码窗口已结束，请检查小红书服务。',
            'expired': '等待手机确认已超时，本次登录未完成。',
            'failed': '本次扫码会话已中断，请检查本机小红书服务。'
        }.get(state)

    def _read_note(self, note_id, token, deadline=None) -> tuple[dict | None, str | None]:
        cached = _NOTE_CACHE.get(note_id)
        if cached and time.monotonic() - cached[0] < _NOTE_CACHE_TTL:
            return cached[1], None
        persisted = _load_persisted_note(note_id)
        if persisted is not None:
            note, saved_at = persisted
            # 保留原始保存时间，两层缓存共用同一个过期时刻。
            _NOTE_CACHE[note_id] = (_wall_to_monotonic(saved_at), note)
            return note, None
        timeout = self.settings.xiaohongshu_detail_timeout_seconds
        if deadline is not None:
            timeout = max(1, min(timeout, deadline - time.monotonic()))
        try:
            detail = self.request('POST', '/feeds/detail', _timeout=timeout, json={
                'feed_id': note_id, 'xsec_token': token, 'load_all_comments': False})
        except ValueError as exc:
            return None, str(exc)
        data = detail.get('data', {})
        note = data.get('note', {})
        # 搜索卡片的标题不能冒充完整正文。
        if not note.get('desc'):
            return None, '部分笔记未返回正文，已跳过'
        images = note.get('imageList') or []
        cover = (images[0].get('urlDefault') or images[0].get('urlPre')) if images else None
        row = {**note, 'image_url': cover, 'id': note_id,
               'url': 'https://www.xiaohongshu.com/explore/' + note_id + '?' + urlencode(
                   {'xsec_token': token, 'xsec_source': 'pc_search'})}
        _NOTE_CACHE[note_id] = (time.monotonic(), row)
        _persist_note_detail(note_id, row)
        return row, None

    def _cached_query(self, query: str) -> dict | None:
        with _STATE_LOCK:
            state = _CACHE.get(query)
            if state is None:
                return None
            if time.monotonic() - state['saved_at'] >= _QUERY_CACHE_TTL:
                _CACHE.pop(query, None)
                return None
            return {**state, 'rows': list(state['rows']),
                    'candidates': list(state['candidates'])}

    def _pending_candidates(self, state: dict) -> list[tuple[str, str]]:
        done = {row['id'] for row in state['rows']}
        return [(note_id, token) for note_id, token in state['candidates']
                if note_id not in done]

    def _schedule_prefetch(self, query: str,
                           candidates: list[tuple[str, str]], target: int) -> bool:
        with _STATE_LOCK:
            state = _CACHE.get(query)
            if state is None or state['complete'] or len(state['rows']) >= target:
                return False
            if query in _PREFETCH_INFLIGHT or not candidates:
                return False
            _PREFETCH_INFLIGHT.add(query)
        threading.Thread(
            target=self._run_prefetch,
            args=(query, candidates, target),
            name='xhs-prefetch',
            daemon=True,
        ).start()
        return True

    def _run_prefetch(self, query: str,
                      candidates: list[tuple[str, str]], target: int) -> None:
        try:
            for note_id, token in candidates:
                # 每篇笔记单独抢锁、读完即释放，前台查询可在笔记之间插入。
                if not _LOCK.acquire(blocking=True, timeout=_PREFETCH_LOCK_WAIT):
                    # 前台优先：本次预取让位，等待下次缓存命中重新调度。
                    return
                try:
                    row, _error = self._read_note(note_id, token)
                finally:
                    _LOCK.release()
                if row is None:
                    continue
                with _STATE_LOCK:
                    state = _CACHE.get(query)
                    if state is None:
                        return
                    # 以替换代替原地追加，避免修改前台调用已返回的列表对象。
                    if not any(item['id'] == row['id'] for item in state['rows']):
                        state['rows'] = [*state['rows'], row]
                    if len(state['rows']) >= target:
                        state['complete'] = True
                        return
            with _STATE_LOCK:
                state = _CACHE.get(query)
                if state is not None and len(state['rows']) >= target:
                    state['complete'] = True
        except Exception:
            # 后台预取失败不影响前台已返回的结果。
            pass
        finally:
            with _STATE_LOCK:
                _PREFETCH_INFLIGHT.discard(query)

    @staticmethod
    def _meta(rows: list, target: int, complete: bool) -> dict:
        return {'target': target, 'note_count': len(rows),
                'complete': bool(complete)}

    def search_bodies(self, query, limit):
        notices: list[str] = []
        # 1) 仅使用后台扫码保存的会话。
        session = self.has_saved_session()
        if session is False:
            return [], ['请先在“小红书连接”页面完成扫码登录'], self._meta([], 0, False)

        # 2) 缓存检查在浏览器锁之前：同词请求永远不被后台预取挡住。
        cached = self._cached_query(query)
        if cached is not None:
            rows = cached['rows'][:limit]
            if not cached['complete'] and len(cached['rows']) < cached['target']:
                # 命中未完成缓存：立即返回已有结果，同时重新调度去重后的补齐。
                self._schedule_prefetch(
                    query, self._pending_candidates(cached), cached['target'])
            return rows, notices, self._meta(
                cached['rows'], cached['target'], cached['complete'])

        if session is None:
            # 没有托管 Cookie 时需要询问 MCP 登录状态（网络调用，走浏览器锁）。
            with _LOCK:
                if not self.status().get('is_logged_in'):
                    return [], ['请先在“小红书连接”页面扫码登录'], self._meta([], 0, False)

        # 3) 无缓存的前台请求：阻塞等待浏览器使用权，而不是立即返回空。
        pending_job = None
        with _LOCK:
            # 双检：等待期间可能已有其他线程完成同词查询。
            cached = self._cached_query(query)
            if cached is not None:
                rows = cached['rows'][:limit]
                if not cached['complete'] and len(cached['rows']) < cached['target']:
                    pending_job = (
                        self._pending_candidates(cached), cached['target'])
                meta = self._meta(
                    cached['rows'], cached['target'], cached['complete'])
            else:
                target = min(limit, self.settings.xiaohongshu_result_limit, 3)
                immediate_target = min(limit, _IMMEDIATE_NOTE_LIMIT, target)
                deadline = time.monotonic() + 150
                result = self.request('GET', '/feeds/search',
                                      params={'keyword': query})

                candidates, candidate_seen = [], set()
                for feed in result.get('feeds', []):
                    note_id = feed.get('id')
                    token = feed.get('xsecToken') or feed.get('xsec_token')
                    if not note_id or not token or note_id in candidate_seen:
                        continue
                    candidate_seen.add(note_id)
                    candidates.append((note_id, token))

                rows, failed = [], set()
                for note_id, token in candidates:
                    if time.monotonic() >= deadline:
                        notices.append("已达到本次笔记读取时限，先展示已读取的内容")
                        break
                    row, error = self._read_note(note_id, token, deadline)
                    if row is None:
                        failed.add(note_id)
                        notices.append(error)
                        # 验证/授权异常交由用户处理；一篇笔记失效不阻止下一篇。
                        if error and any(word in error
                                         for word in ("授权", "验证", "登录")):
                            break
                        continue
                    rows.append(row)
                    if len(rows) >= immediate_target:
                        break

                complete = len(rows) >= target
                with _STATE_LOCK:
                    _CACHE[query] = {
                        'rows': rows, 'saved_at': time.monotonic(),
                        'target': target, 'complete': complete,
                        'candidates': candidates,
                    }
                if not complete:
                    pending = [(note_id, token) for note_id, token in candidates
                               if note_id not in failed
                               and note_id not in {r['id'] for r in rows}]
                    if pending:
                        pending_job = (pending, target)
                meta = self._meta(rows, target, complete)

        # 4) 浏览器锁释放后再调度预取，避免预取线程抢锁失败直接退出。
        if pending_job is not None:
            pending_candidates, pending_target = pending_job
            self._schedule_prefetch(query, pending_candidates, pending_target)
        return rows, list(dict.fromkeys(notices)), meta

    def search_place_bodies(self, query, limit=_PLACE_INSIGHT_NOTE_LIMIT, *, detail_budget=100):
        """为单地点综合总结同步读取最多 limit 篇笔记正文。

        与分类列表的“先返回两篇+后台预取”不同，这里由用户点击触发，
        一次读完全部候选；每篇笔记独立超时、失败跳过，结果写入查询缓存。
        """
        limit = max(1, min(int(limit), _PLACE_INSIGHT_NOTE_LIMIT))
        cached = self._cached_query(query)
        if cached is not None and cached['complete'] \
                and len(cached['rows']) >= limit:
            return cached['rows'][:limit], []

        notices: list[str] = []
        with _LOCK:
            # 双检：等待锁期间可能已有其他线程完成同词查询。
            cached = self._cached_query(query)
            if cached is not None and cached['complete'] \
                    and len(cached['rows']) >= limit:
                return cached['rows'][:limit], []
            result = self.request('GET', '/feeds/search',
                                  params={'keyword': query})
            candidates, candidate_seen = [], set()
            for feed in result.get('feeds', []):
                note_id = feed.get('id')
                token = feed.get('xsecToken') or feed.get('xsec_token')
                if not note_id or not token or note_id in candidate_seen:
                    continue
                candidate_seen.add(note_id)
                candidates.append((note_id, token))

            rows = []
            deadline = time.monotonic() + detail_budget
            for note_id, token in candidates:
                if len(rows) >= limit:
                    break
                if time.monotonic() >= deadline:
                    notices.append("已达到本次正文读取时限，已保留成功读取的笔记")
                    break
                row, error = self._read_note(note_id, token, deadline)
                if row is None:
                    notices.append(error)
                    # 验证/授权异常交由用户处理；一篇笔记失效不阻止下一篇。
                    if error and any(word in error
                                     for word in ("授权", "验证", "登录")):
                        break
                    continue
                rows.append(row)

            with _STATE_LOCK:
                _CACHE[query] = {
                    'rows': rows, 'saved_at': time.monotonic(),
                    'target': limit, 'complete': True,
                    'candidates': candidates,
                }
        return rows, list(dict.fromkeys(notices))
