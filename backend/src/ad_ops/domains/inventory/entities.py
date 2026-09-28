from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class SlotState(StrEnum):
    OPEN = "OPEN"
    RETIRED = "RETIRED"


class HoldState(StrEnum):
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"
    CONVERTED = "CONVERTED"


class ReservationState(StrEnum):
    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"


class BlockState(StrEnum):
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"


class ClaimType(StrEnum):
    HOLD = "HOLD"
    RESERVATION = "RESERVATION"
    BLOCK = "BLOCK"


@dataclass(frozen=True, slots=True)
class SlotView:
    id: UUID
    channel_id: UUID
    starts_at: datetime
    ends_at: datetime
    state: SlotState
    revision: int
    available: bool


@dataclass(frozen=True, slots=True)
class SlotCalendarView:
    id: UUID
    channel_id: UUID
    starts_at: datetime
    ends_at: datetime
    state: SlotState
    revision: int
    available: bool
    claim_type: ClaimType | None
    claim_id: UUID | None
    claim_expires_at: datetime | None
    block_reason: str | None


@dataclass(frozen=True, slots=True)
class IntervalAvailabilityView:
    channel_id: UUID
    starts_at: datetime
    ends_at: datetime
    status: str
    slots: tuple[SlotCalendarView, ...]


@dataclass(frozen=True, slots=True)
class HoldView:
    id: UUID
    slot_id: UUID
    holder_reference: UUID
    state: HoldState
    expires_at: datetime
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ReservationView:
    id: UUID
    slot_id: UUID
    hold_id: UUID
    holder_reference: UUID
    state: ReservationState
    created_at: datetime


@dataclass(frozen=True, slots=True)
class BlockView:
    id: UUID
    slot_id: UUID
    reason: str
    state: BlockState
    created_at: datetime
