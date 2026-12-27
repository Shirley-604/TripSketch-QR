"""A persistent, read-through-free catalog for the Shanghai demo."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3
from math import hypot
from statistics import median
from urllib.parse import parse_qs, urlencode, urlsplit

from ..models.schemas import RecommendationPlace, RecommendationRequest, RecommendationResponse
from .schedule_policy import POLICY
from .amap_rest_service import AmapRESTService
from .discovery import FOOD_QUERIES, amap_card_metadata, amap_food_price, closed_poi_ids, food_category
from .selected_itinerary import card_location
from .map_selection import map_place_names
from .note_titles import format_note_title
from .note_places import SUMMARY_MAX, SUMMARY_MIN, normalize_summary, strip_hashtags, summary_length
from .recommendation_store import get_recommendation_store
from .shanghai_photos import get_photo_index
from .shanghai_prices import official_price, restaurant_price

CATEGORIES = ("景点", "美食", "地标", "活动")
BUNDLED_CARD_SEED = Path(__file__).resolve().parents[1] / "data" / "shanghai_public_card_seed.json"
SHANGHAI_GUIDE_NOTES = BUNDLED_CARD_SEED.with_name("shanghai_guide_notes.json")
BUNDLED_CARD_REVISION = 8
CARD_LIMITS = {"美食": 400, "景点": 240, "地标": 240, "活动": 100}
CITY_GUIDE = "https://www.shanghai.gov.cn/shanghai/newshanghai/shgl2025.pdf#page=40"
LOCAL_BRANDS = "https://www.shanghai.gov.cn/zzrysj/20260415/40091daca936410bbe455e9d3030fe20.html"
NORTH_BUND = "https://www.meet-in-shanghai.net/cn/guide/these-treasure-landmarks-of-the-north-bund-can-be-visited-all-day-571721/"
SUZHOU_CREEK = "https://www.meet-in-shanghai.net/cn/news/walking-along-the-banks-of-suzhou-creek-these-public-spaces-are-worth-checking-in-366215/"
LANDMARKS = "https://www.meet-in-shanghai.net/cn/list-of-100-shanghai-cultural-and-tourism-resources/"
HUANGPU = "https://www.shanghai.gov.cn/huangpu/index.html"
RESTAURANTS = "https://www.shanghai.gov.cn/lnshflqjzc/20250512/086d8ee9eac74ebda52e3a6fc55eb586.html"
SEED = {
    "景点": [
        ("外滩", "沿黄浦江步行，欣赏外滩历史建筑与陆家嘴天际线。", LANDMARKS),
        ("豫园", "游览江南古典园林，与城隍庙商圈可安排在同一天。", HUANGPU),
        ("上海博物馆（东馆）", "在浦东参观中国古代艺术展，出发前查看当日展览与入馆规则。", "https://www.shanghai.gov.cn/pdwl/index.html"),
        ("上海新天地", "在石库门街区散步，可和中共一大会址周边一起游览。", LANDMARKS),
        ("东方明珠", "陆家嘴的标志性电视塔，可与浦东滨江连游。", CITY_GUIDE),
        ("静安寺", "位于南京西路，附近有静安公园与商圈。", CITY_GUIDE),
        ("朱家角", "青浦水乡古镇，可沿河道和石桥步行游览。", CITY_GUIDE),
        ("南京东路", "从南京路步行街走到黄浦江边，可顺路游览外滩。", HUANGPU),
    ],
    "美食": [
        ("南翔馒头店", "在豫园尝南翔小笼，适合与园林一起安排。", RESTAURANTS),
        ("鲜得来（云南南路店）", "上海老字号，招牌是排骨年糕。", RESTAURANTS),
        ("上海德兴馆（豫园店）", "豫园老路上的本帮菜选择，可与周边景点顺路安排。", RESTAURANTS),
        ("大壶春", "上海老字号生煎，选择与当天路线顺路的门店。", LOCAL_BRANDS),
        ("小杨生煎", "上海生煎品牌，门店位置与营业时间以当日查询为准。", LOCAL_BRANDS),
    ],
    "地标": [
        ("武康大楼", "从武康路和淮海中路交会处看街角建筑，拍照时留意通行。", LANDMARKS),
        ("愚园路", "沿历史街区散步，适合把几处想看的街角串成一段。", LANDMARKS),
        ("思南公馆", "沿思南路看历史住宅建筑，步行衔接新天地。", "https://whlyj.sh.gov.cn/cysc/20260814/24804e142cb94862b0d1557a4a35b6b2.html"),
        ("田子坊", "从泰康路进入里弄，适合安排一段短距离散步。", HUANGPU),
        ("北外滩", "在虹口滨江沿步道看黄浦江与陆家嘴。", NORTH_BUND),
        ("苏州河", "沿河选择一段适合步行的公共空间慢逛。", SUZHOU_CREEK),
        ("陆家嘴", "可沿浦东滨江步道查看外滩与黄浦江。", CITY_GUIDE),
        ("徐家汇", "可从徐家汇教堂周边开始步行游览。", CITY_GUIDE),
    ],
    "活动": [],
}
PUBLIC_EVENTS = [
    (
        "世界树之巅：美洲古代文明大展", "上海博物馆人民广场馆，观展前核对购票和开放时间。",
        "2026-07-09", "2027-11-14", "https://www.shanghaimuseum.cn/mu/frontend/pg/article/id/E00004238",
    ),
    (
        "风华视界：第十一届上海市民艺术大展", "上海环球港四楼环球大厅，可看美术、书法和摄影作品。",
        "2026-12-18", "2027-01-03", "https://www.shanghai.gov.cn/nw17239/20261202/a69fe2b8bc8f4f4bbb37861a96cc8e69.html",
    ),
]
PUBLIC_EVENTS.extend([
    ("丹青壮歌——2026年上海中国画院年展", "上海中国画院美术馆，岳阳路197号。",
     "2026-12-04", "2027-01-24", "https://www1.meet-in-shanghai.net/cn/news/new-arrival-the-last-big-exhibition-of-the-year-is-here-486457/"),
    ("达明安·赫斯特：制造相信", "浦东美术馆，滨江大道2777号。开放时间10:00–21:00。",
     "2026-12-16", "2027-08-15", "https://whlyj.sh.gov.cn/yshd/20261030/3eb3ba2bda464a67a2ea1cd474813639.html"),
    ("刘家琨：明月构想", "上海当代艺术博物馆，苗江路678号。周一闭馆，法定节假日除外。",
     "2026-11-14", "2027-02-28", "https://whlyj.sh.gov.cn/yshd/20261030/3eb3ba2bda464a67a2ea1cd474813639.html"),
    ("迪米特里·德·佩罗：声音剧场", "浦东美术馆，滨江大道2777号。",
     "2026-12-18", "2027-02-14", "https://www1.meet-in-shanghai.net/cn/news/new-arrival-the-last-big-exhibition-of-the-year-is-here-486457/"),
    ("何以中国——考古里的万年中国史", "苏州河工业文明展示馆，光复西路2690号。",
     "2026-12-05", "2027-01-03", "https://www.shanghai.gov.cn/nw17239/20261202/a69fe2b8bc8f4f4bbb37861a96cc8e69.html"),
    ("城市印象——第四届艺起少年优秀作品展", "上海嘉艺术馆，中江路677弄51号，周二至周日开放。",
     "2026-11-15", "2026-12-31", "https://www.shanghai.gov.cn/nw17239/20261202/a69fe2b8bc8f4f4bbb37861a96cc8e69.html"),
    ("环宇璀璨：大都会艺术博物馆珠宝珍藏展", "上海博物馆东馆，光明乳业第一特展厅。",
     "2026-11-18", "2027-05-05", "https://www.shanghaimuseum.cn/mu/upload/202611/f13bbe9d-3675-4829-838a-3b62fc1bd8ca.pdf"),
])
_MINHANG_EXHIBITIONS = "https://www.shanghai.gov.cn/nw17239/20261207/d3c76c4e88a940b19e58d24faed44811.html"
_PUTUO_EXHIBITIONS = "https://www.shanghai.gov.cn/nw17239/20261202/a69fe2b8bc8f4f4bbb37861a96cc8e69.html"
_JINGAN_LIBRARY = "https://www.shanghai.gov.cn/nw17239/20261130/db73343b4df24343add52610fba18735.html"
PUBLIC_EVENTS.extend([
    ("世界树之巅·美洲古代文明图文展（闵行）", "昌硕文化中心，宁虹路1122号E栋。以图文介绍中美洲古代文明，周一闭馆。",
     "2026-12-12", "2027-03-31", "https://www.shanghai.gov.cn/nw17239/20261207/9ea2a5cac46a4229b426037103ba5a79.html"),
    ("旷野咏叹：于差异处听见彼此", "诺亚N+艺术中心，查看俄罗斯艺术展。",
     "2026-11-17", "2027-02-28", "https://www.shanghai.gov.cn/nw17239/20261207/bfe4638d0f9247ffb9072f528ed22892.html"),
    ("YesorNo 雕塑作品展", "得丘礼享谷艺术区，申富路788号照道理艺术馆一楼。展览呈现西蒙·科冈与罗湘科的雕塑。",
     "2026-12-07", "2027-03-15", _MINHANG_EXHIBITIONS),
    ("想想也是件事·雕塑作品展", "得丘丷口儿艺术区，申富路789号艺术实验室。可了解从泥稿到铸铜的制作过程。",
     "2026-12-07", "2027-03-15", _MINHANG_EXHIBITIONS),
    ("泥性现场·张宁宁艺术作品展", "得丘礼享谷艺术区，申富路788号小画廊。可看以泥土为主要媒介的作品。",
     "2026-12-07", "2027-03-15", _MINHANG_EXHIBITIONS),
    ("一目了然·生活的书写展", "得丘热供站艺术区，春西路800号。展览提供现场书写与互动。",
     "2026-12-07", "2027-03-15", _MINHANG_EXHIBITIONS),
    ("秋石印社40周年回顾展", "得丘丷口儿艺术区，申富路789号丷口儿车站裙房。展出印社成员篆刻和发展资料。",
     "2026-12-07", "2026-12-31", _MINHANG_EXHIBITIONS),
    ("cleon「不讲道理」手作联展", "得丘礼享谷艺术区，申富路788号照道理艺术馆二楼。",
     "2026-12-26", "2026-12-27", _MINHANG_EXHIBITIONS),
    ("七宝中学教育集团三校学生艺术展", "得丘礼享谷艺术区，申富路788号照道理艺术馆二楼。",
     "2026-12-31", "2027-01-03", _MINHANG_EXHIBITIONS),
    ("举例说明·插画展", "得丘礼享谷艺术区，申富路788号照道理艺术馆二楼。园区公告提示春节假期闭馆。",
     "2027-01-10", "2027-03-15", _MINHANG_EXHIBITIONS),
    ("心境花语·陈妍音绘画作品展", "静安区图书馆海关主题馆，新闸路1708号一楼。周一及国定假日闭馆。",
     "2026-12-12", "2027-01-10", _JINGAN_LIBRARY),
    ("冬藏书香·童心向暖阳展览", "共和新路街道少儿图书馆，延长中路755号二楼。周一闭馆，可直接前往。",
     "2026-12-01", "2026-12-31", _JINGAN_LIBRARY),
    ("上海新年模型交流赛20周年回顾展", "宝山区文化馆，一楼展厅。汇集历届模型佳作与影像，需要预约。",
     "2026-12-12", "2027-01-18", "https://www.shanghai.gov.cn/nw17239/20261202/8adac216aba54c749157937d3e11dad1.html"),
    ("如果国宝会说话·普陀展", "石泉社区文化活动中心，宁强路33号B座三楼大厅。",
     "2026-12-25", "2026-12-31", _PUTUO_EXHIBITIONS),
    ("非遗埿金彩塑传承交流展", "真如社区文化活动中心，兰溪路968号三楼图书馆。",
     "2026-12-21", "2026-12-31", _PUTUO_EXHIBITIONS),
    ("变废为宝·环保作品展", "万里社区文化活动中心，真金路51号六楼走廊。",
     "2026-12-07", "2026-12-20", _PUTUO_EXHIBITIONS),
])
EVENT_VENUES = {
    event[0]: event[1].split("，")[0]
    for event in PUBLIC_EVENTS if "，" in event[1]
}
EVENT_VENUES["世界树之巅：美洲古代文明大展"] = "上海博物馆(人民广场馆)"
EVENT_VENUES["风华视界：第十一届上海市民艺术大展"] = "环球港"
for name, _, _, _, source in PUBLIC_EVENTS:
    if source == _MINHANG_EXHIBITIONS:
        EVENT_VENUES[name] = "得丘热供站艺术区" if name.startswith("一目了然") else "得丘礼享谷"
EVENT_QUOTES = {
    "达明安·赫斯特：制造相信": (80, "上海文旅公布票价起价"),
    "刘家琨：明月构想": (60, "上海文旅公布展览票价"),
}
EVENT_QUOTES.update({
    name: (0, "闵行区政府活动公告：展览免费开放")
    for name, _, _, _, source in PUBLIC_EVENTS if source == _MINHANG_EXHIBITIONS
})


_refresh_task: asyncio.Task | None = None
_refresh_state = {"status": "idle", "message": ""}


def _key(name: str) -> str:
    return "".join(name.replace("（", "(").replace("）", ")").split()).casefold()


_CLOSED_LABEL = re.compile(r"(?:暂停(?:营业|开放)|暂(?:时)?停业|暂不(?:营业|开放)|(?:暂时?|临时|永久|已)关闭|临时闭园|停业(?:整顿)?|歇业)[)）]?$")
# 高德 https://ditu.amap.com/place/B0FFF00P40 已确认云南南路旧店暂停营业。
_CLOSED_XIAOSHAOXING = re.compile(r"(?:上海)?小绍兴(?:\(?云南(?:南路|路老字号美食街|路)?店?\)?)?")


def _unavailable_card(card: dict) -> bool:
    name = _key(card.get("name") or "")
    if _CLOSED_LABEL.search(name) or _CLOSED_XIAOSHAOXING.fullmatch(name):
        return True
    link = urlsplit(card.get("source_url") or "")
    if link.hostname not in {"uri.amap.com", "ditu.amap.com"}:
        return False
    return link.path == "/place/B0FFF00P40" or "B0FFF00P40" in parse_qs(link.query).get("poiid", [])


def _stable_card(card: dict) -> dict:
    return {
        **card,
        "id": int.from_bytes(sha256(f"上海|{_key(card['name'])}".encode()).digest()[:6], "big"),
        "city": "上海",
    }


def _seed_cards() -> dict[str, list[dict]]:
    cards = {
        category: [
            _stable_card(dict(
                name=name, category=category, description=description, source_url=url,
                country="中国", tags=[], companions=[], budget_level="适中", estimated_cost=0,
                currency_code="CNY", rating=0, score=0, source_name="上海文旅公开资料",
                source_type="local", reason=description,
            ))
            for name, description, url in rows
        ]
        for category, rows in SEED.items()
    }
    cards["活动"] = [
        _stable_card(dict(
            name=name, category="活动", description=description, reason=description, source_url=url,
            event_start=first, event_end=last, event_date_evidence=f"{first} 至 {last}",
            country="中国", tags=[], companions=[], budget_level="适中", estimated_cost=0,
            currency_code="CNY", rating=0, score=0, source_name="展馆或文旅公告", source_type="local",
        ))
        for name, description, first, last, url in PUBLIC_EVENTS
    ]
    return cards


def _import_bundled_cards(cards: dict) -> None:
    if not BUNDLED_CARD_SEED.is_file():
        return
    public_cards = json.loads(BUNDLED_CARD_SEED.read_text(encoding="utf-8"))
    groups = {category: {_key(card["name"]): card for card in cards[category]} for category in CATEGORIES}
    for event in _seed_cards()["活动"]:
        groups["活动"].setdefault(_key(event["name"]), event)
    for raw in public_cards:
        card = RecommendationPlace.model_validate(raw).model_dump(exclude_none=True)
        if card["category"] not in groups or _unavailable_card(card):
            continue
        group = groups[card["category"]]
        key = _key(card["name"])
        previous = group.get(key)
        if previous is None:
            group[key] = _stable_card(card)
        elif card.get("poi_id"):
            for field in ("food_category", "location", "poi_id", "address", "opening_hours", "district", "image_url"):
                if card.get(field) is not None and not previous.get(field):
                    previous[field] = card[field]
            quote = card.get("price_evidence")
            prior_quote = previous.get("price_evidence") or {}
            if quote and (prior_quote.get("estimated") or quote["checked"] >= prior_quote.get("checked", "")):
                previous.update(price_evidence=quote, estimated_cost=quote["amount"])
        # Replace legacy truncated excerpts and wrong-place matches during seed migration.
        stale = previous and any(fragment in (previous.get("avoidance_summary") or "") for fragment in (
            "苏锡汤包个头大", "内部参观仅周日开放", "经典和辣", "可乐炸鸡、年糕",
        ))
        if previous and card.get("insight_url") and (
            stale or not previous.get("insight_url") or _summary_quality(card) > _summary_quality(previous)
        ):
            for field in ("insight_url", "insight_sources", "recommendation_summary", "avoidance_summary"):
                if field in card:
                    previous[field] = card[field]
    for category, group in groups.items():
        for card in group.values():
            if card.get("recommendation_summary") or card.get("avoidance_summary"):
                card.update(normalize_summary(card.get("recommendation_summary"), card.get("avoidance_summary")))
        cards[category] = list(group.values())


def _bootstrap(conn: sqlite3.Connection) -> sqlite3.Row:
    conn.execute("BEGIN IMMEDIATE")
    columns = {column["name"] for column in conn.execute("PRAGMA table_info(shanghai_demo_snapshot)")}
    if "bundled_revision" not in columns:
        conn.execute("ALTER TABLE shanghai_demo_snapshot ADD COLUMN bundled_revision INTEGER NOT NULL DEFAULT 0")
    row = conn.execute("SELECT * FROM shanghai_demo_snapshot WHERE id = 1").fetchone()
    if row is None or row["bundled_revision"] < BUNDLED_CARD_REVISION:
        cards = json.loads(row["cards"]) if row is not None else _seed_cards()
        _import_bundled_cards(cards)
        conn.execute("""
            INSERT INTO shanghai_demo_snapshot (id, cards, bundled_revision) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET cards = excluded.cards, bundled_revision = excluded.bundled_revision
        """, (json.dumps(cards, ensure_ascii=False), BUNDLED_CARD_REVISION))
        row = conn.execute("SELECT * FROM shanghai_demo_snapshot WHERE id = 1").fetchone()
    return row


def _load() -> tuple[dict, str | None]:
    with get_recommendation_store().get_connection() as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS shanghai_demo_snapshot (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                cards TEXT NOT NULL,
                updated_at TEXT,
                bundled_revision INTEGER NOT NULL DEFAULT 0
            )
        """)
        row = conn.execute("SELECT * FROM shanghai_demo_snapshot WHERE id = 1").fetchone()
        if row is None or "bundled_revision" not in row.keys() or row["bundled_revision"] < BUNDLED_CARD_REVISION:
            row = _bootstrap(conn)
    durations = POLICY["visitDurationByPlace"]
    cards = {category: [{**card, "visit_duration": card.get("visit_duration") or durations[card["name"]]}
                        if card["name"] in durations else card for card in group if not _unavailable_card(card)]
             for category, group in json.loads(row["cards"]).items()}
    return cards, row["updated_at"]


