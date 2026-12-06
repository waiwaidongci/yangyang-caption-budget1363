"""Kaplan-Meier product-limit estimates for right-censored rework durations.

A finished rework order is an *event* at its actual work hours.  An order that
is still open is *censored* at the duration observed so far: all we know is
that it had not finished by then.  Dropping open orders biases the estimate
downward, so they stay in every risk set.

The schedule question is conditional.  Reel A has already waited ``w`` hours
and the pressing slot starts ``h`` hours from now.  The probability that A
delivers before the slot is therefore

    P(T <= w + h | T > w) = 1 - S(w + h) / S(w)

which is exactly why the already-waited time has to enter the prediction.
"""
from __future__ import annotations

import bisect
import math
from collections import defaultdict
from dataclasses import dataclass


Z_95 = 1.959963984540054


def _rounded(value: float) -> float:
    return round(float(value), 6)


@dataclass(frozen=True)
class SurvivalRecord:
    """One rework order expressed as a duration in hours."""

    duration_hours: float
    completed: bool

    def __post_init__(self) -> None:
        if not math.isfinite(self.duration_hours):
            raise ValueError("Rework durations must be finite.")
        if self.duration_hours < 0:
            raise ValueError("Rework durations must not be negative.")


@dataclass(frozen=True)
class ProbabilityEstimate:
    """Conditional probability that a pending rework finishes before a deadline."""

    probability: float
    ci_low: float
    ci_high: float
    unconditional: float
    survival_at_waited: float
    survival_at_deadline: float
    waited_hours: float
    horizon_hours: float
    deadline_hours: float
    events: int
    censored: int
    at_risk_at_waited: int
    at_risk_at_deadline: int
    max_observed_hours: float
    extrapolated: bool

    def as_dict(self) -> dict:
        return {
            "conditional_before_slot": _rounded(self.probability),
            "ci_low": _rounded(self.ci_low),
            "ci_high": _rounded(self.ci_high),
            "unconditional_before_slot": _rounded(self.unconditional),
            "survival_at_waited": _rounded(self.survival_at_waited),
            "survival_at_deadline": _rounded(self.survival_at_deadline),
            "already_waited_hours": _rounded(self.waited_hours),
            "hours_until_slot": _rounded(self.horizon_hours),
            "deadline_hours": _rounded(self.deadline_hours),
            "completed_events": self.events,
            "open_censored": self.censored,
            "at_risk_at_waited": self.at_risk_at_waited,
            "at_risk_at_deadline": self.at_risk_at_deadline,
            "max_observed_hours": _rounded(self.max_observed_hours),
            "beyond_observed_data": self.extrapolated,
        }


