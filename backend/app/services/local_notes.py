"""Read archived notes only as explicitly labelled, non-live evidence."""
import json
import sqlite3
from contextlib import closing

from .xhs_mcp import _cache_db_path


def search_archive(city, terms, limit, *, place=None):
    city = city.strip().removesuffix("市")
    if not city or limit < 1:
        return []
    words = {w for term in terms for w in term.split() if len(w) >= 2}
    if "景点" in words:
        words.update(("景区", "攻略", "路线", "公园", "博物馆"))
    if "美食" in words:
        words.update(("餐厅", "小吃", "必吃", "推荐菜"))
    ranked = []
    try:
        uri = _cache_db_path().resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            for key, payload in db.execute("SELECT note_id, payload FROM cached_note_details"):
                try:
                    note = json.loads(payload)
                except (ValueError, TypeError):
                    continue
                if not isinstance(note, dict):
                    continue
                title = str(note.get("title") or "")
                body = note.get("desc")
                if not isinstance(body, str) or not body.strip():
                    continue
                # A departure city or passing comparison is not the destination.
                if city not in title and (body.count(city) < 2 or any(
                    other in title or body.count(other) > body.count(city)
                    for other in ("北京", "上海", "广州") if other != city
                )):
                    continue
                if place and place not in body:
                    continue
                score = 6 * (city in title) + min(body.count(city), 3)
                score += sum(4 * (w in title) + 2 * (w in body) for w in words)
                if place and place in title:
                    score += 10
                # Never include the archived session tokens in links passed to the UI.
                ranked.append((score, key, dict(id=key, title=title, desc=body,
                    url=f"https://www.xiaohongshu.com/explore/{key}")))
    except (OSError, sqlite3.Error):
        return []
    ranked.sort(key=lambda row: (-row[0], row[1]))
    return [row[2] for row in ranked[:limit]]
