from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class RequirementState(StrEnum):
    READY = "READY"
    CANCELLED = "CANCELLED"


class QuotationState(StrEnum):
    ISSUED = "ISSUED"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class DiscountState(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class OrderState(StrEnum):
    AWAITING_RECEIPT = "AWAITING_RECEIPT"
    PAYMENT_REVIEW = "PAYMENT_REVIEW"
    PAID_PENDING_APPROVAL = "PAID_PENDING_APPROVAL"
    PARTIALLY_APPROVED = "PARTIALLY_APPROVED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ReviewDecision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ReceiptState(StrEnum):
    AWAITING_REVIEW = "AWAITING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ApprovalState(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


@dataclass(frozen=True, slots=True)
class RequirementView:
    id: UUID
    conversation_id: UUID | None
    state: RequirementState
    requirements: dict[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class QuoteLineInput:
    plan_version_id: UUID


@dataclass(frozen=True, slots=True)
class QuoteLineView:
    id: UUID
    channel_id: UUID
    plan_version_id: UUID
    plan_name: str
    price_minor_units: int
    discount_minor_units: int
    final_minor_units: int
    currency: str


@dataclass(frozen=True, slots=True)
class QuotationView:
    id: UUID
    requirement_id: UUID
    state: QuotationState
    currency: str
    subtotal_minor_units: int
    discount_minor_units: int
    total_minor_units: int
    expires_at: datetime
    lines: tuple[QuoteLineView, ...]


@dataclass(frozen=True, slots=True)
class DiscountRequestView:
    id: UUID
    requirement_id: UUID
    state: DiscountState
    requested_minor_units: int
    currency: str
    request_reason: str
    reviewer_id: UUID | None
    reviewed_at: datetime | None
    decision_reason: str | None


@dataclass(frozen=True, slots=True)
class ChannelApprovalView:
    id: UUID
    order_id: UUID
    channel_id: UUID
    state: ApprovalState
    reviewer_id: UUID | None
    decided_at: datetime | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class OrderView:
    id: UUID
    quotation_id: UUID
    state: OrderState
    currency: str
    expected_minor_units: int
    approvals: tuple[ChannelApprovalView, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ReceiptView:
    id: UUID
    order_id: UUID
    state: ReceiptState
    content_type: str
    size_bytes: int
    created_at: datetime
    reviewer_id: UUID | None = None
    reviewed_at: datetime | None = None
    decision_reason: str | None = None
    expected_minor_units: int | None = None
    observed_minor_units: int | None = None
    currency: str | None = None


@dataclass(frozen=True, slots=True)
class StoredReceipt:
    object_key: str
    content_type: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class PrivateObjectAccess:
    url: str
    expires_at: datetime