class KaplanMeier:
    """Step-function survival curve fitted to completed and censored orders."""

    def __init__(self, records):
        self.records = [
            record if isinstance(record, SurvivalRecord) else SurvivalRecord(**record)
            for record in records
        ]
        if not self.records:
            raise ValueError("At least one rework record is required.")
        self.events = sum(1 for record in self.records if record.completed)
        self.censored = len(self.records) - self.events
        if self.events == 0:
            raise ValueError("At least one rework order must have completed.")

        counts = defaultdict(lambda: [0, 0])  # [censored, events]
        self._durations = sorted(record.duration_hours for record in self.records)
        for record in self.records:
            counts[record.duration_hours][1 if record.completed else 0] += 1

        self._times = sorted(time for time, pair in counts.items() if pair[1] > 0)
        self._survival = []
        self._greenwood = []  # cumulative sum of d/(n*(n-d)), variance of log S
        survival = 1.0
        greenwood = 0.0
        for time in self._times:
            at_risk = len(self._durations) - bisect.bisect_left(self._durations, time)
            finished = counts[time][1]
            if at_risk > 0:
                survival *= max(0.0, 1.0 - finished / at_risk)
                if at_risk > finished:
                    greenwood += finished / (at_risk * (at_risk - finished))
            self._survival.append(survival)
            self._greenwood.append(greenwood)
        self.max_observed_hours = self._durations[-1]

    def _index(self, hours: float) -> int:
        return bisect.bisect_right(self._times, hours) - 1

    def survival(self, hours: float) -> float:
        index = self._index(hours)
        return self._survival[index] if index >= 0 else 1.0

    def _greenwood_at(self, hours: float) -> float:
        index = self._index(hours)
        return self._greenwood[index] if index >= 0 else 0.0

    def at_risk(self, hours: float) -> int:
        return len(self._durations) - bisect.bisect_left(self._durations, hours)

    def median(self) -> float | None:
        """Smallest observed time at which the fitted survival drops to 0.5."""
        for time, survival in zip(self._times, self._survival):
            if survival <= 0.5:
                return time
        return None

    def estimate(self, waited_hours: float, horizon_hours: float) -> ProbabilityEstimate:
        waited_hours = float(waited_hours)
        horizon_hours = float(horizon_hours)
        if not math.isfinite(waited_hours) or waited_hours < 0:
            raise ValueError("The already-waited time must be finite and non-negative.")
        if not math.isfinite(horizon_hours) or horizon_hours <= 0:
            raise ValueError("Hours until the slot must be finite and positive.")
        deadline = waited_hours + horizon_hours
        survival_waited = self.survival(waited_hours)
        survival_deadline = self.survival(deadline)

        if survival_waited <= 0:
            ratio = 0.0
        else:
            ratio = max(0.0, min(1.0, survival_deadline / survival_waited))
        probability = 1.0 - ratio

        # Greenwood variance of log R is the part of the cumulative variance
        # accrued between the wait and the deadline, i.e. the events the
        # prediction actually depends on.
        variance = max(0.0, self._greenwood_at(deadline) - self._greenwood_at(waited_hours))
        if ratio > 0:
            spread = Z_95 * math.sqrt(variance)
            low_probability = 1.0 - min(1.0, ratio * math.exp(spread))
            high_probability = 1.0 - ratio * math.exp(-spread)
        else:
            low_probability = 1.0
            high_probability = 1.0
        low_probability = min(1.0, max(0.0, low_probability))
        high_probability = min(1.0, max(probability, high_probability))

        return ProbabilityEstimate(
            probability=probability,
            ci_low=min(low_probability, probability),
            ci_high=high_probability,
            unconditional=1.0 - survival_deadline,
            survival_at_waited=survival_waited,
            survival_at_deadline=survival_deadline,
            waited_hours=waited_hours,
            horizon_hours=horizon_hours,
            deadline_hours=deadline,
            events=self.events,
            censored=self.censored,
            at_risk_at_waited=self.at_risk(waited_hours),
            at_risk_at_deadline=self.at_risk(deadline),
            max_observed_hours=self.max_observed_hours,
            extrapolated=deadline > self.max_observed_hours,
        )


def records_from_orders(orders, as_of, exclude_order_nos=()) -> list[SurvivalRecord]:
    """Convert order rows into durations, using the observed time when open.

    An order whose completion record exists is an event at its *actual work
    hours* (``actual_hours`` when supplied, otherwise ``completed_at -
    opened_at``).  That holds even when the completion record only arrived
    after the plan cut-off: once the real hours are known the fit uses them,
    so a late record re-estimates the order rather than leaving it censored at
    its old observed time.  An order with no completion record is censored at
    ``as_of - opened_at``.

    Orders that had not opened by the cut-off are not part of the risk set yet.
    """
    excluded = set(exclude_order_nos)
    records = []
    for order in orders:
        identifier = order.get("order_no") or order.get("id")
        if identifier in excluded:
            continue
        opened_at = order["opened_at"]
        if opened_at > as_of:
            continue
        completed_at = order.get("completed_at")
        if completed_at is not None:
            actual = order.get("actual_hours")
            if actual is not None:
                duration = float(actual)
            else:
                duration = (completed_at - opened_at).total_seconds() / 3600.0
            if duration < 0:
                raise ValueError(f"Order {identifier} completed before it opened.")
            records.append(SurvivalRecord(duration, True))
        else:
            observed = (as_of - opened_at).total_seconds() / 3600.0
            records.append(SurvivalRecord(float(observed), False))
    if not records:
        raise ValueError("At least one rework order is required to fit the estimate.")
    return records
