"""Tests for the pressing-slot decision and survival estimate."""
from datetime import datetime, timedelta

import pytest

from src.domain.scheduling import CostModel, Reel, plan_decision
from src.domain.scheduling_fixture import CUTOFF, SLOT_START, rework_orders
from src.domain.survival import KaplanMeier, SurvivalRecord, records_from_orders


def parse(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def orders_as_rows():
    rows = []
    for order in rework_orders():
        rows.append({**order, "opened_at": parse(order["opened_at"]), "completed_at": parse(order["completed_at"])})
    return rows


def test_open_orders_are_censored_not_dropped():
    rows = orders_as_rows()
    records = records_from_orders(rows, CUTOFF)
    km = KaplanMeier(records)
    assert km.censored >= 10
    assert km.events >= 60
    # Every censored duration must be zero-or-more and appear in the risk set.
    assert all(record.duration_hours >= 0 for record in records)
    assert km.at_risk(0) == len(records)


def test_km_hand_checked_example():
    km = KaplanMeier([
        SurvivalRecord(10, True),
        SurvivalRecord(20, False),
        SurvivalRecord(30, True),
    ])
    # S(10) = 2/3, S(20) = 2/3 (censored only), S(30) = 0 (last at-risk event).
    assert km.survival(10) == pytest.approx(2 / 3)
    assert km.survival(20) == pytest.approx(2 / 3)
    assert km.survival(30) == pytest.approx(0.0)


def test_conditional_probability_uses_already_waited_time():
    km = KaplanMeier([SurvivalRecord(d, True) for d in (5, 10, 15, 20, 25, 30, 35, 40)])
    early = km.estimate(waited_hours=2, horizon_hours=10)
    late = km.estimate(waited_hours=25, horizon_hours=10)
    # The estimate is the conditional ratio, not the unconditional curve:
    # 1 - S(w+h)/S(w).  A longer wait therefore changes the answer.
    assert early.probability == pytest.approx(1 - km.survival(12) / km.survival(2), abs=1e-9)
    assert late.probability == pytest.approx(1 - km.survival(35) / km.survival(25), abs=1e-9)
    assert early.probability != pytest.approx(late.probability, abs=1e-6)
    assert 0.0 <= late.ci_low <= late.probability <= late.ci_high <= 1.0
    # Conditioning on survival past the wait removes the already-elapsed risk.
    assert early.probability >= early.unconditional - 1e-9


def test_delivered_reel_a_wins_outright():
    rows = orders_as_rows()
    target = next(row for row in rows if row["order_no"] == "RW-A-77")
    target["completed_at"] = CUTOFF + timedelta(hours=1)
    target["actual_hours"] = 6.0
    result = plan_decision(
        orders=rows, as_of=CUTOFF, slot_start=SLOT_START,
        reel_a=Reel("甲片", "RW-A-77"), reel_b=Reel("乙片", "RW-B-12"), costs=CostModel(),
    )
    assert result["pick"]["label"] == "A"
    assert result["probability"]["delivered"] is True


def test_late_completion_refits_order_at_actual_hours():
    as_of = CUTOFF
    rows = orders_as_rows()
    target = next(row for row in rows if row["order_no"] == "RW-A-77")
    # A's completion is only recorded after the cut-off; the fit should treat
    # it as an event at the actual hours, not as a censor point.
    target["completed_at"] = as_of + timedelta(hours=1)
    target["actual_hours"] = 22.0
    reworked = records_from_orders(rows, as_of)
    km = KaplanMeier(reworked)
    open_before = KaplanMeier(records_from_orders(
        [row for row in orders_as_rows()], as_of))
    assert km.events >= open_before.events
    matches = [record for record in reworked if record.duration_hours == 22.0 and record.completed]
    assert matches


def test_plan_picks_b_when_probability_is_low_and_explains_cost():
    result = plan_decision(
        orders=orders_as_rows(), as_of=CUTOFF, slot_start=SLOT_START,
        reel_a=Reel("甲片", "RW-A-77"), reel_b=Reel("乙片", "RW-B-12"),
        costs=CostModel(),
    )
    probability = result["probability"]["conditional_before_slot"]
    assert probability < 0.5
    assert result["pick"]["label"] == "B"
    assert result["costs"]["break_even_probability"] > probability
    assert "乙片" in result["reason"] and "28151" not in result["reason"]
    assert "空档" in result["reason"]


def test_plan_picks_a_when_holding_is_cheaper():
    result = plan_decision(
        orders=orders_as_rows(), as_of=CUTOFF, slot_start=SLOT_START,
        reel_a=Reel("甲片", "RW-A-77"), reel_b=Reel("乙片", "RW-B-12"),
        costs=CostModel(empty_slot_cost=0, a_rebroadcast_cost=100, night_shift_saving=0),
    )
    assert result["pick"]["label"] == "A"
    assert "甲片" in result["reason"]


def test_confirmed_slot_is_scheduled_as_is():
    result = plan_decision(
        orders=orders_as_rows(), as_of=CUTOFF, slot_start=SLOT_START,
        reel_a=Reel("甲片", "RW-A-77"), reel_b=Reel("乙片", "RW-B-12"),
        costs=CostModel(), confirmed_reel="乙片",
    )
    assert result["pick"]["locked"] is True
    assert result["pick"]["reel"] == "乙片"


def test_booking_is_one_row_per_slot():
    # The race-safety contract: the booking primary key is the slot id, so a
    # second confirmation cannot insert a second reel for the same slot.
    from src.models import scheduling as store
    import inspect

    sql = inspect.getsource(store.claim_booking)
    assert "ON CONFLICT(slot_id) DO NOTHING" in sql
    assert "slot_bookings" in sql
