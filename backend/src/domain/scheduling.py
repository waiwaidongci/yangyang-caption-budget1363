"""Choose one reel for the single remaining pressing slot.

Two reels compete for one slot:

* reel A is still in rework.  Leaving the slot for A keeps the premiere
  possible, but if A is late the slot sits empty and A has to move to a later
  broadcast.
* reel B has already been submitted.  Pressing B now avoids one night shift, at
  the price of moving A's broadcast.

The decision is expressed as expected cost, measured on a common baseline so
the two branches can be compared directly:

* hold for A: ``(1 - p) * (empty_slot_cost + a_rebroadcast_cost)``
* press B now: ``a_rebroadcast_cost - night_shift_saving``

where ``p`` is the conditional probability that A finishes before the slot,
given how long A has already waited (see :mod:`src.domain.survival`).
"""
from __future__ import annotations

from dataclasses import dataclass

from src.domain.survival import KaplanMeier, records_from_orders


@dataclass(frozen=True)
class CostModel:
    empty_slot_cost: float = 12_000.0
    a_rebroadcast_cost: float = 8_000.0
    night_shift_saving: float = 5_000.0

    def __post_init__(self) -> None:
        if self.empty_slot_cost < 0:
            raise ValueError("The empty-slot cost must not be negative.")
        if self.a_rebroadcast_cost < 0:
            raise ValueError("The rebroadcast cost must not be negative.")
        if self.night_shift_saving < 0:
            raise ValueError("The night-shift saving must not be negative.")


@dataclass(frozen=True)
class Reel:
    label: str
    order_no: str | None = None
    opened_at: object | None = None


def _hours_between(later, earlier) -> float:
    return (later - earlier).total_seconds() / 3600.0


def _already_delivered(reel_a, reel_b, as_of, slot_start, costs, confirmed_reel):
    """A slice where A has already delivered; A should take the slot."""
    result = {
        "slot_start": slot_start.isoformat(),
        "as_of": as_of.isoformat(),
        "pick": {"reel": reel_a.label, "label": "A", "locked": False},
        "probability": {"conditional_before_slot": 1.0, "delivered": True},
        "costs": {
            "empty_slot_cost": costs.empty_slot_cost,
            "a_rebroadcast_cost": costs.a_rebroadcast_cost,
            "night_shift_saving": costs.night_shift_saving,
            "hold_for_a_if_late": 0.0,
            "press_b_now": max(0.0, costs.a_rebroadcast_cost - costs.night_shift_saving),
            "expected_hold_for_a": 0.0,
            "expected_press_b": max(0.0, costs.a_rebroadcast_cost - costs.night_shift_saving),
            "difference_hold_minus_press": -max(0.0, costs.a_rebroadcast_cost - costs.night_shift_saving),
            "break_even_probability": 1.0,
        },
        "reel_a": {"label": reel_a.label, "order_no": reel_a.order_no},
        "reel_b": {"label": reel_b.label, "order_no": reel_b.order_no},
        "reason": (
            "甲片已完成、已可开机，排甲片零风险；排乙片则会白改甲片播期"
            f"（{costs.a_rebroadcast_cost:.0f}，仅省夜班 {costs.night_shift_saving:.0f}）。"
        ),
    }
    if confirmed_reel is not None:
        result["pick"] = {"reel": confirmed_reel, "label": "A" if confirmed_reel == reel_a.label else "B",
                          "locked": True}
        result["reason"] = f"档期已确认给{confirmed_reel}，照排不改。"
    return result


