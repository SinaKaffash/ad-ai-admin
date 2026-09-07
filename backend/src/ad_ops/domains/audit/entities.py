from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class AuditEvent:
    event_type: str
    outcome: str
    organization_id: UUID | None
    actor_user_id: UUID | None = None
    target_type: str | None = None
    target_id: UUID | None = None
    correlation_id: str | None = None
    identifier_hash: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    occurred_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AuditEventView:
    id: UUID
    event_type: str
    outcome: str
    actor_user_id: UUID | None
    target_type: str | None
    target_id: UUID | None
    correlation_id: str | None
    details: dict[str, Any]
    occurred_at: datetime
