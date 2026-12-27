"""Batch-fill the Shanghai recommendation snapshot and verified POI photo cache."""

import argparse
import asyncio
import json
import sys
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.models.schemas import Location, RecommendationPlace, RecommendationRequest
from app.services.amap_rest_service import AmapRESTService
from app.services.destination_scope import outside_destination
from app.services.discovery import (
    FOOD_QUERIES, amap_card_metadata, amap_recommendation, closed_poi_ids,
    food_category, matches_amap_category,
)
from app.services.shanghai_photos import _image_type, photo_score, get_photo, get_photo_index, store_photos
from app.services.shanghai_snapshot import (
    BUNDLED_CARD_SEED, CATEGORIES, EVENT_QUOTES, EVENT_VENUES, GROUP_ORDER,
    _cached_notes, _key, _load, _same_place, _stable_card, _unavailable_card, cache_local_recommendations, persist_refresh,
)

CITY = "上海"
DISTRICTS = {
    "黄浦区": "310101", "徐汇区": "310104", "长宁区": "310105", "静安区": "310106",
    "普陀区": "310107", "虹口区": "310109", "杨浦区": "310110", "闵行区": "310112",
    "宝山区": "310113", "嘉定区": "310114", "浦东新区": "310115", "金山区": "310116",
    "松江区": "310117", "青浦区": "310118", "奉贤区": "310120", "崇明区": "310151",
}
EXPLORE_QUERIES = (
    "历史风貌区", "旅游休闲街区", "滨江步道", "城市公园", "书店", "创意园区", "古镇",
    "艺术空间", "工业遗址", "老街", "街心花园", "城市绿道", "书房", "乡村公园", "水乡",
)
SIGHT_QUERIES = ("博物馆", "美术馆", "公园", "全国重点文物保护单位", "古典园林", "纪念馆", "自然风景区", "城市展览馆")
PHOTO_INDEX = ROOT / "frontend/src/data/shanghaiCardPhotos.json"
PHOTO_DIR = ROOT / "frontend/public/shanghai-card-photos"
NOTE_TOPICS = (
    ("上海博物馆东馆", "景点"), ("徐家汇书院", "景点"), ("龙华寺", "景点"),
    ("上海植物园", "景点"), ("上海自然博物馆", "景点"), ("上海天文馆", "景点"),
    ("北外滩", "地标"), ("杨浦滨江", "地标"), ("愚园路", "地标"),
    ("武康路", "地标"), ("上海苏河湾", "地标"), ("蟠龙天地", "地标"),
    ("朱家角", "景点"), ("广富林文化遗址", "景点"), ("嘉定州桥老街", "地标"),
    ("南翔古镇", "地标"), ("上海之鱼", "地标"), ("金山嘴渔村", "地标"),
    ("崇明东平国家森林公园", "景点"), ("南翔馒头店", "美食"), ("大壶春", "美食"),
    ("老半斋", "美食"), ("上海本帮菜", "美食"), ("上海咖啡甜品", "美食"),
)
PHOTO_FORMATS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
IMAGE_LIMIT = 1_000_000


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def query_batches():
    for code in DISTRICTS.values():
        yield "景点", code, "", 7
        for category, keyword in FOOD_QUERIES.items():
            yield "美食", code, keyword, 2 if code[-2:] in {"01", "04", "06", "15"} else 1
    for keyword in SIGHT_QUERIES:
        yield "景点", CITY, keyword, 7
    for keyword in EXPLORE_QUERIES:
        yield "地标", CITY, keyword, 7
    for district in ("黄浦区", "徐汇区", "长宁区", "静安区", "普陀区", "虹口区", "杨浦区", "浦东新区", "青浦区", "松江区", "崇明区"):
        for keyword in ("公园", "街区"):
            yield "地标", DISTRICTS[district], keyword, 3