def _date_range(start: date | None, end: date | None) -> tuple[date, date]:
    today = datetime.now(timezone(timedelta(hours=8))).date()
    return start or today, end or start or today


def _event_overlaps(card: dict, start: date, end: date) -> bool:
    try:
        first = date.fromisoformat(card["event_start"])
        last = date.fromisoformat(card["event_end"])
    except (KeyError, TypeError, ValueError):
        return False
    return first <= last and max(first, start) <= min(last, end)


GROUP_ORDER = ("活动", "美食", "景点", "地标")
_AREA_NAMES = {"外滩", "新天地", "徐家汇", "北外滩", "陆家嘴", "朱家角", "田子坊", "苏州河", "南京东路"}


def _same_place(left, right):
    if left["category"] == "活动" or right["category"] == "活动":
        return _key(left["name"]) == _key(right["name"])
    if left.get("poi_id") and left["poi_id"] == right.get("poi_id"):
        return True
    left_name, right_name = [_key(card["name"]).removeprefix("上海") for card in (left, right)]
    if left_name == right_name:
        return True
    if left_name in _AREA_NAMES or right_name in _AREA_NAMES:
        return False
    base_left, base_right = left_name.partition("(")[0], right_name.partition("(")[0]
    if min(len(base_left), len(base_right)) < 3 or not (base_left in base_right or base_right in base_left):
        return False
    p, q = card_location(left), card_location(right)
    return bool(p and q and hypot((p.longitude - q.longitude) * 95, (p.latitude - q.latitude) * 111) < 0.3)


