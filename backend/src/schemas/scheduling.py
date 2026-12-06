"""Request and response models for rework fitting and slot scheduling."""
from datetime import datetime, timezone
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ORDER_PATTERN = r"^[A-Za-z0-9._-]+$"


def local_now() -> datetime:
    return datetime.now(timezone.utc)


def require_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamps must include a UTC offset, for example 2026-12-07T06:00:00Z.")
    return value


class ReworkOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    order_no: str = Field(min_length=1, max_length=48, pattern=ORDER_PATTERN)
    label: str = Field(min_length=1, max_length=40)
    opened_at: datetime
    completed_at: datetime | None = None
    actual_hours: float | None = Field(default=None, ge=0, le=2000)

    @field_validator("opened_at", "completed_at")
    @classmethod
    def aware(cls, value):
        return require_aware(value) if value is not None else value

    @model_validator(mode="after")
    def ordered(self):
        if self.completed_at is not None and self.completed_at < self.opened_at:
            raise ValueError("A rework order cannot complete before it opens.")
        return self


class ReworkOrderItem(BaseModel):
    id: UUID
    order_no: str
    label: str
    opened_at: datetime
    completed_at: datetime | None
    actual_hours: float | None
    late_recorded: bool
    created_at: datetime


class ReworkOrdersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orders: list[ReworkOrderInput] = Field(min_length=1, max_length=2000)


class ReworkOrdersResult(BaseModel):
    inserted: int
    existing: int
    orders: list[ReworkOrderItem]


class CompletionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    completed_at: datetime
    actual_hours: float | None = Field(default=None, ge=0, le=2000)
    late_recorded: bool = False
    as_of: datetime | None = None

    @field_validator("completed_at", "as_of")
    @classmethod
    def aware(cls, value):
        return require_aware(value) if value is not None else value


class CompletionItem(BaseModel):
    id: UUID
    order_no: str
    completed_at: datetime
    actual_hours: float | None
    late_recorded: bool
    refit: dict | None
    as_of: datetime


class ReelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=40)
    order_no: str | None = Field(default=None, min_length=1, max_length=48, pattern=ORDER_PATTERN)
    opened_at: datetime | None = None

    @field_validator("opened_at")
    @classmethod
    def aware(cls, value):
        return require_aware(value) if value is not None else value


class CostInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    empty_slot_cost: float = Field(12_000.0, ge=0, le=1_000_000)
    a_rebroadcast_cost: float = Field(8_000.0, ge=0, le=1_000_000)
    night_shift_saving: float = Field(5_000.0, ge=0, le=1_000_000)


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot_start: datetime
    as_of: datetime | None = None
    reel_a: ReelSpec
    reel_b: ReelSpec
    costs: CostInput = CostInput()

    @field_validator("slot_start", "as_of")
    @classmethod
    def aware(cls, value):
        return require_aware(value) if value is not None else value


class SlotPlan(BaseModel):
    slot_id: UUID
    slot_start: datetime
    as_of: datetime
    pick: dict
    probability: dict
    costs: dict
    reel_a: dict
    reel_b: dict
    reason: str
    confirm_token: str


class SlotItem(BaseModel):
    id: UUID
    starts_at: datetime
    state: str
    reel_label: str | None
    plan: dict | None
    confirmed_at: datetime | None


class ConfirmInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot_start: datetime
    reel: str = Field(min_length=1, max_length=40)
    order_no: str | None = Field(default=None, min_length=1, max_length=48, pattern=ORDER_PATTERN)

    @field_validator("slot_start")
    @classmethod
    def aware(cls, value):
        return require_aware(value)


class BookingItem(BaseModel):
    slot_id: UUID
    reel_label: str
    order_id: UUID | None
    confirmed_by: UUID | None
    confirmed_at: datetime
    idempotent: bool


def default_as_of() -> datetime:
    """Cut-off rounded to the minute so repeated calls share a fit."""
    now = local_now()
    return now.replace(second=0, microsecond=0)
