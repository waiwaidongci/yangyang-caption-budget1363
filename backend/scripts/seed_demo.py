"""Create the three local accounts and deterministic demo data once."""
import json
from datetime import datetime

from src.config import settings
from src.database import pool
from src.domain.contract import SAMPLE_FILE
from src.domain.fixture import sample_rows
from src.domain.scheduling_fixture import rework_orders
from src.enums import Role
from src.models import datasets, scheduling, users
from src.schemas.datasets import DatasetInput
from src.security import password_digest
from src.services.datasets import prepare


def seed():
    if len(settings.demo_password) < 12:
        raise RuntimeError("Set DEMO_PASSWORD before seeding.")
    rows, checksum = prepare(DatasetInput(name=SAMPLE_FILE, rows=sample_rows()))
    with pool.connection() as conn:
        for role in Role:
            if users.by_username(conn, role.value) is None:
                users.insert(conn, role.value, role.value, password_digest(settings.demo_password))
        datasets.insert(conn, SAMPLE_FILE, checksum, rows, None)
        known = {row["order_no"] for row in scheduling.list_orders(conn, limit=2000)}
        for order in rework_orders():
            if order["order_no"] in known:
                continue
            scheduling.insert_order(conn, {
                "id": None, "order_no": order["order_no"], "label": order["label"],
                "opened_at": datetime.fromisoformat(order["opened_at"]),
                "completed_at": datetime.fromisoformat(order["completed_at"]) if order["completed_at"] else None,
                "actual_hours": order["actual_hours"], "late_recorded": False,
            }, None)
        return conn.execute(
            "SELECT (SELECT count(*) FROM users) AS users,"
            " (SELECT count(*) FROM datasets) AS datasets,"
            " (SELECT count(*) FROM rework_orders) AS rework_orders"
        ).fetchone()


if __name__ == "__main__":
    pool.open(wait=True)
    try:
        print(json.dumps(seed()))
    finally:
        pool.close()