def _note_price(card, checked):
    brand = _key(card["name"]).partition("(")[0]
    for note in get_cached_place_notes(card["name"]):
        for clause in re.split(r"[。！；\n]", note["description"]):
            if brand not in _key(clause):
                continue
            match = re.search(r"人均\s*[:：]?\s*(?:约\s*)?[¥￥]?\s*(\d{1,4})(?![\d.～~—-])", clause)
            if match and 0 < int(match[1]) <= 5000:
                return dict(amount=int(match[1]), label="小红书笔记人均", url=note["source_url"],
                            checked=checked, estimated=True)
    return None


def _enrich_quotes(cards, first, last):
    checked = _date_range(None, None)[0].isoformat()
    for group in cards.values():
        for card in group:
            quote = official_price(card["name"], first, last)
            if card["name"] in EVENT_QUOTES:
                amount, label = EVENT_QUOTES[card["name"]]
                quote = dict(amount=amount, label=label, url=card["source_url"], checked="2026-12-10",
                             estimated="起价" in label)
            if not quote and card["category"] == "地标" and re.fullmatch(r".+(?:路|街|步道)(?:\s*×\s*.+(?:路|街))?", card["name"]):
                quote = dict(amount=0, label="公共街区，消费另计", url=card["source_url"], checked=checked)
            if card["category"] == "美食":
                card["food_category"] = card.get("food_category") or food_category(card["name"], description=card.get("description", ""))
            if quote:
                card.update(price_evidence=quote, estimated_cost=quote["amount"])

    for category in ("美食", "活动", "景点", "地标"):
        group = cards[category]
        for card in group:
            if card.get("price_evidence"):
                continue
            peers = [
                peer for peer in group if peer.get("price_evidence", None)
                and peer["price_evidence"]["amount"] > 0 and not peer["price_evidence"].get("estimated")
                and peer.get("food_category") == card.get("food_category")
                and (category != "美食" or "高德" in peer["price_evidence"]["label"])
            ]
            district_peers = [peer for peer in peers if card.get("district") and peer.get("district") == card["district"]]
            quote = None
            if peers:
                sample = district_peers or peers
                amounts = [peer["price_evidence"]["amount"] for peer in sample]
                estimate = round(median(amounts), 2)
                example = min(sample, key=lambda peer: abs(peer["price_evidence"]["amount"] - estimate))
                scope = "同区同类" if district_peers else "上海同类"
                quote = dict(amount=estimate, label=f"同类估算 · {scope} {len(sample)} 项中位数",
                             url=example["price_evidence"]["url"], checked=checked, estimated=True)
            if quote:
                card.update(price_evidence=quote, estimated_cost=quote["amount"])


