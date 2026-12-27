import pytest

from app.models.schemas import Location, POIInfo
from app.services.amap_rest_service import AmapRESTService
from app.services.map_selection import resolve_map_place


def poi(name):
    return POIInfo(
        id=name, name=name, type="美食", address="上海",
        location=Location(longitude=121.48, latitude=31.22),
    )


@pytest.mark.asyncio
async def test_locate_checked_branch_even_when_provider_marks_it_closed():
    class MapService:
        async def search_poi(self, name, city, citylimit):
            assert city == "上海市" and citylimit
            return [poi("小绍兴(丽园路店)"), poi("小绍兴(云南路老字号美食街店)(暂停营业)")]

    result = await resolve_map_place(MapService(), "上海市", "小绍兴（云南南路店）")
    assert result.name.endswith("(暂停营业)")


@pytest.mark.asyncio
async def test_locate_does_not_use_a_different_branch_or_nearby_business():
    class MapService:
        async def search_poi(self, name, city, citylimit):
            return [poi("鲜得来(即墨路店)"), poi("咖啡(鲜得来云南南路店旁)")]

    assert await resolve_map_place(MapService(), "上海", "鲜得来（云南南路店）") is None


@pytest.mark.asyncio
async def test_amap_retries_transient_request_quota(monkeypatch):
    service = AmapRESTService.__new__(AmapRESTService)
    service.key = "test-map-selection-quota"
    calls = []

    async def fetch(path, **params):
        calls.append(path)
        if len(calls) == 1:
            raise ValueError("高德服务返回错误：CUQPS_HAS_EXCEEDED_THE_LIMIT")
        return {"pois": []}

    monkeypatch.setattr(service, "_fetch", fetch)
    assert await service._request("place/text", keywords="测试地图") == {"pois": []}
    assert calls == ["place/text", "place/text"]
