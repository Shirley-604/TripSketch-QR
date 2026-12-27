import asyncio
import re
from datetime import date
from hashlib import sha256
from math import isfinite
from unicodedata import normalize
from urllib.parse import urlencode
from .amap_rest_service import AmapRESTService
from .destination_scope import outside_destination, city_key
from .map_selection import best_match, map_place_names
from .travel_timing import distance_km
from ..models.schemas import Location, RecommendationRequest, TravelPlace


PARK_PRICES = "https://www.beijing.gov.cn/fwcj/jiage/ggfw1/65c1e87911a82834a8639632.html"
BEIJING_TICKETS = {
    "故宫博物院": (60, 40, "https://www.dpm.org.cn/singles_detail/257830.html"),
    "颐和园": (30, 20, PARK_PRICES),
    "天坛公园": (15, 10, PARK_PRICES),
    "北海公园": (10, 5, PARK_PRICES),
}


CLOSED_STATUS = r"暂停(?:营业|开放)|暂(?:时)?停业|暂不(?:营业|开放)|(?:暂时?|临时|永久|已)关闭|临时闭园|停业(?:整顿)?|歇业(?:关闭)?"
CLOSED_NAME_SUFFIX = re.compile(rf"\s*(?:[（(【\[]\s*)?(?:{CLOSED_STATUS})\s*[）)】\]]?$")
CLOSED_STATUS_LABEL = re.compile(rf"(?:{CLOSED_STATUS})(?:\s*[（(].*[）)])?")


def poi_name_key(name):
    if not isinstance(name, str):
        return ""
    name = CLOSED_NAME_SUFFIX.sub("", name.strip())
    return "".join(normalize("NFKC", name).casefold().split())


def note_poi_matches(name, rows):
    key = poi_name_key(name)
    exact = [row for row in rows if poi_name_key(row.get("name")) == key]
    if exact:
        return exact, False

    branches, brand_only = [], []
    for row in rows:
        match = re.fullmatch(r"([^()]+)\(([^()]+)\)", poi_name_key(row.get("name")))
        if not match:
            continue
        brand, branch = match.groups()
        if key == brand:
            brand_only.append(row)
            continue
        if key.startswith(brand):
            hint = key.removeprefix(brand)
        elif key.endswith(brand):
            hint = key.removesuffix(brand)
        else:
            continue
        hint = hint.strip("()-·").removesuffix("店")
        address = poi_name_key(row.get("address"))
        if len(hint) >= 2 and (branch.startswith(hint) or address.startswith(hint)):
            branches.append(row)
    return (branches, False) if branches else (brand_only, True)


def is_closed(row):
    name = row.get("name")
    if isinstance(name, str) and CLOSED_NAME_SUFFIX.search(name.strip()):
        return True
    for fields in (row, row.get("biz_ext"), row.get("business")):
        if not isinstance(fields, dict):
            continue
        for field in ("business_status", "open_status", "status", "opentime", "opentime_today", "opentime_week"):
            value = fields.get(field)
            if isinstance(value, str) and CLOSED_STATUS_LABEL.fullmatch(value.strip()):
                return True
    return False


async def closed_poi_ids(service, rows):
    closed = {row["id"] for row in rows if row.get("id") and is_closed(row)}
    ids = list(dict.fromkeys(row["id"] for row in rows if row.get("id") and row["id"] not in closed))

    async def check(batch):
        try:
            data = await asyncio.wait_for(service._request(
                "place/detail", version="v5", id="|".join(batch), show_fields="business",
            ), timeout=3)
        except (TimeoutError, ValueError):
            return set()
        details = {poi.get("id"): poi.get("business") for poi in data.get("pois", [])}
        for row in rows:
            info = details.get(row.get("id"))
            if isinstance(info, dict) and isinstance(info.get("opentime_week"), str):
                row["opening_hours"] = info["opentime_week"]
        return {row["id"] for row in data.get("pois", []) if row.get("id") in batch and is_closed(row)}

    for result in await asyncio.gather(*(check(ids[i:i + 10]) for i in range(0, len(ids), 10))):
        closed.update(result)
    return closed


