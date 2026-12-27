"""Destination checks for cards and older itineraries without POI city metadata."""

import re

from ..models.schemas import Location


def city_key(city: str) -> str:
    value = city.strip().casefold().removesuffix("市")
    return "上海" if value == "shanghai" else value


_SHANGHAI_DISTRICTS = (
    "黄浦区", "徐汇区", "长宁区", "静安区", "普陀区", "虹口区", "杨浦区",
    "闵行区", "宝山区", "嘉定区", "浦东新区", "金山区", "松江区",
    "青浦区", "奉贤区", "崇明区",
)
_BEIJING_LANDMARK = re.compile(r"故宫|颐和园|天坛|北海公园|天安门|八达岭")


def outside_destination(
    destination: str, name: str, address: str = "", location: Location | None = None,
    *, declared_city: str = "",
) -> bool:
    if declared_city and city_key(declared_city) != city_key(destination):
        return True
    if city_key(destination) != "上海":
        return False
    if address.startswith(("北京", "Beijing")):
        return True
    if location and location.longitude and location.latitude:
        # Deliberately broad envelope. Useful for clear mismatches such as Beijing,
        # with room for islands and map coordinate-system differences.
        return not (120.8 <= location.longitude <= 122.2 and 30.6 <= location.latitude <= 32.0)
    if address.startswith(("上海", *_SHANGHAI_DISTRICTS)):
        return False
    return bool(_BEIJING_LANDMARK.search(name))


def has_foreign_reference(destination: str, text: str) -> bool:
    return city_key(destination) == "上海" and bool("北京" in text or _BEIJING_LANDMARK.search(text))
