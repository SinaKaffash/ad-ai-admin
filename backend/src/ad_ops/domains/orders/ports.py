from collections.abc import Callable
from datetime import datetime
from typing import Protocol
from uuid import UUID

from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.orders.entities import (
    ChannelApprovalView,
    DiscountRequestView,
    OrderView,
    PrivateObjectAccess,
    QuotationView,
    ReceiptView,
    RequirementView,
    ReviewDecision,
    StoredReceipt,
)


class CommercialUnitOfWork(Protocol):
    async def __aenter__(self) -> "CommercialUnitOfWork": ...
    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...
    async def commit(self) -> None: ...
    async def has_permission(
        self,
        organization_id: UUID,
        user_id: UUID,
        permission: Permission,
        channel_id: UUID | None = None,
    ) -> bool: ...
    async def create_requirement(
        self,
        organization_id: UUID,
        conversation_id: UUID | None,
        data: dict[str, object],
        actor_id: UUID,
        now: datetime,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
    ) -> RequirementView: ...
    async def request_discount(
        self,
        organization_id: UUID,
        requirement_id: UUID,
        amount: int,
        currency: str,
        reason: str,
        actor_id: UUID,
        now: datetime,
        idempotency_key: str,
        request_hash: str,
    ) -> DiscountRequestView: ...
    async def review_discount(
        self,
        organization_id: UUID,
        request_id: UUID,
        decision: ReviewDecision,
        reason: str,
        reviewer_id: UUID,
        now: datetime,
    ) -> DiscountRequestView: ...
    async def create_quotation(
        self,
        organization_id: UUID,
        requirement_id: UUID,
        plan_version_ids: tuple[UUID, ...],
        discount_request_id: UUID | None,
        expires_at: datetime,
        actor_id: UUID,
        now: datetime,
        idempotency_key: str,
        request_hash: str,
    ) -> QuotationView: ...
    async def create_order(
        self,
        organization_id: UUID,
        quotation_id: UUID,
        actor_id: UUID,
        now: datetime,
        idempotency_key: str,
        request_hash: str,
    ) -> OrderView: ...
    async def attach_receipt(
        self,
        organization_id: UUID,
        order_id: UUID,
        stored: StoredReceipt,
        actor_id: UUID,
        now: datetime,
        idempotency_key: str,
        request_hash: str,
    ) -> ReceiptView: ...

    async def validate_receipt_submission(self, organization_id: UUID, order_id: UUID) -> None: ...
    async def review_receipt(
        self,
        organization_id: UUID,
        receipt_id: UUID,
        decision: ReviewDecision,
        reason: str,
        reviewer_id: UUID,
        observed_minor_units: int | None,
        now: datetime,
    ) -> ReceiptView: ...
    async def decide_approval(
        self,
        organization_id: UUID,
        approval_id: UUID,
        decision: ReviewDecision,
        reason: str,
        reviewer_id: UUID,
        now: datetime,
    ) -> ChannelApprovalView: ...

    async def approval_channel(self, organization_id: UUID, approval_id: UUID) -> UUID | None: ...
    async def receipt_object_key(
        self, organization_id: UUID, receipt_id: UUID, actor_user_id: UUID
    ) -> str | None: ...
    async def list_orders(self, organization_id: UUID) -> tuple[OrderView, ...]: ...
    async def list_receipts(
        self, organization_id: UUID, awaiting_only: bool
    ) -> tuple[ReceiptView, ...]: ...
    async def list_approvals(
        self, organization_id: UUID, user_id: UUID
    ) -> tuple[ChannelApprovalView, ...]: ...


CommercialUnitOfWorkFactory = Callable[[], CommercialUnitOfWork]


class ReceiptStorage(Protocol):
    async def store(
        self, *, organization_id: UUID, receipt_id: UUID, content_type: str, data: bytes
    ) -> StoredReceipt: ...
    async def access(self, object_key: str, now: datetime) -> PrivateObjectAccess: ...