async def exclude_closed_note_places(city, notes):
    if not notes:
        return notes
    try:
        service = AmapRESTService()
    except ValueError:
        return notes

    async def search(name):
        try:
            data = await asyncio.wait_for(service._request(
                "place/text", city=city, citylimit="true", keywords=name, extensions="all", offset=10,
            ), timeout=3)
        except (TimeoutError, ValueError):
            return [], False
        rows = [row for row in data.get("pois", []) if not row.get("cityname") or city_key(str(row["cityname"])) == city_key(city)]
        matched, brand = note_poi_matches(name, rows)
        if not matched:
            candidate = best_match(city, name, rows, next(note.get("category") for note in notes if note["name"] == name))
            matched, brand = ([candidate] if candidate else []), False
        return matched, brand

    names = sorted({note["name"] for note in notes if note.get("category") != "活动"})
    matches = await asyncio.gather(*(search(name) for name in names))
    closed = await closed_poi_ids(service, [row for rows, _ in matches for row in rows])
    closed_names = set()
    for name, (rows, brand_only) in zip(names, matches):
        flags = [row.get("id") in closed or is_closed(row) for row in rows]
        # 品牌简称无法区分营业中的分店和停业的旧店，保留写明分店的推荐。
        if flags and (any(flags) if brand_only else all(flags)):
            closed_names.add(name)
        elif rows and not brand_only:
            row = next(row for row, flag in zip(rows, flags) if not flag)
            for note in notes:
                if note["name"] == name:
                    note.update(amap_card_metadata(row))
                    photos = row.get("photos") or []
                    if photos and photos[0].get("url"):
                        note["image_url"] = photos[0]["url"]
    return [note for note in notes if note["name"] not in closed_names]


FOOD_QUERIES = {
    "火锅": "火锅", "烧烤": "烧烤", "本帮菜 / 地方菜": "上海本帮菜",
    "小吃": "小吃快餐", "日韩料理": "日本料理", "西餐": "西餐",
    "咖啡甜品": "咖啡甜品",
}


def food_category(name, poi_type="", description=""):
    text = f"{name} {poi_type} {description}"
    for category, pattern in (
        ("火锅", r"火锅|涮肉|涮羊|串串香"),
        ("咖啡甜品", r"咖啡|甜品|烘焙|蛋糕|奶茶|冰淇淋|面包|coffee"),
        ("日韩料理", r"日式|日本料理|日本餐厅|寿司|日料|韩国|韩式|釜饭|居酒屋"),
        ("西餐", r"西餐|牛排|意大利餐|法式餐|法餐|披萨|西式|墨西哥餐|美式"),
        ("烧烤", r"烧烤|烤串|烤鸡|烤羊|烤肉"),
        ("小吃", r"小吃|生煎|馒头|排骨年糕|小笼|面馆|蟹黄面|快餐|馄饨"),
        ("本帮菜 / 地方菜", r"中餐|本帮|德兴馆|粤菜|粤式|港九|川菜|湘菜|傣家|贵州菜|地方菜"),
    ):
        if re.search(pattern, text, re.I):
            return category
    return "其他"


def amap_card_metadata(row):
    metadata = {"parent_id": row.get("parent") if isinstance(row.get("parent"), str) else None,
                "typecode": row.get("typecode"), "poi_id": row.get("id"), "district": row.get("adname")}
    address = row.get("address")
    if isinstance(address, str):
        metadata["address"] = address
    try:
        longitude, latitude = map(float, row["location"].split(","))
        if isfinite(longitude) and isfinite(latitude):
            metadata["location"] = dict(longitude=longitude, latitude=latitude)
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    business = row.get("biz_ext")
    if isinstance(business, dict):
        hours = business.get("opentime_week") or business.get("opentime")
        if isinstance(hours, str):
            metadata["opening_hours"] = hours
    if row.get("opening_hours"):
        metadata["opening_hours"] = row["opening_hours"]
    return {key: value for key, value in metadata.items() if value}


def amap_food_price(row, url):
    details = row.get("biz_ext")
    if isinstance(details, dict):
        try:
            cost = float(details.get("cost"))
        except (TypeError, ValueError):
            return None
        if isfinite(cost) and cost > 0:
            return dict(amount=cost, label="高德餐厅人均消费参考", url=url, checked=date.today().isoformat())
    return None


def price_for(row, kind, request, url):
    if kind == "美食":
        return amap_food_price(row, url)
    if request.city in {"北京", "北京市"} and row["name"] in BEIJING_TICKETS:
        try:
            start = date.fromisoformat(request.start_date)
            end = date.fromisoformat(request.end_date)
            peak = 4 <= start.month <= 10
            if (end-start).days in range(32) and peak == (4 <= end.month <= 10):
                summer, winter, source = BEIJING_TICKETS[row["name"]]
                return dict(amount=summer if peak else winter, label="成人全价大门票，不含专馆",
                            url=source, checked="2026-11-24")
        except (TypeError, ValueError):
            pass