@lru_cache(maxsize=1)
def get_guide_notes():
    if not SHANGHAI_GUIDE_NOTES.is_file():
        return {}
    return {_key(name): note for name, note in json.loads(SHANGHAI_GUIDE_NOTES.read_text(encoding="utf-8")).items()}


def get_snapshot(start: date | None = None, end: date | None = None) -> dict:
    cards, updated_at = _load()
    first, last = _date_range(start, end)
    _enrich_quotes(cards, first, last)
    cards["活动"] = [card for card in cards["活动"] if _event_overlaps(card, first, last)]
    seen = []
    guide_notes = get_guide_notes()
    for category in GROUP_ORDER:
        group = [card for card in cards[category] if not any(_same_place(card, prior) for prior in seen)]
        for card in group:
            for source in card.get("insight_sources") or []:
                source["title"] = format_note_title(source.get("title"))
            note = guide_notes.get(_key(card["name"]))
            if note:
                card["guide_note"] = note
        cards[category] = group
        seen.extend(group)
    return {"categories": cards, "photos": get_photo_index(), "updated_at": updated_at, "refresh": dict(_refresh_state)}


def get_cached_selection(places: list[dict], start: date, end: date) -> list[dict]:
    """Enrich matching cards while retaining places selected outside the snapshot."""
    groups, _ = _load()
    _enrich_quotes(groups, start, end)
    by_id = {card["id"]: card for cards in groups.values() for card in cards}
    selected = []
    for item in places:
        place_id, name = item.get("id"), item.get("name")
        card = by_id.get(place_id) if isinstance(place_id, int) else None
        if card is None or not isinstance(name, str) or _key(card["name"]) != _key(name):
            selected.append(item)
            continue
        selected.append({**card, "preferred_date": item.get("preferred_date"),
                         "visit_duration": item.get("visit_duration") or card.get("visit_duration"),
                         "avoidance_summary": item.get("avoidance_summary") or card.get("avoidance_summary")})
    return selected


