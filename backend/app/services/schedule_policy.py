"""Time estimates shared with the selection page."""

import json
from pathlib import Path

POLICY = json.loads((Path(__file__).resolve().parents[1] / "data" / "schedule_policy.json").read_text(encoding="utf-8"))
TRANSFER = POLICY["transfer"]


def visit_minutes(category):
    return POLICY["duration"].get(category, POLICY["duration"]["景点"])