def matches_amap_category(typecode, category):
    """按高德 typecode 前缀判断 POI 是否真正属于当前分类。
    高德可能返回“100102|050000”这类用 | 连接的复合编码，拆分后任一命中即算匹配。"""
    codes = str(typecode or "").split("|")
    def has_prefix(prefixes):
        return any(any(code.startswith(prefix) for prefix in prefixes) for code in codes)
    if category == "美食":
        return has_prefix(("05",))
    if category == "景点":
        return has_prefix(("11",))
    if category == "活动":
        return has_prefix(("0806", "1402", "1403", "0801"))
    if category == "探索":
        return has_prefix(("0505", "0803", "0602"))
    return True


async def search_city_pois(city: str, keywords: str, *, prefix: str = ""):
    service = AmapRESTService()
    params = {"city": city, "citylimit": "true", "keywords": keywords, "extensions": "all", "offset": 15}
    if prefix:
        params["types"] = "|".join(code.ljust(6, "0") for code in prefix.split("|"))
    data = await service._request("place/text", **params)
    rows = []
    for row in data.get("pois") or []:
        metadata = amap_card_metadata(row)
        if not row.get("id") or not row.get("name") or "location" not in metadata:
            continue
        if prefix and not any(code.startswith(tuple(prefix.split("|"))) for code in str(row.get("typecode")).split("|")):
            continue
        declared = row.get("cityname")
        if outside_destination(city, row["name"], metadata.get("address", ""), Location.model_validate(metadata["location"]),
                               declared_city=declared if isinstance(declared, str) else ""):
            continue
        rows.append((row, metadata))
    closed = await closed_poi_ids(service, [row for row, _ in rows])
    return [(row, metadata) for row, metadata in rows if row["id"] not in closed]


def amap_recommendation(row, metadata, request, category):
    url = "https://uri.amap.com/marker?" + urlencode({
        "poiid": row["id"], "position": row.get("location", ""), "name": row["name"],
    })
    quote = price_for(row, category, request, url)
    photos = row.get("photos") or []
    return dict(
        id=int.from_bytes(sha256(row["id"].encode()).digest()[:6], "big"), city=request.city, country="中国",
        name=row["name"], category=category, tags=[], **metadata,
        food_category=food_category(row["name"], row.get("type")) if category == "美食" else None,
        description=metadata.get("address") or str(row.get("type") or ""), budget_level=request.budget_level,
        estimated_cost=quote["amount"] if quote else 0, price_evidence=quote, currency_code="CNY",
        rating=0, companions=[], source_type="amap", source_name="高德地图", source_url=url,
        reason="高德地点检索", score=0, image_url=photos[0].get("url") if photos else None,
    )


async def search_place_cards(city, keywords, start_date=None, end_date=None):
    request = RecommendationRequest(city=city, start_date=start_date, end_date=end_date)
    cards = []
    seen = set()
    for row, metadata in await search_city_pois(city, keywords):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        codes = str(row.get("typecode", ""))
        category = "美食" if matches_amap_category(codes, "美食") else "景点" if matches_amap_category(codes, "景点") else "探索"
        cards.append(amap_recommendation(row, metadata, request, category))
    return cards


async def search_travel_anchors(city, keywords, kind):
    prefix = {"hotel": "10", "flight": "1501", "rail": "1502", "metro": "1505", "coach": "1503",
              "hub": "1501|1502|1503|1505"}[kind]
    rows = await search_city_pois(city, keywords, prefix=prefix)
    result = {}
    for row, metadata in rows:
        result[row["id"]] = TravelPlace(city=city, name=row["name"], **metadata)
    return list(result.values())


def companion_hint(request):
    hints = {
        "个人旅行": ("博物馆", "独立书店", "咖啡馆", "美术展"),
        "情侣旅行": ("日落观景", "江边", "浪漫餐厅", "艺术展"),
        "朋友旅行": ("主题乐园", "网红打卡", "特色美食", "演出"),
        "亲子旅行": ("科技馆", "亲子体验", "亲子餐厅", "自然科普"),
        "家庭旅行": ("城市公园", "休闲街区", "家庭餐厅", "历史文化"),
        "长辈同行": ("古典园林", "茶馆", "地方菜", "博物馆"),
    }
    category = request.category or "探索"
    if request.travel_companions == "亲子旅行" and request.child_ages and category == "景点":
        return "|".join({"0~3岁":"公园","4~6岁":"动物园","7~12岁":"科技馆","13~17岁":"主题乐园"}[age] for age in request.child_ages)
    keys = ("景点", "探索", "美食", "活动")
    return hints[request.travel_companions][keys.index(category)] if category in keys and request.travel_companions in hints else ""


