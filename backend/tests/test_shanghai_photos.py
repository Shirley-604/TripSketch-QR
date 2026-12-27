import base64
from io import BytesIO
from PIL import Image

import pytest

from app.services import shanghai_photos
from app.services.recommendation_store import RecommendationStore


def test_cached_shanghai_photo_has_stable_place_and_credit(monkeypatch, tmp_path):
    store = RecommendationStore.__new__(RecommendationStore)
    store.db_path = tmp_path / "trip_planner.sqlite3"
    monkeypatch.setattr(shanghai_photos, "get_recommendation_store", lambda: store)
    assert shanghai_photos.get_photo(123) is None
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aB2sAAAAASUVORK5CYII=")
    assert shanghai_photos.store_photos([(123, png, "", "像素占位")]) == 0
    buffer = BytesIO()
    Image.new("RGB", (900, 675)).save(buffer, "PNG", compress_level=0)
    assert not shanghai_photos.photo_score(buffer.getvalue())
    buffer = BytesIO()
    Image.effect_noise((800, 500), 60).save(buffer, "PNG")
    png = buffer.getvalue()
    source = "https://example.com/location"
    assert shanghai_photos.store_photos([(123, png, source, "地点照片")]) == 1
    assert shanghai_photos.get_photo(123) == (png, "image/png")
    assert shanghai_photos.get_photo_index() == {123: {"source_url": source, "credit": "地点照片"}}
    with pytest.raises(ValueError):
        shanghai_photos.store_photos([(456, b"<html>", source, "无效照片")])
    assert shanghai_photos.get_photo(456) is None