def relevant(poi, metadata, category, keyword):
    if _unavailable_card(poi) or not poi.get("id") or "location" not in metadata:
        return False
    name = poi.get("name") or ""
    if not name or name.endswith(("室外停车场", "出入口", "洗手间", "停车场")) or "停车场" in name:
        return False
    declared = poi.get("cityname")
    if outside_destination(CITY, name, metadata.get("address", ""), Location.model_validate(metadata["location"]),
                           declared_city=declared if isinstance(declared, str) else ""):
        return False
    codes = poi.get("typecode")
    if category == "美食":
        expected = next((group for group, term in FOOD_QUERIES.items() if term == keyword), None)
        return matches_amap_category(codes, category) and food_category(name, poi.get("type")) == expected
    if category == "景点":
        return matches_amap_category(codes, "景点") or any(
            token in name for token in ("博物馆", "美术馆", "纪念馆", "规划展示馆", "艺术中心")
        )
    return any(token in name for token in (
        "公园", "绿道", "步道", "步行街", "街区", "文化园", "艺术中心", "艺术区", "艺术空间",
        "书店", "书房", "书局", "古镇", "风貌", "遗址", "老街", "创意", "里弄",
    )) and not matches_amap_category(codes, "美食")


async def collect_cards(service):
    request = RecommendationRequest(city=CITY)
    gate = asyncio.Semaphore(3)
    totals = Counter()
    known = [card for group in _load()[0].values() for card in group]
    awaitables = [row for row in query_batches() if row[3]]
    seen_pois = {card["poi_id"] for card in known if card.get("poi_id") and card["category"] != "活动"}

    async def query(row):
        category, city, keyword, limit = row
        async with gate:
            params = dict(city=city, citylimit="true", extensions="all", offset=13)
            if keyword:
                params["keywords"] = keyword
            if category == "美食":
                params["types"] = "050000"
            if category == "景点":
                params["types"] = "110000|140000"
            try:
                data = await service._request("place/text", **params)
                return row, data.get("pois") or []
            except ValueError:
                totals["failed_queries"] += 1
                return row, []

    batches = await asyncio.gather(*(query(row) for row in awaitables))
    candidates = []
    selected = []
    for category in GROUP_ORDER:
        for (kind, _, keyword, cap), rows in batches:
            if category != kind:
                continue
            count = 0
            for poi in rows:
                metadata = amap_card_metadata(poi)
                if poi.get("id") in seen_pois or not relevant(poi, metadata, category, keyword):
                    continue
                card = _stable_card(amap_recommendation(poi, metadata, request, category))
                if category == "美食" and not card.get("price_evidence"):
                    continue
                if any(_same_place(card, other) for other in known + selected):
                    continue
                selected.append(card)
                candidates.append(poi)
                seen_pois.add(poi["id"])
                count += 1
                if count >= cap:
                    break

    async def check(rows):
        async with gate:
            return await closed_poi_ids(service, rows)

    closed = set()
    for batch in await asyncio.gather(*(check(candidates[i:i + 10]) for i in range(0, len(candidates), 10))):
        closed.update(batch)
    grouped = {category: [] for category in CATEGORIES}
    bundle = read_json(BUNDLED_CARD_SEED)
    keys = {(row["category"], _key(row["name"])) for row in bundle}
    for card, poi in zip(selected, candidates):
        if poi.get("opening_hours"):
            card["opening_hours"] = poi["opening_hours"]
        if card["poi_id"] in closed:
            continue
        grouped[card["category"]].append(RecommendationPlace.model_validate(card))
        if (card["category"], _key(card["name"])) not in keys:
            bundle.append(card)
    written = persist_refresh(grouped)
    if written:
        write_json(BUNDLED_CARD_SEED, bundle)
    print("新增高德卡片", {key: len(group) for key, group in grouped.items() if group},
          "查询失败", totals["failed_queries"], flush=True)


def public_photo_url(url):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or parts.username or parts.password or not (
        host.endswith((".autonavi.com", ".amap.com")) or host in {"img.alicdn.com"}
    ):
        return None
    # Older POI records still carry HTTP links for the same public CDN object.
    return parts._replace(scheme="https").geturl()


