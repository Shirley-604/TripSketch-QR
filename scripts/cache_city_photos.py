"""Preload the same SQLite photo cache used by the card and itinerary views."""
import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models.schemas import RecommendationRequest
from app.services.card_photos import find_photo, remember_photos
from app.services.discovery import amap_places, merge_places


async def preload(cities, limit):
    for city in cities:
        request = RecommendationRequest(city=city, category="景点", limit=limit)
        cards, _ = await amap_places(request)
        cards = merge_places(cards, [], limit)
        if city.rstrip("市") == "北京" and not any(card["name"] == "北京环球影城" for card in cards):
            cards.append({"name": "北京环球影城"})
        remember_photos(city, cards)
        count = 0
        for card in cards:
            photo, _ = await find_photo(city, card["name"])
            count += int(bool(photo))
        print(f"{city} 实景图已缓存 {count}/{len(cards)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cities", nargs="*", default=["北京", "杭州", "成都", "西安", "广州"])
    parser.add_argument("--limit", type=int, choices=range(1, 13), default=6)
    args = parser.parse_args()
    try:
        asyncio.run(preload(args.cities, args.limit))
    except ValueError as exc:
        sys.exit(str(exc))
