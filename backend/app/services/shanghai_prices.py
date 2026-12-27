"""Source-backed prices for the Shanghai recommendation catalog."""

from datetime import date, timedelta
from urllib.parse import urlencode

from .amap_rest_service import AmapRESTService
from .discovery import amap_food_price
from .map_selection import map_place_names, map_name_key

_HUANGPU = "https://www.shanghai.gov.cn/huangpu/index.html"
_LANDMARKS = "https://portuguese.shanghai.gov.cn/cmsres/21/215358590a7a4774b13510018a69b9f8/ddfcf27fd2280dcc79e826926865b83e.pdf#page=13"
_CITY_PLAN = "https://www.shanghai.gov.cn/gwk/search/content/cf46474f-4259-4087-ada5-105e2ec94971"
_WALK = "https://whlyj.sh.gov.cn/cysc/20220228/25a0b870bdf34fa7a84e76d6edd2375c.html"

_OFFICIAL = {
    "外滩": (0, "滨江公共步道免费", _LANDMARKS),
    "南京东路": (0, "步行街公共区域免费", _LANDMARKS),
    "朱家角": (0, "古镇公共区免费，园林和游船另计",
              "https://english.shanghai.gov.cn/en-ScenicSpots/20261119/62cefa233b124fc9993905897b6f89b4.html"),
    "上海博物馆（东馆）": (0, "常设展免费，部分特展另计", _HUANGPU),
    "徐家汇书院": (0, "公共图书馆免费开放，收费活动另计",
                    "https://www.shanghai.gov.cn/cmsres/5a/5ad0d777931e4c2589a7c1503e21b131/da3ab2cea93b8f512d7cfaa03df25c4c.pdf#page=3"),
    "东方明珠": (0, "城市广场和零米大厅免费，登塔另购票",
                 "https://cmp.whlyj.sh.gov.cn/CMP/news_view.ac?id=96c77bbbdda14bf1a87b449e1b64a9d9"),
    "上海新天地": (0, "街区公共步行区域免费，店铺另计", _LANDMARKS),
    "新天地": (0, "街区公共步行区域免费，店铺另计", _LANDMARKS),
    "田子坊": (0, "街区公共步行区域免费，店铺另计", _CITY_PLAN),
    "北外滩": (0, "滨江公共步道免费",
                "https://www.meet-in-shanghai.net/cn/guide/these-treasure-landmarks-of-the-north-bund-can-be-visited-all-day-571721/"),
    "苏州河": (0, "滨河公共步道免费，游船另计",
                "https://www.meet-in-shanghai.net/cn/news/walking-along-the-banks-of-the-suzhou-creek-these-public-spaces-are-worth-checking-in-366215/"),
    "武康大楼": (0, "街边外观打卡免费", _WALK),
    "思南公馆": (0, "街区公共步行区域免费，展览和店铺另计", _WALK),
    "陆家嘴": (0, "滨江公共步道免费，观景台另计", _LANDMARKS),
    "愚园路": (0, "公共街道步行免费",
                "https://whlyj.sh.gov.cn/gqfc/20251113/8d144480095e47bfb86b92b3e704fc24.html"),
    "东湖路": (0, "公共街道步行免费",
                "https://www.shanghai.gov.cn/nw4411/20260421/937128d865674b4fbfbcb847319e68c4.html"),
    "新乐路82号": (0, "仅街边外观打卡免费",
                    "https://www.shanghai.gov.cn/nw4411/20260421/937128d865674b4fbfbcb847319e68c4.html"),
    "BFC": (0, "外滩枫径公共步行区域免费，消费另计",
             "https://www.shanghai.gov.cn/citywalk/20260625/9dfb6f86b9664e018607b5cc9ec9a53c.html"),
    "静安寺": (50, "日常入寺参考价，节日以寺方公告为准",
                "https://www.cnta-osaka.jp/PDF/%E4%B8%8A%E6%B5%B7%E5%B0%8F%E7%94%BA-2025.pdf#page=32"),
    "世界树之巅：美洲古代文明大展": (148, "展览成人全价票",
                                   "https://www.jfdaily.com/sgh/detail?id=4066538"),
    "徐家汇": (0, "开放型景区公共区域免费，场馆另计",
                "https://japanese.shanghai.gov.cn/ja-%20PlacestoGo/20240710/0bd372e84a34498e813f5c6c3639ab09.html"),
}
_OFFICIAL = {map_name_key(name): price for name, price in _OFFICIAL.items()}

_REFERENCE_BRANCHES = {
    "小杨生煎": "小杨生煎(上海宏伊广场店)",
    "大壶春": "大壶春(四川中路店)",
    "细记港九大牌档": "细记港九大牌档(人民广场店)",
    "火烧云傣家菜": "浩海火烧云傣家菜(新天地广场店)",
    "金匠寿司": "金匠寿司(新世界城店)",
    "李百蟹·蟹黄面·临江餐厅（外滩·豫园店）": "李百蟹·蟹黄面·江景餐厅(外滩·豫园店)",
}


def official_price(name: str, start: date, end: date) -> dict | None:
    key = map_name_key(name)
    entry = _OFFICIAL.get(key)
    if key == "豫园":
        span = (end - start).days
        peak = span > 365 or any(
            (start + timedelta(days=index)).month in {4, 5, 6, 9, 10, 11}
            for index in range(span + 1)
        )
        entry = (40 if peak else 30, "豫园成人门票，按行程日期估算", _HUANGPU)
    if entry:
        amount, label, url = entry
        return dict(amount=amount, label=label, url=url, checked="2026-12-04")
    return None


async def restaurant_price(service: AmapRESTService, name: str) -> dict | None:
    branch = _REFERENCE_BRANCHES.get(name)
    accepted = set(map(map_name_key, map_place_names("上海", name)))
    if branch:
        accepted.add(map_name_key(branch))
    short_name = name.partition("（")[0]
    for keyword in dict.fromkeys((branch or name, short_name)):
        data = await service._request(
            "place/text", keywords=keyword, city="上海", citylimit="true", extensions="all", offset=10,
        )
        for row in data.get("pois") or []:
            official_name = row.get("name") or ""
            if map_name_key(official_name) not in accepted or not row.get("id"):
                continue
            url = "https://uri.amap.com/marker?" + urlencode({
                "poiid": row["id"], "name": official_name, "position": row.get("location") or "",
            })
            quote = amap_food_price(row, url)
            if quote:
                quote["label"] = f"高德人均参考 · {official_name}"
                return quote
    return None
