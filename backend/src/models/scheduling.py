"""Read and write the rework orders and pressing slot in PostgreSQL."""
from uuid import uuid4

from psycopg.types.json import Jsonb

ORDER_COLUMNS = (
    "id, order_no, label, opened_at, completed_at, actual_hours, late_recorded, created_at"
)


def insert_order(conn, order, actor_id):
    return conn.execute(
        f"""INSERT INTO rework_orders(id,order_no,label,opened_at,completed_at,actual_hours,late_recorded,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(order_no) DO NOTHING RETURNING {ORDER_COLUMNS}""",
        (order["id"] or uuid4(), order["order_no"], order["label"], order["opened_at"],
         order["completed_at"], order["actual_hours"], order["late_recorded"], actor_id),
    ).fetchone()


def order_by_no(conn, order_no):
    return conn.execute(
        f"SELECT {ORDER_COLUMNS} FROM rework_orders WHERE order_no=%s", (order_no,),
    ).fetchone()


def list_orders(conn, as_of=None, limit=500, offset=0):
    if as_of is None:
        return conn.execute(
            f"SELECT {ORDER_COLUMNS} FROM rework_orders ORDER BY opened_at,order_no LIMIT %s OFFSET %s",
            (limit, offset),
        ).fetchall()
    return conn.execute(
        f"SELECT {ORDER_COLUMNS} FROM rework_orders WHERE opened_at<=%s "
        "ORDER BY opened_at,order_no LIMIT %s OFFSET %s", (as_of, limit, offset),
    ).fetchall()


def record_completion(conn, order_no, completed_at, actual_hours, late_recorded):
    """Save a completion, re-estimating late records at their real work hours.

    A normal completion keeps the first timestamp and hours.  A completion
    flagged ``late_recorded`` overwrites both, so an order re-estimated after a
    late record is fitted at its real work hours rather than the censored
    observation it replaced.
    """
    return conn.execute(
        """UPDATE rework_orders SET
            completed_at = CASE WHEN completed_at IS NULL OR %s THEN %s ELSE completed_at END,
            actual_hours = CASE WHEN completed_at IS NULL OR late_recorded OR %s THEN %s ELSE actual_hours END,
            late_recorded = late_recorded OR %s
        WHERE order_no=%s
        RETURNING id, order_no, completed_at, actual_hours, late_recorded""",
        (late_recorded, completed_at, late_recorded, actual_hours, late_recorded, order_no),
    ).fetchone()


def ensure_slot(conn, slot_id, starts_at):
    return conn.execute(
        """INSERT INTO pressing_slots(id,starts_at) VALUES (%s,%s)
        ON CONFLICT(starts_at) DO NOTHING RETURNING id, starts_at, state,
        reel_label, plan, confirmed_at""", (slot_id, starts_at),
    ).fetchone()


def slot_by_start(conn, starts_at):
    return conn.execute(
        "SELECT id, starts_at, state, reel_label, plan, confirmed_at FROM pressing_slots WHERE starts_at=%s",
        (starts_at,),
    ).fetchone()


def slot_by_id(conn, slot_id):
    return conn.execute(
        "SELECT id, starts_at, state, reel_label, plan, confirmed_at FROM pressing_slots WHERE id=%s",
        (slot_id,),
    ).fetchone()


def slot_any(conn):
    return conn.execute(
        "SELECT id, starts_at, state, reel_label, plan, confirmed_at FROM pressing_slots ORDER BY starts_at LIMIT 1"
    ).fetchone()


def save_plan(conn, slot_id, plan):
    """Persist a recommendation without touching an already-confirmed slot."""
    return conn.execute(
        "UPDATE pressing_slots SET plan=%s WHERE id=%s AND state='open' RETURNING id", (Jsonb(plan), slot_id),
    ).fetchone()


def claim_booking(conn, slot_id, reel_label, order_id, actor_id):
    """Insert the single booking row for a slot in one atomic statement.

    ``slot_bookings.slot_id`` is the primary key, so concurrent confirmations
    for the same slot collide: exactly one INSERT succeeds and the loser's
    ``ON CONFLICT DO NOTHING`` returns no row.  The slot row is flipped to
    ``confirmed`` in the same statement, so a crash can never leave a booked
    slot looking open.

    Returns ``(booking, created)``; ``created`` is ``False`` for the loser,
    whose caller reports the winner instead of booking a second reel.
    """
    inserted = conn.execute(
        """WITH booked AS (
            INSERT INTO slot_bookings(slot_id,reel_label,order_id,confirmed_by)
            VALUES (%s,%s,%s,%s) ON CONFLICT(slot_id) DO NOTHING
            RETURNING slot_id, reel_label, order_id, confirmed_by, confirmed_at
        )
        UPDATE pressing_slots SET state='confirmed', reel_label=booked.reel_label,
            confirmed_at=booked.confirmed_at
        FROM booked WHERE pressing_slots.id=booked.slot_id AND pressing_slots.state='open'
        RETURNING booked.slot_id, booked.reel_label, booked.order_id,
            booked.confirmed_by, booked.confirmed_at""",
        (slot_id, reel_label, order_id, actor_id),
    ).fetchone()
    if inserted:
        return inserted, True
    return conn.execute(
        """SELECT slot_id, reel_label, order_id, confirmed_by, confirmed_at
        FROM slot_bookings WHERE slot_id=%s""", (slot_id,),
    ).fetchone(), False
