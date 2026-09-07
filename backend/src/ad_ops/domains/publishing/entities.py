from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class AdvertisementState(StrEnum):
    DRAFT = "DRAFT"
    READY = "READY"
    CANCELLED = "CANCELLED"


class ContentState(StrEnum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    REVOKED = "REVOKED"


class PublicationState(StrEnum):
    PENDING = "PENDING"
    PUBLISHING = "PUBLISHING"
    RETRY_WAIT = "RETRY_WAIT"
    RECONCILING = "RECONCILING"
    PUBLISHED = "PUBLISHED"
    CANCELLED = "CANCELLED"
    DEAD_LETTER = "DEAD_LETTER"


class DeliveryMode(StrEnum):
    SANDBOX = "SANDBOX"
    PRODUCTION = "PRODUCTION"


class PlatformErrorKind(StrEnum):
    TRANSIENT = "TRANSIENT"
    PERMANENT = "PERMANENT"
    AMBIGUOUS = "AMBIGUOUS"


@dataclass(frozen=True, slots=True)
class AdvertisementView:
    id: UUID
    order_id: UUID
    state: AdvertisementState
    current_content_version_id: UUID | None


@dataclass(frozen=True, slots=True)
class ContentVersionView:
    id: UUID
    advertisement_id: UUID
    version: int
    state: ContentState
    body: dict[str, object]


@dataclass(frozen=True, slots=True)
class ReadinessEvidence:
    payment_receipt_id: UUID
    approval_ids: tuple[UUID, ...]
    reservation_id: UUID
    content_version_id: UUID
    order_version: int
    checked_at: datetime


@dataclass(frozen=True, slots=True)
class PublicationJobView:
    id: UUID
    advertisement_id: UUID
    channel_id: UUID
    reservation_id: UUID
    content_version_id: UUID
    scheduled_at: datetime
    state: PublicationState
    delivery_mode: DeliveryMode
    attempt_count: int
    max_attempts: int
    next_attempt_at: datetime
    external_publication_id: str | None = None
    last_error_code: str | None = None


@dataclass(frozen=True, slots=True)
class PublicationCommand:
    job_id: UUID
    organization_id: UUID
    channel_id: UUID
    content: dict[str, object]
    idempotency_key: str
    delivery_mode: DeliveryMode
    attempt_number: int


@dataclass(frozen=True, slots=True)
class PublishResult:
    external_publication_id: str


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    found: bool
    external_publication_id: str | None = None


class PlatformPublishError(Exception):
    def __init__(self, kind: PlatformErrorKind, code: str, safe_message: str) -> None:
        super().__init__(safe_message)
        self.kind = kind
        self.code = code
        self.safe_message = safe_message