async def amap_places(request):
    types = {
        # 用具体餐饮中类而非大类 050000，避免返回主营住宿的“饭店/宾馆”。
        "美食": "050100|050200|050300|050400|050500|050600|050700|050800|050900",
        "景点": "110000",
        # 活动：影剧院（音乐厅/剧场/电影院）、展览馆、会展中心、体育场馆
        "活动": "080600|140200|140300|080100",
        # 探索：咖啡馆、娱乐场所、便民特色小店。
        # 说明：“小众/网红打卡”无法靠 POI 类型码精确表达，混合模式下由小红书笔记补充并优先。
        "探索": "050500|080300|060200",
    }
    category = request.category or "探索"
    if category not in types:
        return [], False
    service = AmapRESTService()
    page = max(1, request.page)
    params = dict(
        city=request.city, citylimit="true", types=types[category],
        extensions="all", offset=request.limit, page=page,
    )
    requested_food = request.food_category if category == "美食" else None
    if requested_food in FOOD_QUERIES:
        params["keywords"] = FOOD_QUERIES[requested_food]
    tasks = [service._request("place/text", **params)]
    # 北京景点保留特色票补逻辑，仅第一页
    featured = request.city in {"北京", "北京市"} and category == "景点" and page == 1
    if featured:
        tasks.append(service._request("place/text", keywords="|".join(BEIJING_TICKETS), **params))
    hint = companion_hint(request) if page == 1 and not requested_food else ""
    if hint:
        tasks.append(service._request("place/text", keywords=hint, **params))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    if isinstance(results[0], Exception):
        raise ValueError("高德地点查询暂不可用，请稍后重试")
    first = results[0]
    rows = list(first.get("pois", []))
    total = int(first.get("count") or 0)
    has_more = page * request.limit < total
    if featured and not isinstance(results[1], Exception):
        rows = [p for p in results[1].get("pois", []) if p.get("name") in BEIJING_TICKETS] + rows
    if hint and isinstance(results[-1], dict):
        rows = results[-1].get("pois", [])[:4] + rows
    # 高德深分页可能放宽类型，按分类前缀做二次严格过滤，避免“美食”里混入酒店等无关 POI。
    rows = [row for row in rows if matches_amap_category(row.get("typecode"), category)]
    closed = await closed_poi_ids(service, rows)
    places = []
    seen = set()
    for row in rows:
        if row.get("id") in seen:
            continue
        seen.add(row.get("id"))
        if not row.get("id") or not row["name"] or row["id"] in closed:
            continue
        typecode = str(row.get("typecode", ""))
        # 仅美食分类把餐饮 POI 标为“美食”；其余分类（含探索里的咖啡）统一标当前分类，避免跨类。
        kind = "美食" if category == "美食" and typecode.startswith("05") else category
        item = amap_recommendation(row, amap_card_metadata(row), request, kind)
        if not requested_food or item["food_category"] == requested_food:
            places.append(item)
    return places, has_more


def is_subplace(child, parent):
    if child is parent or child.get("category") != "景点" or parent.get("category") != "景点":
        return False
    if child["name"] == parent["name"] or (child.get("poi_id") and child.get("poi_id") == parent.get("poi_id")):
        return False
    if parent.get("poi_id") and child.get("parent_id") == parent["poi_id"]:
        return True
    names = map_place_names(parent.get("city") or "", parent["name"])
    if any(len(label) >= 3 and label in (child.get("address") or "") and
           not re.search(re.escape(label) + r"(附近|对面|旁|外)", child["address"]) for label in names):
        return True
    # Proximity alone would collapse independent landmarks in dense historic districts.
    if not (str(child.get("typecode")).startswith("11") and str(parent.get("typecode")).startswith("11")
            and child.get("location") and parent.get("location")):
        return False
    return (any(child["name"].startswith(label) and child["name"] != label for label in names)
            and distance_km(Location.model_validate(child["location"]), Location.model_validate(parent["location"])) < .3)


def merge_places(base, notes, limit):
    cards = [*base, *notes]
    children = set()
    for card in cards:
        if any(id(parent) not in children and is_subplace(card, parent) for parent in cards):
            children.add(id(card))
    base = [card for card in base if id(card) not in children]
    notes = [card for card in notes if id(card) not in children]
    by_name = {p["name"].strip().casefold(): p for p in base}
    extra = []
    for note in notes:
        key = note["name"].strip().casefold()
        if note.get("poi_id"):
            key = next((k for k, card in by_name.items() if card.get("poi_id") == note["poi_id"]), key)
        if key in by_name:
            if not by_name[key].get("price_evidence") and note.get("price_evidence"):
                by_name[key].update(price_evidence=note["price_evidence"], estimated_cost=note["estimated_cost"])
            by_name[key].update(recommendation_summary=note["recommendation_summary"],
                                avoidance_summary=note["avoidance_summary"], insight_url=note["source_url"])
        else:
            extra.append(note)
    primary = base[:limit-min(len(extra), max(1, limit//3))]
    return (primary + extra + base[len(primary):])[:limit]