def plan_decision(orders, as_of, slot_start, reel_a: Reel, reel_b: Reel,
                  costs: CostModel, confirmed_reel: str | None = None) -> dict:
    """Return the slot decision, its expected cost and the fit diagnostics.

    ``confirmed_reel`` locks the answer: an already-confirmed slot is scheduled
    as-is (已确认的档期照排) instead of being re-optimised.
    """
    if slot_start <= as_of:
        raise ValueError("The pressing slot must start after the plan cut-off.")

    reference = next((order for order in orders if order.get("order_no") == reel_a.order_no), None) \
        if reel_a.order_no else None
    if reference is not None and reference.get("completed_at") is not None:
        return _already_delivered(reel_a, reel_b, as_of, slot_start, costs, confirmed_reel)

    # Every order at or before the cut-off enters the fit; open ones stay in as
    # censored observations at their already-observed duration.  A's own open
    # record is censored exactly at its waited time, so it drops out of the risk
    # sets for the (waited, deadline] interval that the conditional ratio uses;
    # including it changes nothing numerically and keeps the fit faithful to the
    # whole rework history.
    curve = KaplanMeier(records_from_orders(orders, as_of))

    if reel_a.opened_at is None:
        if reference is None:
            raise ValueError("Reel A must reference a rework order or give its opening time.")
        reel_a = Reel(reel_a.label, reel_a.order_no, reference["opened_at"])
    if reel_a.opened_at > as_of:
        raise ValueError("Reel A has not entered rework by the plan cut-off.")

    waited = _hours_between(as_of, reel_a.opened_at)
    horizon = _hours_between(slot_start, as_of)
    estimate = curve.estimate(waited, horizon)
    probability = estimate.probability

    hold_cost = costs.empty_slot_cost + costs.a_rebroadcast_cost
    press_b_cost = max(0.0, costs.a_rebroadcast_cost - costs.night_shift_saving)
    expected_hold = (1.0 - probability) * hold_cost
    difference = expected_hold - press_b_cost
    if hold_cost > 0:
        break_even = 1.0 - press_b_cost / hold_cost
    else:
        break_even = 0.0
    break_even = min(1.0, max(0.0, break_even))

    # Ties go to B: a confirmed slot beats a probabilistic one at equal cost.
    choice_a = expected_hold < press_b_cost
    pick_label = "A" if choice_a else "B"
    pick_reel = reel_a.label if choice_a else reel_b.label

    if choice_a:
        reason = (
            f"甲片已等 {waited:.1f} 小时，开机前交稿概率 {probability:.1%}"
            f"（95% 区间 {estimate.ci_low:.1%}–{estimate.ci_high:.1%}）。"
            f"等甲片的期望代价 {expected_hold:.0f}，低于排乙片的代价 {press_b_cost:.0f}"
            f"（甲片改播期 {costs.a_rebroadcast_cost:.0f} 省夜班 {costs.night_shift_saving:.0f}）；"
            f"代价是放弃省夜班。若甲片迟交，空档 {costs.empty_slot_cost:.0f} 加改播 "
            f"{costs.a_rebroadcast_cost:.0f}，合计 {hold_cost:.0f}。"
        )
    else:
        reason = (
            f"甲片已等 {waited:.1f} 小时，开机前交稿概率仅 {probability:.1%}"
            f"（95% 区间 {estimate.ci_low:.1%}–{estimate.ci_high:.1%}）。"
            f"等甲片的期望代价 {expected_hold:.0f} 已含空档风险"
            f"（迟交时空档 {costs.empty_slot_cost:.0f} 加改播 {costs.a_rebroadcast_cost:.0f}）；"
            f"排乙片只要 {press_b_cost:.0f}"
            f"（甲片改播期 {costs.a_rebroadcast_cost:.0f}，省夜班 {costs.night_shift_saving:.0f}）。"
            f"故排乙片用上档期，代价是甲片首播延后、放弃等甲片的机会。"
        )

    result = {
        "slot_start": slot_start.isoformat(),
        "as_of": as_of.isoformat(),
        "pick": {
            "reel": pick_reel,
            "label": pick_label,
            "locked": False,
        },
        "probability": estimate.as_dict(),
        "reel_a": {"label": reel_a.label, "order_no": reel_a.order_no, "waited_hours": round(waited, 6)},
        "reel_b": {"label": reel_b.label, "order_no": reel_b.order_no},
        "costs": {
            "empty_slot_cost": costs.empty_slot_cost,
            "a_rebroadcast_cost": costs.a_rebroadcast_cost,
            "night_shift_saving": costs.night_shift_saving,
            "hold_for_a_if_late": hold_cost,
            "press_b_now": press_b_cost,
            "expected_hold_for_a": round(expected_hold, 6),
            "expected_press_b": round(press_b_cost, 6),
            "difference_hold_minus_press": round(difference, 6),
            "break_even_probability": round(break_even, 6),
        },
        "reason": reason,
    }

    if confirmed_reel is not None:
        if confirmed_reel == reel_a.label:
            kept = "A"
        elif confirmed_reel == reel_b.label:
            kept = "B"
        else:
            kept = "locked"
        result["pick"] = {"reel": confirmed_reel, "label": kept, "locked": True}
        result["reason"] = (
            f"档期已确认给{confirmed_reel}，照排不改。"
            f"本次复算仅用于记录：甲片开机前交稿概率 {probability:.1%}，"
            f"等甲片的期望代价 {expected_hold:.0f}，排乙片的代价 {press_b_cost:.0f}。"
        )
    return result
