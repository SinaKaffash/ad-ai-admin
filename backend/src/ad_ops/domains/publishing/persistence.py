# mypy: disable-error-code="no-untyped-def,no-untyped-call,no-any-return,assignment"
import uuid
from datetime import datetime
from typing import Self

from sqlalchemy import (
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
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from ad_ops.domains.advertisements.persistence import (
    AdvertisementContentVersionRecord,
    AdvertisementRecord,
)
from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    ResourceAssignmentRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
)
from ad_ops.domains.inventory.persistence import InventorySlotRecord, SlotReservationRecord
from ad_ops.domains.orders.persistence import (
    ChannelApprovalRecord,
    OrderLineRecord,
    OrderRecord,
    ReceiptRecord,
)
from ad_ops.domains.publishing.entities import (
    AdvertisementState,
    AdvertisementView,
    ContentState,
    ContentVersionView,
    DeliveryMode,
    PublicationCommand,
    PublicationJobView,
    PublicationState,
)
from ad_ops.infrastructure.database import Base, SessionFactory
from ad_ops.shared.errors import ApplicationError


class PublicationJobRecord(Base):
    __tablename__ = "publication_jobs"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("advertisement_id", "channel_id"),
        CheckConstraint(
            "state IN ('PENDING','PUBLISHING','RETRY_WAIT','RECONCILING',"
            "'PUBLISHED','CANCELLED','DEAD_LETTER')",
            name="ck_publication_job_state",
        ),
        CheckConstraint(
            "delivery_mode IN ('SANDBOX','PRODUCTION')", name="ck_publication_delivery_mode"
        ),
        CheckConstraint("attempt_count >= 0 AND max_attempts > 0", name="ck_publication_attempts"),
        ForeignKeyConstraint(
            ["advertisement_id", "organization_id"],
            ["advertisements.id", "advertisements.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["content_version_id", "organization_id"],
            ["advertisement_content_versions.id", "advertisement_content_versions.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["reservation_id", "organization_id"],
            ["slot_reservations.id", "slot_reservations.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_publication_jobs_due", "state", "next_attempt_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    advertisement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reservation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    content_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    delivery_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    readiness_evidence: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    readiness_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    external_publication_id: Mapped[str | None] = mapped_column(String(200))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PublicationAttemptRecord(Base):
    __tablename__ = "publication_attempts"
    __table_args__ = (
        UniqueConstraint("job_id", "attempt_number"),
        CheckConstraint(
            "outcome IN ('STARTED','SUCCEEDED','TRANSIENT','PERMANENT','AMBIGUOUS','NOT_FOUND')",
            name="ck_publication_attempt_outcome",
        ),
        ForeignKeyConstraint(
            ["job_id", "organization_id"],
            ["publication_jobs.id", "publication_jobs.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(80))
    external_publication_id: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PublicationTransitionRecord(Base):
    __tablename__ = "publication_transitions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "organization_id"],
            ["publication_jobs.id", "publication_jobs.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(20))
    to_state: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PublishingOutboxRecord(Base):
    __tablename__ = "publishing_outbox"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint("state IN ('PENDING','DISPATCHED')", name="ck_publishing_outbox_state"),
        Index("ix_publishing_outbox_due", "state", "available_at"),
        ForeignKeyConstraint(
            ["job_id", "organization_id"],
            ["publication_jobs.id", "publication_jobs.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    topic: Mapped[str] = mapped_column(String(80), nullable=False, default="publication.requested")
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SqlAlchemyPublishingUnitOfWork:
    def __init__(self, factory: SessionFactory) -> None:
        self._factory, self._session = factory, None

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

    async def has_permission(self, principal, permission, channel_id=None):
        org = exists(
            select(RoleAssignmentRecord.id)
            .join(
                RolePermissionRecord, RolePermissionRecord.role_id == RoleAssignmentRecord.role_id
            )
            .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
            .where(
                RoleAssignmentRecord.organization_id == principal.organization_id,
                RoleAssignmentRecord.user_id == principal.user_id,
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
                    ResourceAssignmentRecord.organization_id == principal.organization_id,
                    ResourceAssignmentRecord.user_id == principal.user_id,
                    ResourceAssignmentRecord.resource_type == "CHANNEL",
                    ResourceAssignmentRecord.resource_id == channel_id,
                    ResourceAssignmentRecord.revoked_at.is_(None),
                    PermissionRecord.code == permission.value,
                )
            )
            condition = or_(org, scoped)
        return bool(await self.session.scalar(select(condition)))

    async def create_advertisement(self, organization_id, order_id, actor_id, now, idempotency_key):
        existing = await self.session.scalar(
            select(AdvertisementRecord).where(
                AdvertisementRecord.organization_id == organization_id,
                or_(
                    AdvertisementRecord.idempotency_key == idempotency_key,
                    AdvertisementRecord.order_id == order_id,
                ),
            )
        )
        if existing:
            if existing.order_id != order_id:
                raise ApplicationError(
                    "IDEMPOTENCY_KEY_REUSED", "Idempotency key was already used.", 409
                )
            return self._advertisement(existing)
        order = await self.session.scalar(
            select(OrderRecord).where(
                OrderRecord.id == order_id, OrderRecord.organization_id == organization_id
            )
        )
        if order is None:
            raise ApplicationError("ORDER_NOT_FOUND", "Order was not found.", 404)
        row = AdvertisementRecord(
            organization_id=organization_id,
            order_id=order_id,
            state="DRAFT",
            idempotency_key=idempotency_key,
            created_by_user_id=actor_id,
            created_at=now,
        )
        self.session.add(row)
        await self.session.flush()
        return self._advertisement(row)

    async def add_content_version(
        self, organization_id, advertisement_id, body, actor_id, now, idempotency_key
    ):
        existing = await self.session.scalar(
            select(AdvertisementContentVersionRecord).where(
                AdvertisementContentVersionRecord.organization_id == organization_id,
                AdvertisementContentVersionRecord.idempotency_key == idempotency_key,
            )
        )
        if existing:
            if existing.advertisement_id != advertisement_id or existing.body != body:
                raise ApplicationError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "Idempotency key was already used with different content.",
                    409,
                )
            return self._content(existing)
        ad = await self.session.scalar(
            select(AdvertisementRecord)
            .where(
                AdvertisementRecord.id == advertisement_id,
                AdvertisementRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if ad is None:
            raise ApplicationError("ADVERTISEMENT_NOT_FOUND", "Advertisement was not found.", 404)
        if ad.state == "CANCELLED":
            raise ApplicationError("ADVERTISEMENT_CANCELLED", "Advertisement is cancelled.", 409)
        version = (
            int(
                await self.session.scalar(
                    select(func.count())
                    .select_from(AdvertisementContentVersionRecord)
                    .where(AdvertisementContentVersionRecord.advertisement_id == advertisement_id)
                )
                or 0
            )
            + 1
        )
        row = AdvertisementContentVersionRecord(
            organization_id=organization_id,
            advertisement_id=advertisement_id,
            version=version,
            state="DRAFT",
            body=body,
            idempotency_key=idempotency_key,
            created_by_user_id=actor_id,
            created_at=now,
        )
        self.session.add(row)
        await self.session.flush()
        ad.current_content_version_id = row.id
        ad.state = "DRAFT"
        return self._content(row)

    async def approve_content(self, organization_id, content_version_id, actor_id, now):
        row = await self.session.scalar(
            select(AdvertisementContentVersionRecord)
            .where(
                AdvertisementContentVersionRecord.id == content_version_id,
                AdvertisementContentVersionRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if row is None:
            raise ApplicationError(
                "CONTENT_VERSION_NOT_FOUND", "Content version was not found.", 404
            )
        ad = await self.session.scalar(
            select(AdvertisementRecord)
            .where(
                AdvertisementRecord.id == row.advertisement_id,
                AdvertisementRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if ad is None or ad.current_content_version_id != row.id:
            raise ApplicationError(
                "CONTENT_VERSION_STALE", "Only the current content version can be approved.", 409
            )
        if row.state == "REVOKED":
            raise ApplicationError("CONTENT_APPROVAL_REVOKED", "Content approval was revoked.", 409)
        row.state, row.approved_by_user_id, row.approved_at = "APPROVED", actor_id, now
        ad.state = "READY"
        return self._content(row)

    async def _readiness(
        self,
        organization_id,
        advertisement_id,
        channel_id,
        reservation_id,
        content_version_id,
        scheduled_at,
        now,
        *,
        require_future=True,
    ):
        ad = await self.session.scalar(
            select(AdvertisementRecord)
            .where(
                AdvertisementRecord.id == advertisement_id,
                AdvertisementRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if ad is None:
            raise ApplicationError("ADVERTISEMENT_NOT_FOUND", "Advertisement was not found.", 404)
        order = await self.session.scalar(
            select(OrderRecord)
            .where(OrderRecord.id == ad.order_id, OrderRecord.organization_id == organization_id)
            .with_for_update()
        )
        if order is None:
            raise ApplicationError("ORDER_NOT_FOUND", "Order was not found.", 404)
        receipt = await self.session.scalar(
            select(ReceiptRecord)
            .where(
                ReceiptRecord.organization_id == organization_id,
                ReceiptRecord.order_id == order.id,
                ReceiptRecord.state == "APPROVED",
            )
            .order_by(ReceiptRecord.created_at.desc())
        )
        if receipt is None:
            raise ApplicationError("PAYMENT_NOT_APPROVED", "An approved payment is required.", 409)
        approvals = (
            await self.session.scalars(
                select(ChannelApprovalRecord).where(
                    ChannelApprovalRecord.organization_id == organization_id,
                    ChannelApprovalRecord.order_id == order.id,
                )
            )
        ).all()
        required_channels = set(
            (
                await self.session.scalars(
                    select(OrderLineRecord.channel_id).where(
                        OrderLineRecord.organization_id == organization_id,
                        OrderLineRecord.order_id == order.id,
                    )
                )
            ).all()
        )
        if (
            not required_channels
            or channel_id not in required_channels
            or {a.channel_id for a in approvals if a.state == "APPROVED"} != required_channels
        ):
            raise ApplicationError(
                "APPROVALS_INCOMPLETE", "Every required channel approval must be valid.", 409
            )
        reservation = await self.session.scalar(
            select(SlotReservationRecord)
            .where(
                SlotReservationRecord.id == reservation_id,
                SlotReservationRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if (
            reservation is None
            or reservation.state != "ACTIVE"
            or reservation.holder_reference != order.id
        ):
            raise ApplicationError("BOOKING_INVALID", "An active order booking is required.", 409)
        slot = await self.session.scalar(
            select(InventorySlotRecord).where(
                InventorySlotRecord.id == reservation.slot_id,
                InventorySlotRecord.organization_id == organization_id,
            )
        )
        if (
            slot is None
            or slot.channel_id != channel_id
            or slot.state != "OPEN"
            or slot.ends_at <= now
            or not (slot.starts_at <= scheduled_at < slot.ends_at)
        ):
            raise ApplicationError(
                "BOOKING_EXPIRED", "The booking is expired or does not cover the schedule.", 409
            )
        content = await self.session.scalar(
            select(AdvertisementContentVersionRecord).where(
                AdvertisementContentVersionRecord.id == content_version_id,
                AdvertisementContentVersionRecord.organization_id == organization_id,
            )
        )
        if (
            content is None
            or content.advertisement_id != ad.id
            or content.state != "APPROVED"
            or ad.current_content_version_id != content.id
            or ad.state != "READY"
        ):
            raise ApplicationError(
                "CONTENT_VERSION_NOT_READY",
                "The current approved content version is required.",
                409,
            )
        if require_future and scheduled_at <= now:
            raise ApplicationError(
                "SCHEDULE_NOT_FUTURE", "The publication schedule must be in the future.", 409
            )
        return ad, order, receipt, approvals, content

    async def create_publication_job(
        self,
        organization_id,
        advertisement_id,
        channel_id,
        reservation_id,
        content_version_id,
        scheduled_at,
        actor_id,
        now,
        max_attempts,
        production_enabled,
    ):
        ad, order, receipt, approvals, _ = await self._readiness(
            organization_id,
            advertisement_id,
            channel_id,
            reservation_id,
            content_version_id,
            scheduled_at,
            now,
        )
        existing = await self.session.scalar(
            select(PublicationJobRecord)
            .where(
                PublicationJobRecord.advertisement_id == advertisement_id,
                PublicationJobRecord.channel_id == channel_id,
            )
            .with_for_update()
        )
        if existing:
            if (existing.reservation_id, existing.content_version_id, existing.scheduled_at) != (
                reservation_id,
                content_version_id,
                scheduled_at,
            ):
                raise ApplicationError(
                    "PUBLICATION_ALREADY_SCHEDULED",
                    "Use the authorized reschedule transition.",
                    409,
                )
            return self._job(existing)
        row = PublicationJobRecord(
            organization_id=organization_id,
            advertisement_id=advertisement_id,
            channel_id=channel_id,
            reservation_id=reservation_id,
            content_version_id=content_version_id,
            scheduled_at=scheduled_at,
            state="PENDING",
            delivery_mode="PRODUCTION" if production_enabled else "SANDBOX",
            readiness_evidence={
                "payment_receipt_id": str(receipt.id),
                "approval_ids": sorted(str(a.id) for a in approvals),
                "reservation_id": str(reservation_id),
                "content_version_id": str(content_version_id),
                "order_version": order.version,
                "checked_at": now.isoformat(),
                "production_enabled": production_enabled,
            },
            readiness_version=1,
            generation=1,
            attempt_count=0,
            max_attempts=max_attempts,
            next_attempt_at=scheduled_at,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        await self.session.flush()
        self._transition(row, None, "PENDING", actor_id, "READINESS_VALIDATED", now)
        self._outbox(row, scheduled_at, now)
        return self._job(row)

    async def cancel_job(self, organization_id, job_id, actor_id, reason, now):
        row = await self._job_locked(organization_id, job_id)
        if row.state == "CANCELLED":
            return self._job(row)
        if row.state in {"PUBLISHED", "DEAD_LETTER", "PUBLISHING", "RECONCILING"}:
            raise ApplicationError(
                "PUBLICATION_CANNOT_CANCEL", "Publication can no longer be cancelled safely.", 409
            )
        old, row.state, row.updated_at = row.state, "CANCELLED", now
        self._transition(row, old, row.state, actor_id, reason, now)
        return self._job(row)

    async def reschedule_job(self, organization_id, job_id, scheduled_at, actor_id, reason, now):
        row = await self._job_locked(organization_id, job_id)
        if row.state not in {"PENDING", "RETRY_WAIT"}:
            raise ApplicationError(
                "PUBLICATION_CANNOT_RESCHEDULE",
                "Publication cannot be rescheduled in its current state.",
                409,
            )
        await self._readiness(
            organization_id,
            row.advertisement_id,
            row.channel_id,
            row.reservation_id,
            row.content_version_id,
            scheduled_at,
            now,
        )
        old = row.state
        row.scheduled_at = row.next_attempt_at = scheduled_at
        row.state, row.generation, row.updated_at = "PENDING", row.generation + 1, now
        self._transition(row, old, row.state, actor_id, reason, now)
        self._outbox(row, scheduled_at, now)
        return self._job(row)

    async def due_outbox_ids(self, now, limit):
        return tuple(
            (
                await self.session.scalars(
                    select(PublishingOutboxRecord.id)
                    .where(
                        PublishingOutboxRecord.state == "PENDING",
                        PublishingOutboxRecord.available_at <= now,
                    )
                    .order_by(PublishingOutboxRecord.available_at)
                    .limit(limit)
                )
            ).all()
        )

    async def mark_outbox_dispatched(self, outbox_id, now):
        row = await self.session.scalar(
            select(PublishingOutboxRecord)
            .where(PublishingOutboxRecord.id == outbox_id)
            .with_for_update(skip_locked=True)
        )
        if row is None or row.state != "PENDING":
            return None
        row.state, row.dispatched_at = "DISPATCHED", now
        return row.job_id

    async def authorize_delivery(self, job_id, now):
        row = await self.session.scalar(
            select(PublicationJobRecord)
            .where(PublicationJobRecord.id == job_id)
            .with_for_update(skip_locked=True)
        )
        if row is None or row.state not in {"PENDING", "RETRY_WAIT"} or row.next_attempt_at > now:
            return None
        try:
            await self._readiness(
                row.organization_id,
                row.advertisement_id,
                row.channel_id,
                row.reservation_id,
                row.content_version_id,
                row.scheduled_at,
                now,
                require_future=False,
            )
        except ApplicationError as exc:
            old, row.state, row.last_error_code, row.updated_at = (
                row.state,
                "DEAD_LETTER",
                exc.code,
                now,
            )
            self._transition(row, old, row.state, None, exc.code, now)
            return None
        row.attempt_count += 1
        old, row.state, row.updated_at = row.state, "PUBLISHING", now
        self._transition(row, old, row.state, None, "DELIVERY_AUTHORIZED", now)
        self.session.add(
            PublicationAttemptRecord(
                organization_id=row.organization_id,
                job_id=row.id,
                attempt_number=row.attempt_count,
                outcome="STARTED",
                started_at=now,
            )
        )
        content = await self.session.get(AdvertisementContentVersionRecord, row.content_version_id)
        assert content is not None
        return PublicationCommand(
            row.id,
            row.organization_id,
            row.channel_id,
            content.body,
            f"publication:{row.id}",
            DeliveryMode(row.delivery_mode),
            row.attempt_count,
        )

    async def record_success(self, job_id, external_id, now):
        row = await self._job_by_id_locked(job_id)
        if row.state == "PUBLISHED":
            if row.external_publication_id != external_id:
                raise ApplicationError(
                    "PUBLICATION_RESULT_CONFLICT", "Conflicting publication result.", 409
                )
            return
        if row.state != "PUBLISHING":
            return
        old, row.state, row.external_publication_id, row.updated_at = (
            row.state,
            "PUBLISHED",
            external_id,
            now,
        )
        await self._finish_attempt(row, "SUCCEEDED", now, external_id=external_id)
        self._transition(row, old, row.state, None, "PLATFORM_CONFIRMED", now)

    async def record_failure(self, job_id, kind, code, now, retry_at):
        row = await self._job_by_id_locked(job_id)
        if row.state != "PUBLISHING":
            return
        terminal = kind == "PERMANENT" or row.attempt_count >= row.max_attempts
        new = "RECONCILING" if kind == "AMBIGUOUS" else "DEAD_LETTER" if terminal else "RETRY_WAIT"
        old, row.state, row.last_error_code, row.updated_at = row.state, new, code, now
        row.next_attempt_at = retry_at or now
        await self._finish_attempt(row, kind, now, error_code=code)
        self._transition(row, old, new, None, code, now)
        if new == "RETRY_WAIT" and retry_at is not None:
            self._outbox(row, retry_at, now, suffix=f"attempt-{row.attempt_count + 1}")

    async def reconciliation_command(self, job_id):
        row = await self.session.scalar(
            select(PublicationJobRecord)
            .where(
                PublicationJobRecord.id == job_id,
                PublicationJobRecord.state.in_(("PUBLISHING", "RECONCILING")),
            )
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        row.state = "RECONCILING"
        content = await self.session.get(AdvertisementContentVersionRecord, row.content_version_id)
        assert content is not None
        return PublicationCommand(
            row.id,
            row.organization_id,
            row.channel_id,
            content.body,
            f"publication:{row.id}",
            DeliveryMode(row.delivery_mode),
            row.attempt_count,
        )

    async def record_reconciliation(self, job_id, external_id, now, retry_at):
        row = await self._job_by_id_locked(job_id)
        if row.state != "RECONCILING":
            return
        old = row.state
        if external_id:
            row.state, row.external_publication_id = "PUBLISHED", external_id
            self._transition(row, old, row.state, None, "RECONCILED_FOUND", now)
        else:
            row.state, row.last_error_code = "DEAD_LETTER", "AMBIGUOUS_NOT_FOUND"
            self._transition(row, old, row.state, None, "AMBIGUOUS_NOT_FOUND", now)
        row.updated_at = now

    async def jobs_requiring_reconciliation(self, now, limit):
        return tuple(
            (
                await self.session.scalars(
                    select(PublicationJobRecord.id)
                    .where(
                        PublicationJobRecord.state.in_(("PUBLISHING", "RECONCILING")),
                        PublicationJobRecord.next_attempt_at <= now,
                    )
                    .limit(limit)
                )
            ).all()
        )

    async def list_dead_letters(self, organization_id):
        rows = (
            await self.session.scalars(
                select(PublicationJobRecord)
                .where(
                    PublicationJobRecord.organization_id == organization_id,
                    PublicationJobRecord.state == "DEAD_LETTER",
                )
                .order_by(PublicationJobRecord.updated_at.desc())
            )
        ).all()
        return tuple(self._job(row) for row in rows)

    async def _job_locked(self, organization_id, job_id):
        row = await self.session.scalar(
            select(PublicationJobRecord)
            .where(
                PublicationJobRecord.id == job_id,
                PublicationJobRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if row is None:
            raise ApplicationError(
                "PUBLICATION_JOB_NOT_FOUND", "Publication job was not found.", 404
            )
        return row

    async def _job_by_id_locked(self, job_id):
        row = await self.session.scalar(
            select(PublicationJobRecord).where(PublicationJobRecord.id == job_id).with_for_update()
        )
        if row is None:
            raise ApplicationError(
                "PUBLICATION_JOB_NOT_FOUND", "Publication job was not found.", 404
            )
        return row

    async def _finish_attempt(self, row, outcome, now, error_code=None, external_id=None):
        attempt = await self.session.scalar(
            select(PublicationAttemptRecord)
            .where(
                PublicationAttemptRecord.job_id == row.id,
                PublicationAttemptRecord.attempt_number == row.attempt_count,
            )
            .with_for_update()
        )
        if attempt:
            (
                attempt.outcome,
                attempt.error_code,
                attempt.external_publication_id,
                attempt.finished_at,
            ) = outcome, error_code, external_id, now

    def _outbox(self, row, available_at, now, suffix=None):
        key = suffix or f"generation-{row.generation}"
        self.session.add(
            PublishingOutboxRecord(
                organization_id=row.organization_id,
                job_id=row.id,
                payload={"job_id": str(row.id)},
                state="PENDING",
                available_at=available_at,
                idempotency_key=f"publication:{row.id}:{key}",
                created_at=now,
            )
        )

    def _transition(self, row, old, new, actor_id, reason, now):
        self.session.add(
            PublicationTransitionRecord(
                organization_id=row.organization_id,
                job_id=row.id,
                from_state=old,
                to_state=new,
                actor_user_id=actor_id,
                reason=reason,
                occurred_at=now,
            )
        )
        self.session.add(
            AuditEventRecord(
                organization_id=row.organization_id,
                actor_user_id=actor_id,
                event_type="PUBLICATION_TRANSITIONED",
                outcome="SUCCESS",
                target_type="publication_job",
                target_id=row.id,
                details={"from": old, "to": new, "reason": reason},
            )
        )

    @staticmethod
    def _advertisement(row):
        return AdvertisementView(
            row.id, row.order_id, AdvertisementState(row.state), row.current_content_version_id
        )

    @staticmethod
    def _content(row):
        return ContentVersionView(
            row.id, row.advertisement_id, row.version, ContentState(row.state), row.body
        )

    @staticmethod
    def _job(row):
        return PublicationJobView(
            row.id,
            row.advertisement_id,
            row.channel_id,
            row.reservation_id,
            row.content_version_id,
            row.scheduled_at,
            PublicationState(row.state),
            DeliveryMode(row.delivery_mode),
            row.attempt_count,
            row.max_attempts,
            row.next_attempt_at,
            row.external_publication_id,
            row.last_error_code,
        )


class SqlAlchemyPublishingUnitOfWorkFactory:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._factory = session_factory

    def __call__(self) -> SqlAlchemyPublishingUnitOfWork:
        return SqlAlchemyPublishingUnitOfWork(self._factory)
