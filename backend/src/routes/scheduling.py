"""Rework history, late completions and the single pressing slot."""
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.database import pool
from src.enums import Role
from src.errors import Problem
from src.models import scheduling as store
from src.principal import current_user, require
from src.schemas.scheduling import (
    BookingItem, CompletionInput, CompletionItem, ConfirmInput, PlanInput,
    ReworkOrderItem, ReworkOrdersInput, ReworkOrdersResult, SlotItem, SlotPlan,
)
from src.services import scheduling


router = APIRouter(prefix="/scheduling", tags=["Pressing schedule"])


@router.post("/rework-orders", response_model=ReworkOrdersResult, status_code=201)
def import_orders(data: ReworkOrdersInput, user=Depends(require(Role.ANALYST))):
    return scheduling.bulk_import(data, user["id"])


@router.get("/rework-orders", response_model=list[ReworkOrderItem])
def list_orders(
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
    offset: Annotated[int, Query(ge=0)] = 0,
    as_of: Annotated[str | None, Query()] = None,
    _user=Depends(current_user),
):
    cut = None
    if as_of is not None:
        try:
            cut = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        except ValueError:
            raise Problem(422, "invalid_cutoff", "as_of must be an ISO timestamp.") from None
        if cut.tzinfo is None:
            raise Problem(422, "invalid_cutoff", "as_of must include a UTC offset.") from None
    return scheduling.list_orders(limit, offset, cut)


@router.post("/rework-orders/{order_no}/completion", response_model=CompletionItem)
def complete(order_no: str, data: CompletionInput, user=Depends(require(Role.ANALYST))):
    return scheduling.record_completion(order_no, data, user["id"])


@router.post("/plan", response_model=SlotPlan)
def plan(data: PlanInput, user=Depends(require(Role.ANALYST))):
    return scheduling.plan(data, user["id"])


@router.post("/confirm", response_model=BookingItem)
def confirm(data: ConfirmInput, user=Depends(require(Role.REVIEWER))):
    return scheduling.confirm(data, user["id"])


@router.get("/slots/{slot_id}", response_model=SlotItem)
def slot(slot_id: UUID, _user=Depends(current_user)):
    with pool.connection() as conn:
        row = store.slot_by_id(conn, slot_id)
    if row is None:
        raise Problem(404, "slot_missing", "That pressing slot does not exist.")
    return row
