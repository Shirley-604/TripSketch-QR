"""Resolve selected card names to confirmed map POIs."""

from difflib import SequenceMatcher
import re
import unicodedata

from ..models.schemas import POIInfo
from .amap_rest_service import AmapRESTService
from .destination_scope import city_key

_SHANGHAI_ALIASES = {
    "外滩": ("外滩风景区",),
    "南翔馒头店": ("南翔馒头店(豫园店)", "南翔馒头店(城隍庙店)"),
    "愚园路": ("愚园路历史风貌区", "愚园路旅游休闲街区"),
    "小绍兴(云南南路店)": ("小绍兴(云南路老字号美食街店)",),
    "鲜得来(云南南路店)": ("鲜得来(云南路老字号美食街店)",),
    "三生釜饭": ("三生釜饭(全国首店)",),
    "徐家汇书院": ("上海市徐汇区图书馆(徐家汇书院)",),
}
_BUSINESS_SUFFIX = re.compile(r"\((?:暂停营业|暂时关闭|已关闭|停业)\)$")


def map_name_key(name: str) -> str:
    return "".join(unicodedata.normalize("NFKC", name).casefold().split())


def map_place_names(city: str, name: str) -> tuple[str, ...]:
    aliases = _SHANGHAI_ALIASES.get(map_name_key(name), ()) if city_key(city) == "上海" else ()
    if city_key(city) == "北京" and name in ("北京环球影城", "环球影城", "环球度假区"):
        aliases = ("北京环球度假区", "北京环球影城")
    return (name, *aliases)


def match_rank(city, name, row, category=None):
    """Rank city-limited POIs. Never drop branch qualifiers for restaurants."""
    declared = row.get("cityname") or row.get("city")
    if declared and city and city_key(str(declared)) != city_key(city):
        return 0
    candidate = _BUSINESS_SUFFIX.sub("", map_name_key(str(row.get("name") or "")))
    names = [map_name_key(label) for label in map_place_names(city, name)]
    if candidate in names:
        return 4 if candidate == names[0] else 3
    code = str(row.get("typecode") or "")
    kind = str(row.get("type") or "")
    food = category == "美食" or code.startswith("05") or "美食" in kind or "餐饮" in kind
    if food or re.search(r"店\)$", names[0]) or re.search(r"(停车场|出入口|售票处|[东西南北]门|公交站|地铁站)$", candidate):
        return 0

    def simplify(value):
        value = re.sub(r"\([^)]*\)|[·•的]", "", value)
        prefix = city_key(city)
        return value.removeprefix(prefix).removeprefix("市") if prefix and value.startswith(prefix) else value

    right = simplify(candidate)
    for label in names:
        left = simplify(label)
        if min(len(left), len(right)) < 2:
            continue
        if left == right or (min(len(left), len(right)) >= 3 and
                             (left in right or right in left) and min(len(left), len(right)) / max(len(left), len(right)) >= .55):
            return 2
        if (category in ("景点", "地标", "探索") and declared and code.startswith("11")
                and SequenceMatcher(None, left, right).ratio() >= .75):
            return 1
    return 0


def best_match(city, name, rows, category=None):
    ranked = [(match_rank(city, name, row, category), row) for row in rows]
    rank, row = max(ranked, key=lambda pair: pair[0], default=(0, None))
    return row if rank else None


async def resolve_map_place(service: AmapRESTService, city: str, name: str, category=None) -> POIInfo | None:
    fallback = None
    for query in dict.fromkeys(map_place_names(city, name)):
        matches = await service.search_poi(query, city, citylimit=True)
        for poi in matches:
            rank = match_rank(city, name, poi.model_dump(), category)
            if rank >= 3:
                if rank == 4:
                    return poi
                fallback = (rank, poi)
            elif rank and (not fallback or rank > fallback[0]):
                fallback = (rank, poi)
        if fallback and fallback[0] >= 3:
            break
    return fallback[1] if fallback else None
