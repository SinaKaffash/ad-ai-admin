# mypy: disable-error-code="no-untyped-def,no-untyped-call,no-any-return,assignment"
import uuid
from datetime import datetime
from typing import Self

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    exists,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.persistence import AdvertisingPlanRecord, PlanVersionRecord
from ad_ops.domains.conversations.persistence import ConversationRecord
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    ResourceAssignmentRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
)
from ad_ops.domains.orders.entities import (
    ApprovalState,
    ChannelApprovalView,
    DiscountRequestView,
    DiscountState,
    OrderState,
    OrderView,
    QuotationState,
    QuotationView,
    QuoteLineView,
    ReceiptState,
    ReceiptView,
    RequirementState,
    RequirementView,
    ReviewDecision,
)
from ad_ops.domains.orders.rules import (
    decide_channel,
    decide_discount,
    decide_receipt,
    derive_order_state,
    require_live_quotation,
)
from ad_ops.infrastructure.database import Base, SessionFactory
from ad_ops.shared.errors import ApplicationError


class CampaignRequirementRecord(Base):
    __tablename__ = "campaign_requirements"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        CheckConstraint("state IN ('READY', 'CANCELLED')", name="ck_campaign_requirement_state"),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        Index(
            "uq_campaign_requirement_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="READY")
    requirements: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    request_hash: Mapped[str | None] = mapped_column(String(64))


class DiscountRequestRecord(Base):
    __tablename__ = "discount_requests"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint(
            "state IN ('PENDING', 'APPROVED', 'REJECTED')", name="ck_discount_request_state"
        ),
        CheckConstraint("requested_minor_units > 0", name="ck_discount_amount_positive"),
        ForeignKeyConstraint(
            ["requirement_id", "organization_id"],
            ["campaign_requirements.id", "campaign_requirements.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requirement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    requested_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    request_reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class QuotationRecord(Base):
    __tablename__ = "quotations"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint(
            "state IN ('ISSUED', 'ACCEPTED', 'EXPIRED', 'CANCELLED')", name="ck_quotation_state"
        ),
        CheckConstraint(
            "subtotal_minor_units >= discount_minor_units AND discount_minor_units >= 0",
            name="ck_quotation_amounts",
        ),
        ForeignKeyConstraint(
            ["requirement_id", "organization_id"],
            ["campaign_requirements.id", "campaign_requirements.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["discount_request_id", "organization_id"],
            ["discount_requests.id", "discount_requests.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_quotations_org_state", "organization_id", "state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requirement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    discount_request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ISSUED")
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    subtotal_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class QuotationLineRecord(Base):
    __tablename__ = "quotation_lines"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("quotation_id", "plan_version_id"),
        ForeignKeyConstraint(
            ["quotation_id", "organization_id"],
            ["quotations.id", "quotations.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["plan_version_id", "organization_id"],
            ["advertising_plan_versions.id", "advertising_plan_versions.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    quotation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    plan_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(160), nullable=False)
    price_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    final_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)


class OrderRecord(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "idempotency_key"),
        UniqueConstraint("quotation_id"),
        CheckConstraint(
            "state IN ('AWAITING_RECEIPT', 'PAYMENT_REVIEW', "
            "'PAID_PENDING_APPROVAL', 'PARTIALLY_APPROVED', 'APPROVED', 'REJECTED')",
            name="ck_order_state",
        ),
        ForeignKeyConstraint(
            ["quotation_id", "organization_id"],
            ["quotations.id", "quotations.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_orders_org_state", "organization_id", "state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    quotation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    expected_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class OrderLineRecord(Base):
    __tablename__ = "order_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["order_id", "organization_id"],
            ["orders.id", "orders.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["quotation_line_id", "organization_id"],
            ["quotation_lines.id", "quotation_lines.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    quotation_line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    plan_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    price_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    final_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)


class ReceiptRecord(Base):
    __tablename__ = "payment_receipts"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "idempotency_key"),
        UniqueConstraint("organization_id", "object_key"),
        Index("uq_receipt_source_message", "organization_id", "source_message_id", unique=True),
        CheckConstraint(
            "state IN ('AWAITING_REVIEW', 'APPROVED', 'REJECTED')", name="ck_receipt_state"
        ),
        ForeignKeyConstraint(
            ["order_id", "organization_id"],
            ["orders.id", "orders.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_receipts_org_state", "organization_id", "state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(80), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class PaymentReviewRecord(Base):
    __tablename__ = "payment_reviews"
    __table_args__ = (
        UniqueConstraint("receipt_id"),
        ForeignKeyConstraint(
            ["receipt_id", "organization_id"],
            ["payment_receipts.id", "payment_receipts.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("decision IN ('APPROVED', 'REJECTED')", name="ck_payment_review_decision"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    expected_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    observed_minor_units: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)


class ChannelApprovalRecord(Base):
    __tablename__ = "order_channel_approvals"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("order_id", "channel_id"),
        CheckConstraint(
            "state IN ('PENDING', 'APPROVED', 'REJECTED')", name="ck_channel_approval_state"
        ),
        ForeignKeyConstraint(
            ["order_id", "organization_id"],
            ["orders.id", "orders.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_approvals_org_state", "organization_id", "state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(Text)


class WorkflowTransitionRecord(Base):
    __tablename__ = "commercial_workflow_transitions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    aggregate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32))
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NotificationOutboxRecord(Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint(
            "state IN ('PENDING', 'PUBLISHED', 'FAILED')", name="ck_notification_outbox_state"
        ),
        Index("ix_notification_outbox_due", "state", "available_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    topic: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SqlAlchemyCommercialUnitOfWork:
    def __init__(self, factory: SessionFactory) -> None:
        self._factory = factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._factory()
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._session is not None:
            if self._session.in_transaction():
                await self._session.rollback()
            await self._session.close()
            self._session = None

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("Unit of work has not been entered")
        return self._session

    async def commit(self) -> None:
        await self.session.commit()

    async def has_permission(self, organization_id, user_id, permission, channel_id=None) -> bool:
        org = exists(
            select(RoleAssignmentRecord.id)
            .join(
                RolePermissionRecord, RolePermissionRecord.role_id == RoleAssignmentRecord.role_id
            )
            .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
            .where(
                RoleAssignmentRecord.organization_id == organization_id,
                RoleAssignmentRecord.user_id == user_id,
                RoleAssignmentRecord.revoked_at.is_(None),
                PermissionRecord.code == permission.value,
            )
        )
        condition = org
        if channel_id is not None:
            scoped = exists(
                select(ResourceAssignmentRecord.id)
                .join(
                    RolePermissionRecord,
                    RolePermissionRecord.role_id == ResourceAssignmentRecord.role_id,
                )
                .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
                .where(
                    ResourceAssignmentRecord.organization_id == organization_id,
                    ResourceAssignmentRecord.user_id == user_id,
                    ResourceAssignmentRecord.resource_type == "CHANNEL",
                    ResourceAssignmentRecord.resource_id == channel_id,
                    ResourceAssignmentRecord.revoked_at.is_(None),
                    PermissionRecord.code == permission.value,
                )
            )
            condition = or_(org, scoped)
        return bool(await self.session.scalar(select(condition)))

    def _transition(
        self, organization_id, kind, aggregate_id, old, new, actor_id, now, reason=None
    ):
        self.session.add(
            WorkflowTransitionRecord(
                organization_id=organization_id,
                aggregate_type=kind,
                aggregate_id=aggregate_id,
                from_state=old,
                to_state=new,
                actor_user_id=actor_id,
                reason=reason,
                occurred_at=now,
            )
        )
        self.session.add(
            AuditEventRecord(
                organization_id=organization_id,
                actor_user_id=actor_id,
                event_type=f"COMMERCIAL_{kind.upper()}_TRANSITIONED",
                outcome="SUCCESS",
                target_type=kind,
                target_id=aggregate_id,
                details={"from": old, "to": new},
            )
        )

    def _outbox(self, organization_id, topic, kind, aggregate_id, now, suffix="state"):
        self.session.add(
            NotificationOutboxRecord(
                organization_id=organization_id,
                topic=topic,
                aggregate_type=kind,
                aggregate_id=aggregate_id,
                payload={"aggregate_id": str(aggregate_id)},
                state="PENDING",
                available_at=now,
                idempotency_key=f"{kind}:{aggregate_id}:{suffix}",
                created_at=now,
            )
        )

    async def create_requirement(
        self,
        organization_id,
        conversation_id,
        data,
        actor_id,
        now,
        idempotency_key=None,
        request_hash=None,
    ):
        if idempotency_key is not None:
            existing = await self._idempotent(
                CampaignRequirementRecord, organization_id, idempotency_key, request_hash
            )
            if existing:
                return self._requirement(existing)
        if conversation_id is not None and not await self.session.scalar(
            select(
                exists().where(
                    ConversationRecord.id == conversation_id,
                    ConversationRecord.organization_id == organization_id,
                )
            )
        ):
            raise ApplicationError("CONVERSATION_NOT_FOUND", "The conversation was not found.", 404)
        row = CampaignRequirementRecord(
            organization_id=organization_id,
            conversation_id=conversation_id,
            state="READY",
            requirements=data,
            created_by_user_id=actor_id,
            created_at=now,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        await self.session.flush()
        self._transition(organization_id, "requirement", row.id, None, row.state, actor_id, now)
        self._outbox(organization_id, "campaign.requirements.ready", "requirement", row.id, now)
        return self._requirement(row)

    async def request_discount(
        self,
        organization_id,
        requirement_id,
        amount,
        currency,
        reason,
        actor_id,
        now,
        idempotency_key,
        request_hash,
    ):
        existing = await self._idempotent(
            DiscountRequestRecord, organization_id, idempotency_key, request_hash
        )
        if existing:
            return self._discount(existing)
        requirement = await self.session.scalar(
            select(CampaignRequirementRecord).where(
                CampaignRequirementRecord.id == requirement_id,
                CampaignRequirementRecord.organization_id == organization_id,
                CampaignRequirementRecord.state == "READY",
            )
        )
        if requirement is None:
            raise ApplicationError(
                "REQUIREMENT_NOT_FOUND", "Campaign requirements were not found.", 404
            )
        row = DiscountRequestRecord(
            organization_id=organization_id,
            requirement_id=requirement_id,
            state="PENDING",
            requested_minor_units=amount,
            currency=currency,
            request_reason=reason,
            requested_by_user_id=actor_id,
            requested_at=now,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        await self.session.flush()
        self._transition(organization_id, "discount", row.id, None, row.state, actor_id, now)
        self._outbox(organization_id, "discount.requested", "discount", row.id, now)
        return self._discount(row)

    async def review_discount(
        self, organization_id, request_id, decision, reason, reviewer_id, now
    ):
        row = await self.session.scalar(
            select(DiscountRequestRecord)
            .where(
                DiscountRequestRecord.id == request_id,
                DiscountRequestRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if row is None:
            raise ApplicationError("DISCOUNT_NOT_FOUND", "The discount request was not found.", 404)
        old = row.state
        row.state = decide_discount(DiscountState(row.state), decision).value
        row.reviewer_id = reviewer_id
        row.reviewed_at = now
        row.decision_reason = reason
        self._transition(
            organization_id, "discount", row.id, old, row.state, reviewer_id, now, reason
        )
        self._outbox(
            organization_id, f"discount.{row.state.lower()}", "discount", row.id, now, row.state
        )
        return self._discount(row)

    async def create_quotation(
        self,
        organization_id,
        requirement_id,
        plan_version_ids,
        discount_request_id,
        expires_at,
        actor_id,
        now,
        idempotency_key,
        request_hash,
    ):
        existing = await self._idempotent(
            QuotationRecord, organization_id, idempotency_key, request_hash
        )
        if existing:
            return await self._quotation(existing)
        requirement = await self.session.scalar(
            select(CampaignRequirementRecord).where(
                CampaignRequirementRecord.id == requirement_id,
                CampaignRequirementRecord.organization_id == organization_id,
                CampaignRequirementRecord.state == "READY",
            )
        )
        if requirement is None:
            raise ApplicationError(
                "REQUIREMENT_NOT_FOUND", "Campaign requirements were not found.", 404
            )
        plans = (
            await self.session.execute(
                select(PlanVersionRecord, AdvertisingPlanRecord.channel_id)
                .join(AdvertisingPlanRecord, AdvertisingPlanRecord.id == PlanVersionRecord.plan_id)
                .where(
                    PlanVersionRecord.organization_id == organization_id,
                    PlanVersionRecord.id.in_(plan_version_ids),
                )
            )
        ).all()
        if len(plans) != len(set(plan_version_ids)) or any(
            plan.state != "PUBLISHED"
            or plan.valid_from > now
            or plan.valid_to is not None
            and plan.valid_to <= now
            for plan, _ in plans
        ):
            raise ApplicationError(
                "PLAN_VERSION_STALE", "A selected plan version is unavailable.", 409
            )
        currencies = {plan.currency for plan, _ in plans}
        if len(currencies) != 1:
            raise ApplicationError(
                "QUOTATION_CURRENCY_MISMATCH", "Quotation lines must use one currency.", 422
            )
        currency = currencies.pop()
        subtotal = sum(plan.price_minor_units for plan, _ in plans)
        discount = 0
        if discount_request_id is not None:
            request = await self.session.scalar(
                select(DiscountRequestRecord).where(
                    DiscountRequestRecord.id == discount_request_id,
                    DiscountRequestRecord.organization_id == organization_id,
                    DiscountRequestRecord.requirement_id == requirement_id,
                )
            )
            if request is None or request.state != "APPROVED":
                raise ApplicationError(
                    "DISCOUNT_NOT_APPROVED", "The discount request is not approved.", 409
                )
            if request.currency != currency or request.requested_minor_units > subtotal:
                raise ApplicationError(
                    "DISCOUNT_AMOUNT_INVALID", "The approved discount cannot be applied.", 409
                )
            discount = request.requested_minor_units
        row = QuotationRecord(
            organization_id=organization_id,
            requirement_id=requirement_id,
            discount_request_id=discount_request_id,
            state="ISSUED",
            currency=currency,
            subtotal_minor_units=subtotal,
            discount_minor_units=discount,
            total_minor_units=subtotal - discount,
            expires_at=expires_at,
            version=1,
            created_by_user_id=actor_id,
            created_at=now,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        await self.session.flush()
        remaining = discount
        for plan, channel_id in sorted(plans, key=lambda item: str(item[0].id)):
            applied = min(remaining, plan.price_minor_units)
            remaining -= applied
            self.session.add(
                QuotationLineRecord(
                    organization_id=organization_id,
                    quotation_id=row.id,
                    plan_version_id=plan.id,
                    channel_id=channel_id,
                    plan_name=plan.name,
                    price_minor_units=plan.price_minor_units,
                    discount_minor_units=applied,
                    final_minor_units=plan.price_minor_units - applied,
                    currency=currency,
                )
            )
        await self.session.flush()
        self._transition(organization_id, "quotation", row.id, None, row.state, actor_id, now)
        self._outbox(organization_id, "quotation.issued", "quotation", row.id, now)
        return await self._quotation(row)

    async def create_order(
        self, organization_id, quotation_id, actor_id, now, idempotency_key, request_hash
    ):
        existing = await self._idempotent(
            OrderRecord, organization_id, idempotency_key, request_hash
        )
        if existing:
            return await self._order(existing)
        quote = await self.session.scalar(
            select(QuotationRecord)
            .where(
                QuotationRecord.id == quotation_id,
                QuotationRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if quote is None:
            raise ApplicationError("QUOTATION_NOT_FOUND", "The quotation was not found.", 404)
        require_live_quotation(QuotationState(quote.state), quote.expires_at, now)
        lines = (
            await self.session.scalars(
                select(QuotationLineRecord).where(QuotationLineRecord.quotation_id == quote.id)
            )
        ).all()
        row = OrderRecord(
            organization_id=organization_id,
            quotation_id=quote.id,
            state="AWAITING_RECEIPT",
            currency=quote.currency,
            expected_minor_units=quote.total_minor_units,
            version=1,
            created_by_user_id=actor_id,
            created_at=now,
            updated_at=now,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        quote.state = "ACCEPTED"
        quote.accepted_at = now
        await self.session.flush()
        self._transition(
            organization_id, "quotation", quote.id, "ISSUED", quote.state, actor_id, now
        )
        for line in lines:
            self.session.add(
                OrderLineRecord(
                    organization_id=organization_id,
                    order_id=row.id,
                    quotation_line_id=line.id,
                    channel_id=line.channel_id,
                    plan_version_id=line.plan_version_id,
                    price_minor_units=line.price_minor_units,
                    discount_minor_units=line.discount_minor_units,
                    final_minor_units=line.final_minor_units,
                    currency=line.currency,
                )
            )
        for channel_id in {line.channel_id for line in lines}:
            self.session.add(
                ChannelApprovalRecord(
                    organization_id=organization_id,
                    order_id=row.id,
                    channel_id=channel_id,
                    state="PENDING",
                )
            )
        await self.session.flush()
        self._transition(organization_id, "order", row.id, None, row.state, actor_id, now)
        self._outbox(organization_id, "order.awaiting_receipt", "order", row.id, now)
        self._outbox(
            organization_id,
            "quotation.accepted",
            "quotation",
            quote.id,
            now,
            "accepted",
        )
        return await self._order(row)

    async def attach_receipt(
        self, organization_id, order_id, stored, actor_id, now, idempotency_key, request_hash
    ):
        existing = await self._idempotent(
            ReceiptRecord, organization_id, idempotency_key, request_hash
        )
        if existing:
            return await self._receipt(existing)
        order = await self.session.scalar(
            select(OrderRecord)
            .where(OrderRecord.id == order_id, OrderRecord.organization_id == organization_id)
            .with_for_update()
        )
        if order is None:
            raise ApplicationError("ORDER_NOT_FOUND", "The order was not found.", 404)
        if order.state != "AWAITING_RECEIPT":
            raise ApplicationError(
                "ORDER_NOT_AWAITING_RECEIPT", "The order cannot accept a receipt.", 409
            )
        row = ReceiptRecord(
            organization_id=organization_id,
            order_id=order.id,
            state="AWAITING_REVIEW",
            object_key=stored.object_key,
            content_type=stored.content_type,
            size_bytes=stored.size_bytes,
            sha256=stored.sha256,
            uploaded_by_user_id=actor_id,
            created_at=now,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        old = order.state
        order.state = "PAYMENT_REVIEW"
        order.version += 1
        order.updated_at = now
        await self.session.flush()
        self._transition(organization_id, "receipt", row.id, None, row.state, actor_id, now)
        self._transition(organization_id, "order", order.id, old, order.state, actor_id, now)
        self._outbox(organization_id, "receipt.awaiting_review", "receipt", row.id, now)
        self._outbox(
            organization_id,
            "order.payment_review",
            "order",
            order.id,
            now,
            f"{order.state}:{order.version}",
        )
        return await self._receipt(row)

    async def validate_receipt_submission(self, organization_id, order_id) -> None:
        state = await self.session.scalar(
            select(OrderRecord.state).where(
                OrderRecord.id == order_id,
                OrderRecord.organization_id == organization_id,
            )
        )
        if state is None:
            raise ApplicationError("ORDER_NOT_FOUND", "The order was not found.", 404)
        if state != "AWAITING_RECEIPT":
            raise ApplicationError(
                "ORDER_NOT_AWAITING_RECEIPT", "The order cannot accept a receipt.", 409
            )

    async def review_receipt(
        self, organization_id, receipt_id, decision, reason, reviewer_id, observed_minor_units, now
    ):
        receipt = await self.session.scalar(
            select(ReceiptRecord)
            .where(ReceiptRecord.id == receipt_id, ReceiptRecord.organization_id == organization_id)
            .with_for_update()
        )
        if receipt is None:
            raise ApplicationError("RECEIPT_NOT_FOUND", "The receipt was not found.", 404)
        order = await self.session.scalar(
            select(OrderRecord).where(OrderRecord.id == receipt.order_id).with_for_update()
        )
        assert order is not None
        old = receipt.state
        receipt.state = decide_receipt(ReceiptState(receipt.state), decision).value
        self.session.add(
            PaymentReviewRecord(
                organization_id=organization_id,
                receipt_id=receipt.id,
                reviewer_id=reviewer_id,
                reviewed_at=now,
                decision=decision.value,
                reason=reason,
                expected_minor_units=order.expected_minor_units,
                observed_minor_units=observed_minor_units,
                currency=order.currency,
            )
        )
        order_old = order.state
        order.state = (
            "PAID_PENDING_APPROVAL" if decision is ReviewDecision.APPROVED else "AWAITING_RECEIPT"
        )
        order.version += 1
        order.updated_at = now
        self._transition(
            organization_id, "receipt", receipt.id, old, receipt.state, reviewer_id, now, reason
        )
        self._transition(
            organization_id, "order", order.id, order_old, order.state, reviewer_id, now, reason
        )
        self._outbox(
            organization_id,
            f"receipt.{receipt.state.lower()}",
            "receipt",
            receipt.id,
            now,
            receipt.state,
        )
        self._outbox(
            organization_id,
            f"order.{order.state.lower()}",
            "order",
            order.id,
            now,
            f"{order.state}:{order.version}",
        )
        return await self._receipt(receipt)

    async def decide_approval(
        self, organization_id, approval_id, decision, reason, reviewer_id, now
    ):
        approval = await self.session.scalar(
            select(ChannelApprovalRecord)
            .where(
                ChannelApprovalRecord.id == approval_id,
                ChannelApprovalRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if approval is None:
            raise ApplicationError("APPROVAL_NOT_FOUND", "The approval was not found.", 404)
        if not await self.has_permission(
            organization_id, reviewer_id, Permission.APPROVAL_REVIEW, approval.channel_id
        ):
            raise ApplicationError(
                "PERMISSION_DENIED", "You do not have permission to perform this action.", 403
            )
        order = await self.session.scalar(
            select(OrderRecord).where(OrderRecord.id == approval.order_id).with_for_update()
        )
        assert order is not None
        if order.state not in {"PAID_PENDING_APPROVAL", "PARTIALLY_APPROVED"}:
            raise ApplicationError(
                "ORDER_NOT_READY_FOR_APPROVAL", "The order is not ready for channel approval.", 409
            )
        old = approval.state
        approval.state = decide_channel(ApprovalState(old), decision).value
        approval.reviewer_id = reviewer_id
        approval.decided_at = now
        approval.reason = reason
        states = tuple(
            ApprovalState(value)
            for value in (
                await self.session.scalars(
                    select(ChannelApprovalRecord.state).where(
                        ChannelApprovalRecord.order_id == order.id
                    )
                )
            ).all()
        )
        order_old = order.state
        order.state = derive_order_state(states).value
        order.version += 1
        order.updated_at = now
        self._transition(
            organization_id,
            "channel_approval",
            approval.id,
            old,
            approval.state,
            reviewer_id,
            now,
            reason,
        )
        self._transition(
            organization_id, "order", order.id, order_old, order.state, reviewer_id, now
        )
        self._outbox(
            organization_id,
            f"approval.{approval.state.lower()}",
            "channel_approval",
            approval.id,
            now,
            approval.state,
        )
        self._outbox(
            organization_id,
            f"order.{order.state.lower()}",
            "order",
            order.id,
            now,
            f"{order.state}:{order.version}",
        )
        return self._approval(approval)

    async def approval_channel(self, organization_id, approval_id):
        return await self.session.scalar(
            select(ChannelApprovalRecord.channel_id).where(
                ChannelApprovalRecord.id == approval_id,
                ChannelApprovalRecord.organization_id == organization_id,
            )
        )

    async def receipt_object_key(self, organization_id, receipt_id, actor_user_id):
        row = await self.session.scalar(
            select(ReceiptRecord).where(
                ReceiptRecord.id == receipt_id,
                ReceiptRecord.organization_id == organization_id,
            )
        )
        if row is None:
            return None
        self.session.add(
            AuditEventRecord(
                organization_id=organization_id,
                actor_user_id=actor_user_id,
                event_type="SENSITIVE_RECEIPT_VIEWED",
                outcome="SUCCESS",
                target_type="receipt",
                target_id=row.id,
                details={},
            )
        )
        return row.object_key

    async def list_orders(self, organization_id):
        rows = (
            await self.session.scalars(
                select(OrderRecord)
                .where(OrderRecord.organization_id == organization_id)
                .order_by(OrderRecord.created_at.desc())
                .limit(100)
            )
        ).all()
        return tuple([await self._order(row) for row in rows])

    async def list_receipts(self, organization_id, awaiting_only):
        query = select(ReceiptRecord).where(ReceiptRecord.organization_id == organization_id)
        query = query.where(ReceiptRecord.state == "AWAITING_REVIEW") if awaiting_only else query
        return tuple(
            [
                await self._receipt(row)
                for row in (
                    await self.session.scalars(query.order_by(ReceiptRecord.created_at))
                ).all()
            ]
        )

    async def list_approvals(self, organization_id, user_id):
        rows = (
            await self.session.scalars(
                select(ChannelApprovalRecord)
                .where(ChannelApprovalRecord.organization_id == organization_id)
                .order_by(ChannelApprovalRecord.state.desc())
            )
        ).all()
        allowed: list[ChannelApprovalView] = []
        for row in rows:
            if await self.has_permission(
                organization_id, user_id, Permission.APPROVAL_READ, row.channel_id
            ):
                allowed.append(self._approval(row))
        return tuple(allowed)

    async def _idempotent(self, model, organization_id, key, request_hash):
        await self.session.execute(
            select(
                func.pg_advisory_xact_lock(func.hashtext(str(organization_id)), func.hashtext(key))
            )
        )
        row = await self.session.scalar(
            select(model)
            .where(model.organization_id == organization_id, model.idempotency_key == key)
            .with_for_update()
        )
        if row is not None and row.request_hash != request_hash:
            raise ApplicationError(
                "IDEMPOTENCY_KEY_REUSED", "The idempotency key was used for another request.", 409
            )
        return row

    def _requirement(self, row):
        return RequirementView(
            row.id,
            row.conversation_id,
            RequirementState(row.state),
            row.requirements,
            row.created_at,
        )

    def _discount(self, row):
        return DiscountRequestView(
            row.id,
            row.requirement_id,
            DiscountState(row.state),
            row.requested_minor_units,
            row.currency,
            row.request_reason,
            row.reviewer_id,
            row.reviewed_at,
            row.decision_reason,
        )

    def _line(self, row):
        return QuoteLineView(
            row.id,
            row.channel_id,
            row.plan_version_id,
            row.plan_name,
            row.price_minor_units,
            row.discount_minor_units,
            row.final_minor_units,
            row.currency,
        )

    async def _quotation(self, row):
        lines = (
            await self.session.scalars(
                select(QuotationLineRecord).where(QuotationLineRecord.quotation_id == row.id)
            )
        ).all()
        return QuotationView(
            row.id,
            row.requirement_id,
            QuotationState(row.state),
            row.currency,
            row.subtotal_minor_units,
            row.discount_minor_units,
            row.total_minor_units,
            row.expires_at,
            tuple(self._line(line) for line in lines),
        )

    def _approval(self, row):
        return ChannelApprovalView(
            row.id,
            row.order_id,
            row.channel_id,
            ApprovalState(row.state),
            row.reviewer_id,
            row.decided_at,
            row.reason,
        )

    async def _order(self, row):
        approvals = (
            await self.session.scalars(
                select(ChannelApprovalRecord).where(ChannelApprovalRecord.order_id == row.id)
            )
        ).all()
        return OrderView(
            row.id,
            row.quotation_id,
            OrderState(row.state),
            row.currency,
            row.expected_minor_units,
            tuple(self._approval(item) for item in approvals),
            row.created_at,
        )

    async def _receipt(self, row):
        review = await self.session.scalar(
            select(PaymentReviewRecord).where(PaymentReviewRecord.receipt_id == row.id)
        )
        order = await self.session.get(OrderRecord, row.order_id)
        return ReceiptView(
            row.id,
            row.order_id,
            ReceiptState(row.state),
            row.content_type,
            row.size_bytes,
            row.created_at,
            review.reviewer_id if review else None,
            review.reviewed_at if review else None,
            review.reason if review else None,
            review.expected_minor_units
            if review
            else order.expected_minor_units
            if order
            else None,
            review.observed_minor_units if review else None,
            review.currency if review else order.currency if order else None,
        )


class SqlAlchemyCommercialUnitOfWorkFactory:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def __call__(self) -> SqlAlchemyCommercialUnitOfWork:
        return SqlAlchemyCommercialUnitOfWork(self._session_factory)
