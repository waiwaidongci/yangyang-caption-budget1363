"""Print the pressing-slot decision for the demo rework batch.

Run from ``backend/``:

    python -m scripts.schedule_demo

The output is what the scheduler sees: the pick, the on-time probability, the
expected cost of each option, and the reason.  Add ``--waited`` to vary how
long reel A has already been in rework.
"""
import argparse
import json
from datetime import datetime, timedelta

from src.domain.scheduling import CostModel, Reel, plan_decision
from src.domain.scheduling_fixture import CUTOFF, SLOT_START, rework_orders


def _parse(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def main(waited_hours=None):
    rows = []
    for order in rework_orders():
        rows.append({
            **order,
            "opened_at": _parse(order["opened_at"]),
            "completed_at": _parse(order["completed_at"]),
        })
    if waited_hours is not None:
        reel_a = next(row for row in rows if row["order_no"] == "RW-A-77")
        reel_a["opened_at"] = CUTOFF - timedelta(hours=waited_hours)
    result = plan_decision(
        orders=rows, as_of=CUTOFF, slot_start=SLOT_START,
        reel_a=Reel("甲片", "RW-A-77"), reel_b=Reel("乙片", "RW-B-12"),
        costs=CostModel(),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--waited", type=float, default=None, help="hours reel A has already waited")
    main(parser.parse_args().waited)
