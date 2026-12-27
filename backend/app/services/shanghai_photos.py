"""Local image cache for the Shanghai recommendation cards."""

from io import BytesIO
from PIL import Image, ImageStat, ImageOps

from .recommendation_store import get_recommendation_store


def _init_table(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shanghai_card_photos (
            place_id INTEGER PRIMARY KEY,
            content BLOB NOT NULL,
            media_type TEXT NOT NULL,
            source_url TEXT NOT NULL,
            credit TEXT NOT NULL
        )
    """)


def _image_type(content: bytes) -> str:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("不支持的图片格式")


def photo_score(content: bytes, *, min_side: int = 400) -> float:
    """Reject placeholders and prefer detailed landscape shots for the card frame."""
    if len(content) < 15000:
        return 0
    try:
        with Image.open(BytesIO(content)) as raw:
            if raw.width * raw.height > 24000000 or min(raw.size) < min_side:
                return 0
            image = ImageOps.exif_transpose(raw)
            w, h = image.size
            image.thumbnail((96, 96))
            stats = ImageStat.Stat(image.convert("L"))
            if stats.mean[0] < 15 or stats.stddev[0] < 5:
                return 0
            return min(w, h * 16 / 9, 1600) / (1 + abs(w / h - 16 / 9))
    except (OSError, ValueError, Image.DecompressionBombError):
        return 0


def store_photos(photos: list[tuple[int, bytes, str, str]]) -> int:
    records = []
    for place_id, content, url, credit in photos:
        media_type = _image_type(content)
        if photo_score(content):
            records.append((place_id, content, media_type, url, credit))
    with get_recommendation_store().get_connection() as conn, conn:
        _init_table(conn)
        conn.executemany("""
            INSERT INTO shanghai_card_photos (place_id, content, media_type, source_url, credit)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(place_id) DO UPDATE SET
                content = excluded.content, media_type = excluded.media_type,
                source_url = excluded.source_url, credit = excluded.credit
        """, records)
    return len(records)


def get_photo_index() -> dict:
    with get_recommendation_store().get_connection() as conn:
        _init_table(conn)
        return {
            row["place_id"]: {"source_url": row["source_url"], "credit": row["credit"]}
            for row in conn.execute("SELECT place_id, source_url, credit FROM shanghai_card_photos")
        }


def get_photo(place_id: int) -> tuple[bytes, str] | None:
    with get_recommendation_store().get_connection() as conn:
        _init_table(conn)
        row = conn.execute(
            "SELECT content, media_type FROM shanghai_card_photos WHERE place_id = ?", (place_id,)
        ).fetchone()
        return (row["content"], row["media_type"]) if row else None