def compact_photo(image):
    sips = shutil.which("sips")
    if not sips or len(image) < 80_000:
        return image
    with TemporaryDirectory(prefix="trip-shanghai-photo-") as directory:
        source = Path(directory) / ("input" + PHOTO_FORMATS[_image_type(image)])
        target = Path(directory) / "card.jpg"
        source.write_bytes(image)
        try:
            subprocess.run([sips, "-Z", "900", "-s", "format", "jpeg", "-s", "formatOptions", "72",
                            str(source), "--out", str(target)], check=True, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            compact = target.read_bytes()
            return compact if _image_type(compact) == "image/jpeg" and len(compact) < len(image) else image
        except (OSError, ValueError, subprocess.SubprocessError):
            return image


def optimize_existing():
    manifest = read_json(PHOTO_INDEX)

    def optimize(record):
        if not record["credit"].startswith("高德地图 ·"):
            return None
        original = PHOTO_DIR / record["file"]
        if not original.is_file() or not original.stem.isdigit():
            return None
        image = original.read_bytes()
        compact = compact_photo(image)
        if len(compact) >= len(image):
            return None
        target = original.with_suffix(PHOTO_FORMATS[_image_type(compact)])
        return record, int(original.stem), original, target, compact, len(image) - len(compact)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = [row for row in pool.map(optimize, manifest) if row]
    for start in range(0, len(results), 30):
        batch = results[start:start + 30]
        store_photos([(place_id, image, row["sourceUrl"], row["credit"]) for row, place_id, _, _, image, _ in batch])
        for row, _, _, target, image, _ in batch:
            temp = target.with_suffix(target.suffix + ".tmp")
            temp.write_bytes(image)
            temp.replace(target)
            row["file"] = target.name
        write_json(PHOTO_INDEX, manifest)
    for _, _, original, target, _, _ in results:
        if original != target:
            original.unlink(missing_ok=True)
    print(f"已压缩 {len(results)} 张卡片实景图，单份资源节省 {sum(row[-1] for row in results) / 2**20:.1f} MiB", flush=True)


async def fill_photos(service, limit):
    rows, _ = _load()
    manifest = read_json(PHOTO_INDEX)
    names = {_key(row["name"]) for row in manifest}
    stored = get_photo_index()
    picks = {}
    for category in GROUP_ORDER:
        picks[category] = [card for card in rows[category] if _key(card["name"]) not in names]
    selected = []
    while len(selected) < limit and any(picks.values()):
        for category in picks:
            if picks[category] and len(selected) < limit:
                selected.append(picks[category].pop(0))

    gate = asyncio.Semaphore(5)
    async with httpx.AsyncClient(timeout=9, trust_env=False, follow_redirects=False) as client:
        async def download(card):
            existing = stored.get(card["id"])
            if existing:
                cached = get_photo(card["id"])
                if cached:
                    return card, cached[0], existing["source_url"], existing["credit"]
            async with gate:
                urls = []
                image_url = card.get("image_url")
                if isinstance(image_url, str):
                    urls.append(image_url)
                poi_id = card.get("poi_id")
                if poi_id:
                    try:
                        data = await service._request("place/detail", id=poi_id, extensions="all")
                    except ValueError:
                        data = {}
                    rows = [row for row in data.get("pois", []) if row.get("id") == poi_id]
                    urls += [photo.get("url") for row in rows for photo in row.get("photos") or []]
                choices = []
                for image_url in list(dict.fromkeys(urls))[:5]:
                    url = public_photo_url(image_url)
                    if not url:
                        continue
                    try:
                        async with client.stream("GET", url) as response:
                            response.raise_for_status()
                            if response.is_redirect:
                                continue
                            image = bytearray()
                            async for chunk in response.aiter_bytes():
                                image.extend(chunk)
                                if len(image) > IMAGE_LIMIT:
                                    break
                            if not 1000 < len(image) <= IMAGE_LIMIT:
                                continue
                        _image_type(bytes(image))
                        credit = "高德地图 · 场馆实景" if card["category"] == "活动" else "高德地图 · POI 实景照片"
                        url_source = f"https://ditu.amap.com/place/{poi_id}" if poi_id else card["source_url"]
                        score = await asyncio.to_thread(photo_score, bytes(image))
                        if score:
                            choices.append((score, bytes(image), url_source, credit))
                    except (httpx.HTTPError, ValueError):
                        continue
                if choices:
                    _, image, source, credit = max(choices, key=lambda row: row[0])
                    return card, image, source, credit
            return None

        completed = 0
        for start in range(0, len(selected), 30):
            found = [row for row in await asyncio.gather(*(download(card) for card in selected[start:start + 30])) if row]
            if not found:
                continue
            store_photos([(card["id"], image, source, credit) for card, image, source, credit in found])
            for card, image, source, credit in found:
                path = f"{card['id']}{PHOTO_FORMATS[_image_type(image)]}"
                (PHOTO_DIR / path).write_bytes(image)
                manifest.append({"name": card["name"], "file": path, "sourceUrl": source, "credit": credit})
            write_json(PHOTO_INDEX, manifest)
            completed += len(found)
            print(f"新增离线实景照片 {completed} / 已尝试 {min(len(selected), start + 30)}", flush=True)


async def cache_event_locations(service):
    """Use the announced venue's POI for exhibit markers and venue photos."""
    cards, _ = _load()
    gate = asyncio.Semaphore(3)

    async def locate(card):
        name = EVENT_VENUES.get(card["name"])
        if not name or card.get("poi_id"):
            return None
        async with gate:
            try:
                data = await service._request("place/text", keywords=name, city=CITY, citylimit="true", extensions="all", offset=8)
            except ValueError:
                return None
        expected = _key(name).removeprefix("上海")
        for poi in data.get("pois") or []:
            key = _key(poi.get("name") or "").removeprefix("上海")
            if key != expected or _unavailable_card(poi):
                continue
            metadata = amap_card_metadata(poi)
            if "location" in metadata:
                photos = poi.get("photos") or []
                return RecommendationPlace.model_validate({
                    **card, **metadata, "image_url": photos[0].get("url") if photos else None,
                })
        return None

    found = [card for card in await asyncio.gather(*(locate(card) for card in cards["活动"])) if card]
    if found:
        persist_refresh({"活动": found})
    bundle_public_events()
    print("新增定位的活动", len(found), flush=True)


def bundle_public_events():
    bundle = read_json(BUNDLED_CARD_SEED)
    existing = {(row["category"], _key(row["name"])): row for row in bundle}
    for card in _load()[0]["活动"]:
        if card["name"] not in EVENT_VENUES or card.get("source_type") != "local":
            continue
        raw = existing.get(("活动", _key(card["name"])))
        fields = ("location", "poi_id", "address", "district", "opening_hours", "image_url")
        if raw is None:
            raw = {key: value for key, value in card.items() if key not in
                   {"insight_url", "insight_sources", "recommendation_summary", "avoidance_summary"}}
            bundle.append(raw)
        else:
            raw.update({field: card[field] for field in fields if card.get(field)})
        if card["name"] in EVENT_QUOTES:
            amount, label = EVENT_QUOTES[card["name"]]
            raw.update(price_evidence=dict(amount=amount, label=label, url=card["source_url"],
                                           checked="2026-12-10", estimated="起价" in label), estimated_cost=amount)
    write_json(BUNDLED_CARD_SEED, bundle)


def cache_notes(query_limit):
    from app.services.recommendation_store import get_recommendation_store
    from app.services.xiaohongshu_service import get_xiaohongshu_search_service

    cache_path = get_recommendation_store().db_path.parent / "xhs_note_cache.sqlite3"
    before = len(_cached_notes(cache_path))
    print(f"已有上海小红书正文 {before} 篇", flush=True)
    if query_limit:
        from app.services.xhs_mcp import XhsMCP

        service = get_xiaohongshu_search_service()
        provider = service.settings.xiaohongshu_provider
        client = XhsMCP() if provider == "mcp" else None
        empty = 0
        for name, category in NOTE_TOPICS[:query_limit]:
            try:
                if client:
                    query = f"上海 {name}" + (" 探店" if category == "美食" else "")
                    rows, notices = client.search_place_bodies(query, limit=3, detail_budget=28)
                else:
                    rows, notices = service.search_place_notes(city=CITY, name=name, category=category, limit=3)
            except ValueError as exc:
                rows, notices = [], [str(exc)]
            print(f"{name} · 返回正文 {len(rows)} 篇", flush=True)
            blocked = next((notice for notice in notices if notice
                            and any(word in notice for word in ("扫码", "登录", "安全验证", "授权"))), "")
            if blocked:
                print(f"小红书连接状态：{blocked}", flush=True)
                break
            empty = 0 if rows else empty + 1
            if empty >= 2:
                print("连续两次未取得正文：" + "；".join(note for note in notices if note), flush=True)
                break
    count = len(_cached_notes(cache_path))
    print(f"上海小红书正文缓存 {count} 篇，本次新增 {count - before} 篇", flush=True)
    print("用现有小红书正文补充的卡片", cache_local_recommendations(), flush=True)


async def warm_insights(limit):
    """Read a small round-robin batch and retain only attributed summaries."""
    from app.api.routes.poi import PlaceInsightsRequest, _get_place_insights

    groups, _ = _load()
    priority = ("科技馆", "动物园", "海洋", "乐园", "博物馆", "公园", "园林", "美术馆",
                "历史", "文化", "古镇", "滨江", "夜景", "书店", "展", "互动", "咖啡", "本帮")
    queues = []
    for category in GROUP_ORDER:
        pending = [c for c in groups[category] if not c.get("recommendation_summary")]
        pending.sort(key=lambda c: not any(word in c["name"] for word in priority))
        queues.append(pending[:40])
    bundle = read_json(BUNDLED_CARD_SEED)
    by_key = {(c["category"], _key(c["name"])): c for c in bundle}
    while limit > 0 and any(queues):
        for queue in queues:
            if not queue or limit <= 0:
                continue
            card = queue.pop(0)
            limit -= 1
            request = PlaceInsightsRequest(city=CITY, name=card["name"], category=card["category"])
            result = await _get_place_insights(request, note_limit=2)
            print(card["name"], result["message"], flush=True)
            data = result.get("data")
            if not data:
                if any(word in result["message"] for word in ("登录", "验证", "频繁", "受限", "不可用", "风控")):
                    return
                continue
            url = data.get("source_url", "").split("?")[0]
            row = by_key.get((card["category"], _key(card["name"])))
            if row and url.startswith("https://www.xiaohongshu.com/explore/"):
                row.update(insight_url=url, recommendation_summary=data["recommendation_summary"],
                           avoidance_summary=data["avoidance_summary"], insight_sources=[
                               {"title": src["title"], "url": src["url"].split("?")[0]}
                               for src in data.get("sources", [])
                           ])
                write_json(BUNDLED_CARD_SEED, bundle)
            await asyncio.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("all", "cards", "photos", "notes", "optimize"), default="all")
    parser.add_argument("--photo-limit", type=int, default=300)
    parser.add_argument("--insight-limit", type=int, default=0, help="按分类轮流补充重点地点的笔记摘要，默认不联网提取")
    parser.add_argument("--note-queries", type=int, default=0, help="按地点补充的小红书查询数，默认只复用本机笔记")
    args = parser.parse_args()

    async def run():
        if args.only == "optimize":
            await asyncio.to_thread(optimize_existing)
        if args.only in ("all", "cards", "photos"):
            service = AmapRESTService()
            if args.only in ("all", "cards"):
                await collect_cards(service)
                await cache_event_locations(service)
            if args.only in ("all", "photos"):
                await fill_photos(service, args.photo_limit)
        if args.only in ("all", "notes"):
            await asyncio.to_thread(cache_notes, args.note_queries)
            if args.insight_limit > 0:
                await warm_insights(args.insight_limit)

    asyncio.run(run())


if __name__ == "__main__":
    main()
