from dataclasses import dataclass
from datetime import datetime, time
from enum import StrEnum
from uuid import UUID


class IntentCategory(StrEnum):
    GENERAL = "GENERAL"
    GREETING = "GREETING"
    COMPLEX = "COMPLEX"


@dataclass(frozen=True, slots=True)
class WorkingHours:
    """Local weekly schedule. ISO weekdays are 1 (Monday) through 7 (Sunday)."""

    weekdays: frozenset[int]
    opens_at: time
    closes_at: time


@dataclass(frozen=True, slots=True)
class DelayContext:
    intent: IntentCategory
    timezone: str
    working_hours: WorkingHours | None
    recent_message_count: int
    complexity: int


@dataclass(frozen=True, slots=True)
class BatchWork:
    id: UUID
    organization_id: UUID
    conversation_id: UUID


@dataclass(frozen=True, slots=True)
class ScheduledResponse:
    id: UUID
    not_before: datetime


@dataclass(frozen=True, slots=True)
class DispatchWork:
    response_id: UUID
    organization_id: UUID
    conversation_id: UUID
    text: str
    token_secret_ref: str
    external_connection_id: str
    external_chat_id: int
    attempt_number: int


@dataclass(frozen=True, slots=True)
class DispatchResult:
    response_id: UUID
    state: str
    failure_code: str | None = None
    next_attempt_at: datetime | None = None