def get_cached_cards_by_name(names: set[str]) -> dict[str, dict]:
    groups, _ = _load()
    by_name = {_key(card["name"]): card for cards in groups.values() for card in cards}
    return {name: by_name[_key(name)] for name in names if _key(name) in by_name}


def _summary_quality(card: dict) -> tuple[bool, int, int]:
    summary = normalize_summary(card.get("recommendation_summary"), card.get("avoidance_summary"))
    recommendation = summary["recommendation_summary"]
    avoidance = summary["avoidance_summary"]
    coverage = sum(value != "原文未提及" for value in summary.values())
    length = summary_length(recommendation, avoidance)
    return bool(coverage) and length >= SUMMARY_MIN, coverage, length if coverage else 0


def persist_refresh(updates: dict[str, list[RecommendationPlace]]) -> int:
    """Atomically publish newly verified cards; empty categories keep their previous snapshot."""
    prepared = {
        category: [_stable_card(card) for card in (place.model_dump() for place in updates.get(category, []))
                   if card["category"] == category and not _unavailable_card(card)]
        for category in CATEGORIES
    }
    received = sum(map(len, prepared.values()))
    if not received:
        return 0
    _load()
    today, _ = _date_range(None, None)
    with get_recommendation_store().get_connection() as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        cards = json.loads(conn.execute("SELECT cards FROM shanghai_demo_snapshot WHERE id = 1").fetchone()[0])
        for category, fresh in prepared.items():
            by_name = {_key(card["name"]): card for card in cards[category] if not _unavailable_card(card)}
            ordered = {}
            for card in fresh:
                key = _key(card["name"])
                previous = ordered.get(key) or by_name.get(key)
                if previous and previous.get("source_type") == "amap" and card.get("source_type") == "xiaohongshu":
                    card = {
                        **previous,
                        "recommendation_summary": card.get("recommendation_summary"),
                        "avoidance_summary": card.get("avoidance_summary"),
                        "insight_url": card["source_url"],
                        "insight_sources": card.get("insight_sources", []),
                    }
                elif previous and previous.get("source_type") == "xiaohongshu" and card.get("source_type") == "amap":
                    card = {**card, "insight_url": previous["source_url"],
                            "recommendation_summary": previous.get("recommendation_summary"),
                            "avoidance_summary": previous.get("avoidance_summary"),
                            "insight_sources": previous.get("insight_sources", [])}
                elif previous and previous.get("insight_url") and not card.get("insight_url"):
                    card = {**card, "insight_url": previous["insight_url"],
                            "recommendation_summary": previous.get("recommendation_summary"),
                            "avoidance_summary": previous.get("avoidance_summary"),
                            "insight_sources": previous.get("insight_sources", [])}
                if previous and _summary_quality(previous) > _summary_quality(card):
                    card = {
                        **card,
                        "insight_url": previous.get("insight_url") or previous.get("source_url"),
                        "recommendation_summary": previous.get("recommendation_summary"),
                        "avoidance_summary": previous.get("avoidance_summary"),
                        "insight_sources": previous.get("insight_sources", []),
                    }
                if previous:
                    card = {**card, **{field: previous[field] for field in (
                        "location", "poi_id", "address", "opening_hours", "district", "food_category", "image_url",
                    ) if not card.get(field) and previous.get(field)}}
                price = card.get("price_evidence") or (previous or {}).get("price_evidence")
                if price:
                    card = {**card, "price_evidence": price, "estimated_cost": price["amount"]}
                ordered[key] = card
            ordered.update({key: card for key, card in by_name.items() if key not in ordered})
            if category == "活动":
                ordered = {key: card for key, card in ordered.items() if _event_overlaps(card, today, date.max)}
            cards[category] = list(ordered.values())[:CARD_LIMITS[category]]
        conn.execute("UPDATE shanghai_demo_snapshot SET cards = ?, updated_at = ? WHERE id = 1",
                     (json.dumps(cards, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
    return received


FOOD_CUES = re.compile(r"招牌|必点|口味|调味|分量|好吃|美味|入味|鲜嫩|酥脆|份量|回购")
FOOD_AVOID_CUES = re.compile(r"等位|甜腻|发腻|死咸|太咸|太甜|太油|太辣|售罄|限量|需订位")
RECOMMEND_CUES = re.compile(r"汤汁丰富|个头大|好逛|推荐|值得|适合|可以|夜景|看日落|拍照|打卡|好看|免费|灯光|散步|走走|逛|漫步")
AVOID_CUES = re.compile(r"避雷|别去|不建议|排队|人多|预约|闭馆|不开放|限流|提前|注意|错峰|拥挤")
UNSUITABLE = re.compile(r"https?://|@|联系方式|手机号|微信号|身份证|\d{6,}", re.I)


def _cached_notes(path) -> list[tuple[str, str, str]]:
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            rows = conn.execute("""
                SELECT json_extract(payload, '$.title'), json_extract(payload, '$.desc'),
                       json_extract(payload, '$.url')
                FROM cached_note_details WHERE json_valid(payload)
                ORDER BY saved_at DESC LIMIT 2000
            """).fetchall()
    except sqlite3.Error:
        return []

    notes = []
    for title, body, url in rows:
        if not all(isinstance(value, str) for value in (title, body, url)):
            continue
        if "上海" not in title and "上海" not in body and not re.search(
            r"沪上|魔都|外滩|陆家嘴|徐家汇|武康路|朱家角|新天地|愚园路|前滩|蟠龙天地|淀山湖|横沙岛|嘉定孔庙|广富林|豫园|静安寺|浦东新区|上海话|苏河湾|金山嘴|东平国家森林公园", f"{title} {body}"
        ):
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme != "https" or parsed.netloc not in {"www.xiaohongshu.com", "xiaohongshu.com"}:
            continue
        if re.fullmatch(r"/explore/[0-9a-f]{24}", parsed.path):
            notes.append((title, body, f"https://www.xiaohongshu.com{parsed.path}"))
    return notes


def _linked_place_notes(key: str, path: Path) -> dict[str, dict]:
    """Load cached bodies explicitly associated with a Shanghai snapshot card."""
    store_path = get_recommendation_store().db_path
    try:
        with closing(sqlite3.connect(store_path.as_uri() + "?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT cards FROM shanghai_demo_snapshot WHERE id = 1").fetchone()
        if row is None:
            return {}
        groups = json.loads(row[0])
        links = []
        for group in groups.values():
            for card in group:
                if _key(card["name"]) != key:
                    continue
                links.append(card.get("insight_url"))
                links.extend(source.get("url") for source in card.get("insight_sources") or [])
        matches = {}
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            for link in links:
                if not isinstance(link, str):
                    continue
                parsed = urlsplit(link)
                match = re.fullmatch(r"/explore/([0-9a-f]{24})", parsed.path)
                if parsed.scheme != "https" or parsed.netloc not in {"www.xiaohongshu.com", "xiaohongshu.com"} or not match:
                    continue
                url = f"https://www.xiaohongshu.com{parsed.path}"
                if url in matches:
                    continue
                row = conn.execute("""
                    SELECT json_extract(payload, '$.title'), json_extract(payload, '$.desc')
                    FROM cached_note_details WHERE note_id = ? AND json_valid(payload)
                """, (match.group(1),)).fetchone()
                if row and all(isinstance(value, str) and value.strip() for value in row):
                    title, body = row
                    matches[url] = {"name": title, "description": body, "source_url": url}
        return matches
    except (OSError, sqlite3.Error, ValueError):
        return {}


def get_cached_place_notes(name: str) -> list[dict]:
    """Reuse explicitly linked notes and notes that identify the place by name."""
    path = get_recommendation_store().db_path.parent / "xhs_note_cache.sqlite3"
    key = _key(name)
    if not key:
        return []
    matches = _linked_place_notes(key, path)
    brand, separator, branch = key.partition("(")
    brand = brand.removeprefix("上海") or brand
    branch = branch.removesuffix(")").removesuffix("店")
    for title, body, url in _cached_notes(path):
        text = _key(f"{title} {body}")
        found = key in text or (separator and branch and brand in text and branch in text)
        if found:
            matches.setdefault(url, {"name": title, "description": body, "source_url": url})
    return list(matches.values())[:5]


def _evidence_for(
    name: str, title: str, body: str, other_places: set[str], *, food: bool = False,
) -> dict[str, str]:
    recommendations: list[str] = []
    warnings: list[str] = []
    title, body = strip_hashtags(title), strip_hashtags(body)
    sentences = [line.strip(" ，、-·\t") for line in re.split(r"[\n。；！？]", body) if line.strip()]
    title_focused = name in title.replace("北外滩", "") if name == "外滩" else name in title
    for line in sentences:
        mentions = {place for place in other_places if place in line}
        if name == "外滩":
            place_found = name in line.replace("北外滩", "")
        else:
            place_found = name in line
        if not food and re.search("招牌菜|蘸料|生煎|猪皮冻|餐厅|葱油拌面|等位|店内全天营业", line):
            continue
        if not place_found and not (title_focused and not mentions):
            continue
        if mentions and place_found:
            anchor = line.find(name)
            if name == "外滩":
                matched = re.search(r"(?<!北)外滩", line)
                if not matched:
                    continue
                anchor = matched.start()
            tail = line[anchor + len(name):]
            stops = [tail.find(place) for place in mentions if place in tail]
            if stops:
                tail = tail[:min(stops)]
            line = name + tail
        if UNSUITABLE.search(line) or not 6 <= len(line) <= SUMMARY_MAX:
            continue
        def warning(part):
            part = re.sub(r"(?:无需|不用|免|不必|不)(?:预约|排队)", "", part)
            return AVOID_CUES.search(part) or (food and FOOD_AVOID_CUES.search(part))
        if warning(line) and not (RECOMMEND_CUES.search(line) or FOOD_CUES.search(line)):
            if line not in warnings:
                warnings.append(line)
        elif warning(line):
            for part in re.split("[，,]", line):
                if warning(part) and part not in warnings:
                    warnings.append(part)
                elif RECOMMEND_CUES.search(part) and part not in recommendations:
                    recommendations.append(part)
        elif RECOMMEND_CUES.search(line) or (food and FOOD_CUES.search(line)):
            if line not in recommendations:
                recommendations.append(line)
    return normalize_summary("。".join(recommendations), "。".join(warnings))


def cache_local_recommendations() -> int:
    """Upgrade short summaries with attributable excerpts from existing local notes."""
    cards, _ = _load()
    names = {card["name"].split("（", 1)[0] for group in cards.values() for card in group}
    notes = _cached_notes(get_recommendation_store().db_path.parent / "xhs_note_cache.sqlite3")
    updates: dict[str, list[RecommendationPlace]] = {category: [] for category in CATEGORIES}
    for category in CATEGORIES:
        for card in cards[category]:
            if card.get("insight_url") and card.get("recommendation_summary") not in (None, "", "原文未提及"):
                continue
            name = card["name"].split("（", 1)[0]
            candidates = (
                {
                    **_evidence_for(name, title, body, names - {name}, food=category == "美食"),
                    "insight_url": url,
                    "insight_sources": [],
                }
                for title, body, url in notes
            )
            best = max(candidates, key=_summary_quality, default=None)
            if best and _summary_quality(best) > _summary_quality(card):
                updates[category].append(RecommendationPlace.model_validate({**card, **best}))
    return persist_refresh(updates)


def cache_place_insights(name: str, summary: dict, *, category: str | None = None) -> None:
    """Keep the successful output from the existing user-triggered summary action."""
    cards, _ = _load()
    if category == "探索":
        category = "地标"
    updates = {}
    for group_category, group in cards.items():
        if category and group_category != category:
            continue
        matches = [card for card in group if _key(card["name"]) == _key(name)]
        if matches:
            updates[group_category] = [
                RecommendationPlace.model_validate({
                    **card,
                    **normalize_summary(summary.get("recommendation_summary"), summary.get("avoidance_summary")),
                    "insight_url": summary["source_url"],
                    "insight_sources": summary.get("sources", []),
                })
                for card in matches
            ]
    persist_refresh(updates)


async def summarize_cached_places(fetch: Callable[[str, str, list[dict]], Awaitable[dict]]) -> int:
    """Prefer multi-note summaries for places with cached evidence, without fetching notes in a loop."""
    groups, _ = await asyncio.to_thread(_load)
    pending = [card for category in GROUP_ORDER for card in groups[category] if not _summary_quality(card)[0]]
    semaphore = asyncio.Semaphore(3)

    async def summarize(card):
        async with semaphore:
            notes = await asyncio.to_thread(get_cached_place_notes, card["name"])
            if len(notes) < 2:
                return 0
            try:
                response = await asyncio.wait_for(fetch(card["name"], card["category"], notes), timeout=45)
            except (TimeoutError, ValueError, OSError):
                return 0
            summary = response.get("data")
            if not summary or not summary.get("source_url") or _summary_quality(summary) <= _summary_quality(card):
                return 0
            await asyncio.to_thread(cache_place_insights, card["name"], summary, category=card["category"])
            return 1

    return sum(await asyncio.gather(*(summarize(card) for card in pending[:12])))


async def prefetch_food_insights(
    fetch: Callable[[str], Awaitable[dict]],
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Fill the existing Shanghai food catalog from the same pipeline as card details."""
    cards, _ = await asyncio.to_thread(_load)
    pending = [card for card in cards["美食"] if not _summary_quality(card)[0]]
    updated = 0
    for index, card in enumerate(pending, 1):
        if progress:
            progress(index, len(pending))
        try:
            response = await asyncio.wait_for(fetch(card["name"]), timeout=100)
        except (TimeoutError, ValueError, OSError):
            continue
        summary = response.get("data")
        if summary and summary.get("source_url") and _summary_quality(summary) > _summary_quality(card):
            await asyncio.to_thread(cache_place_insights, card["name"], summary, category="美食")
            updated += 1
        elif not summary and any(
            marker in response.get("message", "") for marker in ("未登录", "登录已失效", "登录失效", "需要登录", "重新扫码", "安全验证", "无法连接本机", "授权失败", "尚未配置模型")
        ):
            return {"updated": updated, "blocked": response["message"]}
    return {"updated": updated, "blocked": ""}


def enrich_base_catalog() -> int:
    cards, _ = _load()
    existing = {_key(card["name"]) for group in cards.values() for card in group}
    additions = {
        category: [RecommendationPlace.model_validate(card) for card in group if _key(card["name"]) not in existing]
        for category, group in _seed_cards().items()
    }
    return persist_refresh(additions)


def _store_snapshot_prices(quotes: dict[int, dict]) -> int:
    if not quotes:
        return 0
    with get_recommendation_store().get_connection() as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT cards FROM shanghai_demo_snapshot WHERE id = 1").fetchone()
        cards = json.loads(row["cards"])
        for group in cards.values():
            for card in group:
                quote = quotes.get(card["id"])
                if quote:
                    card.update(price_evidence=quote, estimated_cost=quote["amount"])
        conn.execute("UPDATE shanghai_demo_snapshot SET cards = ? WHERE id = 1",
                     (json.dumps(cards, ensure_ascii=False),))
    return len(quotes)


async def cache_snapshot_prices() -> int:
    cards, _ = await asyncio.to_thread(_load)
    today, _ = _date_range(None, None)
    quotes = {}
    for group in cards.values():
        for card in group:
            quote = official_price(card["name"], today, today)
            if quote:
                quotes[card["id"]] = quote
    try:
        service = AmapRESTService()
    except ValueError:
        service = None
    if service:
        for card in cards["美食"]:
            try:
                quote = await restaurant_price(service, card["name"])
            except ValueError:
                continue
            if quote:
                quotes[card["id"]] = quote
            await asyncio.sleep(0.25)
    for card in cards["美食"]:
        if card["id"] not in quotes and not card.get("price_evidence"):
            quote = await asyncio.to_thread(_note_price, card, today.isoformat())
            if quote:
                quotes[card["id"]] = quote
    return await asyncio.to_thread(_store_snapshot_prices, quotes)


async def fetch_map_cards() -> dict[str, list[RecommendationPlace]]:
    """Cache coordinates and venue metadata, plus a price-backed food sample in each category."""
    service = AmapRESTService()
    limit = asyncio.Semaphore(3)
    aliases = {
        "外滩": ("外滩风景区",),
        "朱家角": ("上海朱家角古镇旅游区",),
        "豫园": ("上海豫园",),
        "田子坊": ("上海田子坊",),
        "东方明珠": ("东方明珠广播电视塔", "东方明珠电视塔"),
        "南翔馒头店": ("南翔馒头店(豫园店)", "南翔馒头店(城隍庙店)"),
        "愚园路": ("愚园路历史风貌区", "愚园路旅游休闲街区"),
        "新乐路82号": ("上海东正教堂", "东正教堂", "圣母大堂"),
    }

    async def find(**kwargs):
        try:
            async with limit:
                return (await service._request("place/text", city="上海", citylimit="true",
                                               extensions="all", **kwargs)).get("pois") or []
        except ValueError:
            return []

    async def locate(card):
        name = card["name"]
        query = EVENT_VENUES.get(name, name)
        accepted = {_key(candidate) for candidate in (*map_place_names("上海", query), *aliases.get(name, ()))}
        if card.get("poi_id") and card.get("location"):
            return None
        keywords = "朱家角古镇" if name == "朱家角" else query
        for poi in await find(keywords=keywords, offset=12):
            if _key(poi.get("name") or "") not in accepted:
                continue
            metadata = amap_card_metadata(poi)
            if "location" not in metadata:
                continue
            url = "https://uri.amap.com/marker?" + urlencode(
                {"poiid": poi.get("id", ""), "position": poi["location"], "name": name})
            enriched = {**card, **metadata}
            if card["category"] == "美食":
                quote = amap_food_price(poi, url)
                enriched.update(food_category=food_category(name, poi.get("type")))
                if quote:
                    enriched.update(price_evidence=quote, estimated_cost=quote["amount"])
            return RecommendationPlace.model_validate(enriched)
        return None

    async def food_group(category, keyword):
        rows = await find(keywords=keyword, types="050000", offset=25)
        closed = await closed_poi_ids(service, rows)
        result = []
        for poi in rows:
            name, poi_id = poi.get("name", ""), poi.get("id")
            if not poi_id or poi_id in closed or not name or food_category(name, poi.get("type")) != category:
                continue
            metadata = amap_card_metadata(poi)
            if "location" not in metadata:
                continue
            url = "https://uri.amap.com/marker?" + urlencode(
                {"poiid": poi_id, "position": poi["location"], "name": name})
            quote = amap_food_price(poi, url)
            if quote is None:
                continue
            result.append(RecommendationPlace(
                id=0, city="上海", country="中国", category="美食", name=name, food_category=category,
                description=metadata.get("address") or poi.get("type") or category,
                reason="高德地点与人均消费", price_evidence=quote, estimated_cost=quote["amount"],
                budget_level="适中", currency_code="CNY", rating=0, score=0, source_type="amap",
                source_name="高德地图", source_url=url, **metadata,
            ))
            if len(result) >= 6:
                break
        return result

    cards, _ = _load()
    results, food_results = await asyncio.gather(
        asyncio.gather(*(locate(card) for group in cards.values() for card in group)),
        asyncio.gather(*(food_group(category, keyword) for category, keyword in FOOD_QUERIES.items())),
    )
    grouped = {category: [] for category in CATEGORIES}
    for result in results:
        if result:
            grouped[result.category].append(result)
    for group in food_results:
        grouped["美食"].extend(group)
    return grouped


def start_refresh(
    fetch: Callable[[RecommendationRequest], Awaitable[RecommendationResponse]],
    start: date | None,
    end: date | None,
    *,
    fetch_food_insights: Callable[[str], Awaitable[dict]] | None = None,
    fetch_cached_insights: Callable[[str, str, list[dict]], Awaitable[dict]] | None = None,
) -> dict:
    global _refresh_task
    if _refresh_task is None or _refresh_task.done():
        _refresh_state.update(status="running", message="正在后台更新上海推荐，仍可浏览现有卡片。")
        _refresh_task = asyncio.create_task(_refresh(fetch, start, end, fetch_food_insights, fetch_cached_insights))
    return dict(_refresh_state)


async def _refresh(fetch, start: date | None, end: date | None, fetch_food_insights=None, fetch_cached_insights=None):
    first, last = _date_range(start, end)
    event_end = last if end is not None else first + timedelta(days=29)
    updates = {category: [] for category in CATEGORIES}

    async def collect_notes():
        for category in CATEGORIES:
            try:
                request = RecommendationRequest(
                    city="上海", category=category, source="xiaohongshu", limit=9,
                    start_date=first.isoformat(), end_date=event_end.isoformat(),
                )
                response = await asyncio.wait_for(fetch(request), timeout=170)
                updates[category].extend(response.data)
            except Exception:
                # Upstream errors are already handled at the POI endpoint. Keep last good cards.
                continue

    try:
        map_result, _ = await asyncio.gather(fetch_map_cards(), collect_notes(), return_exceptions=True)
        if isinstance(map_result, dict):
            for category, cards in map_result.items():
                updates[category] = cards + updates[category]
        received = await asyncio.to_thread(persist_refresh, updates)
        _refresh_state["message"] = "正在更新已选地点的价格缓存，仍可浏览现有卡片。"
        prices = await cache_snapshot_prices()
        model_summaries = 0
        if fetch_cached_insights:
            _refresh_state["message"] = "正在整理本地笔记中的景点摘要。"
            model_summaries = await summarize_cached_places(fetch_cached_insights)
        local_notes = model_summaries + await asyncio.to_thread(cache_local_recommendations)
        food = {"updated": 0, "blocked": ""}
        if fetch_food_insights:
            def report(index: int, total: int) -> None:
                _refresh_state["message"] = f"正在预缓存美食笔记摘要（{index}/{total}），仍可浏览现有卡片。"
            food = await prefetch_food_insights(fetch_food_insights, report)
        if received or local_notes or food["updated"] or prices:
            notes = sum(card.source_type == "xiaohongshu" for rows in updates.values() for card in rows)
            _refresh_state.update(status="done", message=f"已更新上海推荐：收到 {received} 条地点结果，其中小红书 {notes} 条，另整理 {local_notes} 张本地笔记摘要。")
        else:
            _refresh_state.update(status="failed", message="本次未获取到可用地点，已保留原有推荐。")
        if prices:
            _refresh_state["message"] += f" 已核对 {prices} 张卡片的价格。"
        if fetch_food_insights:
            _refresh_state["message"] += f" 美食摘要新增或补充 {food['updated']} 张。"
            if food["blocked"]:
                _refresh_state["message"] += f" {food['blocked']}"
    except Exception:
        _refresh_state.update(status="failed", message="上海推荐更新失败，已保留原有推荐。")
