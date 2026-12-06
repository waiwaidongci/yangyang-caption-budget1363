"""Deterministic rework history and the two reels for the scheduling demo.

The generator mirrors the operational story: most rework orders close within
a day or two, a tail runs long, and several orders are still open at the cut-off
(the press room does not stop while the estimate is being made).
"""
from datetime import datetime, timedelta, timezone

import numpy as np

from src.domain.survival import records_from_orders


CUTOFF = datetime(2026, 12, 6, 21, 0, tzinfo=timezone.utc)
SLOT_START = CUTOFF + timedelta(hours=14)
REEL_A = {"label": "甲片", "order_no": "RW-A-77"}
REEL_B = {"label": "乙片", "order_no": "RW-B-12"}


def _iso(value):
    return value.astimezone(timezone.utc).isoformat()


def rework_orders():
    rng = np.random.default_rng(2611)
    orders = []
    used = {"RW-A-77", "RW-B-12"}
    index = 0
    while len(orders) < 96:
        index += 1
        if f"RW-{index:03d}" in used:
            continue
        i = index
        opened = CUTOFF - timedelta(hours=float(rng.uniform(2, 120)))
        hours = float(rng.weibull(1.8) * 38.0)
        if hours <= 72 and i % 9 != 4:
            completed = opened + timedelta(hours=hours)
            orders.append({
                "order_no": f"RW-{i:03d}", "label": f"纪录片-{i:02d}",
                "opened_at": _iso(opened), "completed_at": _iso(completed),
                "actual_hours": round(hours, 3),
            })
        else:
            orders.append({
                "order_no": f"RW-{i:03d}", "label": f"纪录片-{i:02d}",
                "opened_at": _iso(opened), "completed_at": None, "actual_hours": None,
            })
    orders.append({
        "order_no": "RW-B-12", "label": "乙片", "opened_at": _iso(CUTOFF - timedelta(hours=52)),
        "completed_at": _iso(CUTOFF - timedelta(hours=7)), "actual_hours": 45.0,
    })
    orders.append({
        "order_no": "RW-A-77", "label": "甲片", "opened_at": _iso(CUTOFF - timedelta(hours=18)),
        "completed_at": None, "actual_hours": None,
    })
    return orders


def as_records(as_of):
    """Parse the demo rows into the same shape PostgreSQL returns."""
    def parse(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None

    rows = [
        {**order, "opened_at": parse(order["opened_at"]), "completed_at": parse(order["completed_at"])}
        for order in rework_orders()
    ]
    return records_from_orders(rows, as_of)


def plan_input():
    return {
        "slot_start": _iso(SLOT_START),
        "as_of": _iso(CUTOFF),
        "reel_a": {"label": "甲片", "order_no": "RW-A-77"},
        "reel_b": {"label": "乙片", "order_no": "RW-B-12"},
    }
