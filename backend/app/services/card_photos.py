"""Validate short-lived public photo candidates on the server before display."""
import asyncio
import sqlite3
from time import time
from urllib.parse import urlsplit

import httpx

from .amap_rest_service import AmapRESTService
from .map_selection import best_match, map_name_key
from .destination_scope import city_key
from .shanghai_photos import _image_type, photo_score
from .recommendation_store import get_recommendation_store


async def best_photo(urls, domains, referer):
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        async def read(url):
            if not isinstance(url, str):
                return 0, None
            try:
                link = urlsplit(url)
                if (link.scheme not in ("https", "http") or link.username or link.port or
                        not (link.hostname or "").endswith(domains)):
                    return 0, None
                image = bytearray()
                async with client.stream("GET", link._replace(scheme="https").geturl(),
                                         headers={"Referer": referer}) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        image.extend(chunk)
                        if len(image) > 3000000:
                            return 0, None
                content = bytes(image)
                _image_type(content)
                return await asyncio.to_thread(photo_score, content, min_side=240), content
            except (httpx.HTTPError, ValueError):
                return 0, None
        images = await asyncio.gather(*(read(url) for url in urls[:2]))
        score, content = max(images, key=lambda row: row[0], default=(0, None))
        return content if score else None


_candidates = {}
_pending = {}
AMAP = (".autonavi.com", ".amap.com", ".alicdn.com")
XHS = (".xhscdn.com", ".xiaohongshu.com")


def is_amap_url(url):
    try:
        return (urlsplit(url).hostname or "").endswith(AMAP)
    except ValueError:
        return False


def remember_photos(city, cards):
    for card in cards:
        url = card.get("image_url")
        if not isinstance(url, str) or not url:
            continue
        key = (city_key(city), map_name_key(card["name"]))
        if len(_candidates) >= 1024 and key not in _candidates:
            _candidates.pop(next(iter(_candidates)))
        _candidates[key] = url


def _disk(key, result=None):
    try:
        with get_recommendation_store().get_connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS card_photos (
                city TEXT, name TEXT, photo BLOB, source TEXT, expires INTEGER,
                PRIMARY KEY(city, name))""")
            if result is None:
                row = db.execute("SELECT photo,source FROM card_photos WHERE city=? AND name=? AND expires>?",
                                 (*key, time())).fetchone()
                return tuple(row) if row else None
            db.execute("DELETE FROM card_photos WHERE expires<=?", (time(),))
            db.execute("INSERT OR REPLACE INTO card_photos VALUES(?,?,?,?,?)",
                       (*key, *result, int(time()) + (14 * 86400 if result[0] else 60)))
            db.commit()
    except sqlite3.Error:
        return None


async def find_photo(city, name):
    key = (city_key(city), map_name_key(name))

    async def fetch():
        try:
            cached = await asyncio.to_thread(_disk, key)
            if cached is not None:
                return cached
            result = await _lookup(city, name, _candidates.get(key))
            await asyncio.to_thread(_disk, key, result)
            return result
        finally:
            _pending.pop(key, None)

    if key not in _pending:
        _pending[key] = asyncio.create_task(fetch())
    return await asyncio.shield(_pending[key])


async def _lookup(city, name, cover=None):
    if cover and is_amap_url(cover):
        photo = await best_photo([cover], AMAP, "https://www.amap.com/")
        if photo:
            return photo, "高德地图"
    try:
        data = await AmapRESTService()._request("place/text", city=city, citylimit="true",
                                                keywords=name, extensions="all", offset=10)
        row = best_match(city, name, data.get("pois", []), "景点")
        urls = [image["url"] for image in (row or {}).get("photos") or []
                if image.get("url") and image["url"] != cover]
        if urls:
            photo = await best_photo(urls, AMAP, "https://www.amap.com/")
            if photo:
                return photo, "高德地图"
    except (ValueError, TimeoutError):
        pass
    if cover:
        photo = await best_photo([cover], XHS, "https://www.xiaohongshu.com/")
        if photo:
            return photo, "小红书"
    return None, None
