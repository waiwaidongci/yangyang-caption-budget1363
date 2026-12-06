"""Import rework history, record late completions and schedule the one slot."""
import hashlib
import json
from uuid import uuid4

from src.cache import write_allowed
from src.database import pool
from src.domain.scheduling import CostModel, Reel, plan_decision
from src.domain.survival import KaplanMeier, records_from_orders
from src.errors import Problem
from src.models import audit, scheduling as store
from src.schemas.scheduling import ConfirmInput, PlanInput, default_as_of


def _token(plan: dict) -> str:
    payload = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _ensure_plan(plan_input, actor_id, as_of):
    """Fit and price a plan, then persist both the recommendation and the slot row."""
    with pool.connection() as conn:
        orders = store.list_orders(conn, as_of=as_of, limit=2000)
        if not orders:
            raise Problem(422, "no_rework_history", "Import rework orders before planning.")
        slot = store.ensure_slot(conn, uuid4(), plan_input.slot_start)
        if slot is None:
            slot = store.slot_by_start(conn, plan_input.slot_start)
        if slot is None:
            raise Problem(500, "slot_missing", "The pressing slot could not be opened.")
        confirmed = slot["reel_label"] if slot["state"] == "confirmed" else None
        costs = CostModel(
            empty_slot_cost=plan_input.costs.empty_slot_cost,
            a_rebroadcast_cost=plan_input.costs.a_rebroadcast_cost,
            night_shift_saving=plan_input.costs.night_shift_saving,
        )
        try:
            result = plan_decision(
                orders=orders, as_of=as_of, slot_start=plan_input.slot_start,
                reel_a=Reel(plan_input.reel_a.label, plan_input.reel_a.order_no, plan_input.reel_a.opened_at),
                reel_b=Reel(plan_input.reel_b.label, plan_input.reel_b.order_no, plan_input.reel_b.opened_at),
                costs=costs, confirmed_reel=confirmed,
            )
        except ValueError as error:
            raise Problem(422, "plan_not_possible", str(error)) from None
        result["slot_id"] = str(slot["id"])
        if confirmed is None:
            store.save_plan(conn, slot["id"], result)
        audit.record(conn, actor_id, "slot.planned", slot["id"], {
            "pick": result["pick"], "probability": result["probability"]["conditional_before_slot"],
            "as_of": result["as_of"],
        })
    return result


def plan(data: PlanInput, actor_id):
    as_of = data.as_of or default_as_of()
    if data.slot_start <= as_of:
        raise Problem(422, "slot_in_past", "The pressing slot must start after the plan cut-off.")
    result = _ensure_plan(data, actor_id, as_of)
    result["confirm_token"] = _token(result)
    return result


def bulk_import(data, actor_id):
    inserted = 0
    existing = 0
    items = []
    with pool.connection() as conn:
        for order in data.orders:
            row = store.insert_order(conn, {
                "id": uuid4(), "order_no": order.order_no, "label": order.label,
                "opened_at": order.opened_at, "completed_at": order.completed_at,
                "actual_hours": order.actual_hours, "late_recorded": False,
            }, actor_id)
            if row is None:
                existing += 1
                row = store.order_by_no(conn, order.order_no)
            else:
                inserted += 1
            items.append(row)
        audit.record(conn, actor_id, "rework.imported", "rework_orders", {
            "inserted": inserted, "existing": existing,
        })
    return {"inserted": inserted, "existing": existing, "orders": items}


def record_completion(order_no, data, actor_id):
    """Store a completion and re-estimate at its real work hours.

    A late record overwrites the earlier completion values, so the next fit
    counts those actual hours as an event instead of the censored observation
    that stood in for it.  The estimate before and after is returned so the
    scheduler can see the change.
    """
    as_of = data.as_of or default_as_of()
    if data.completed_at > as_of:
        raise Problem(422, "completion_after_cutoff", "The completion is later than the cut-off.")
    with pool.connection() as conn:
        row = store.order_by_no(conn, order_no)
        if row is None:
            raise Problem(404, "order_missing", "Rework order was not found.")
        if data.completed_at < row["opened_at"]:
            raise Problem(422, "completion_before_open", "Completion cannot precede opening.")
        if data.actual_hours is None:
            actual = (data.completed_at - row["opened_at"]).total_seconds() / 3600.0
        else:
            actual = data.actual_hours
        before = store.list_orders(conn, as_of=as_of)
        saved = store.record_completion(
            conn, order_no, data.completed_at, actual, data.late_recorded,
        )
        after = store.list_orders(conn, as_of=as_of)
        audit.record(conn, actor_id, "rework.completed", row["id"], {
            "actual_hours": actual, "late_recorded": data.late_recorded,
        })
    try:
        earlier = KaplanMeier(records_from_orders(before, as_of))
        later = KaplanMeier(records_from_orders(after, as_of))
    except ValueError:
        comparison = None
    else:
        comparison = {
            "completed_events_before": earlier.events,
            "completed_events_after": later.events,
            "median_before_hours": earlier.median(),
            "median_after_hours": later.median(),
        }
    return {**saved, "refit": comparison, "as_of": as_of}


def list_orders(limit, offset, as_of):
    with pool.connection() as conn:
        return store.list_orders(conn, as_of=as_of, limit=limit, offset=offset)


def confirm(data: ConfirmInput, actor_id):
    """Book the one reel for the slot, tolerating concurrent confirmations.

    The booking row's primary key is the slot itself, so two schedulers
    confirming the same slot at once produce exactly one winner; the loser
    receives ``409`` with the winner's reel instead of a second booking.
    """
    if not write_allowed(f"confirm:{actor_id}", 30):
        raise Problem(429, "confirm_limited", "Confirmation quota reached.")
    with pool.connection() as conn:
        slot = store.slot_by_start(conn, data.slot_start)
        if slot is None:
            raise Problem(404, "slot_missing", "That pressing slot does not exist.")
        order_id = None
        if data.order_no is not None:
            match = store.order_by_no(conn, data.order_no)
            order_id = match["id"] if match else None
        booking, created = store.claim_booking(conn, slot["id"], data.reel, order_id, actor_id)
        if not created:
            if booking["reel_label"] != data.reel:
                audit.record(conn, actor_id, "slot.conflict", slot["id"], {
                    "requested": data.reel, "winner": booking["reel_label"],
                })
                raise Problem(409, "slot_taken", (
                    f"档期已确认给 {booking['reel_label']}，同一档期只排一片。"
                ))
            return {**booking, "idempotent": True}
        audit.record(conn, actor_id, "slot.confirmed", slot["id"], {"reel_label": data.reel})
    return {**booking, "idempotent": False}
