# mypy: disable-error-code="no-untyped-def,no-untyped-call,no-any-return,assignment"
import uuid
from datetime import datetime
from typing import Any, Self

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    exists,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from ad_ops.domains.audit.entities import AuditEvent
from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.persistence import ChannelRecord
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    ResourceAssignmentRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
)
from ad_ops.domains.inventory.entities import (
    BlockState,
    BlockView,
    ClaimType,
    HoldState,
    HoldView,
    ReservationState,
    ReservationView,
    SlotCalendarView,
    SlotState,
    SlotView,
)
from ad_ops.domains.inventory.rules import (
    effective_hold_state,
    require_open_slot,
    require_reservable_hold,
)
from ad_ops.infrastructure.database import Base, SessionFactory
from ad_ops.shared.errors import ApplicationError


class InventorySlotRecord(Base):
    __tablename__ = "inventory_slots"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "channel_id", "starts_at", "ends_at"),
        CheckConstraint("ends_at > starts_at", name="ck_inventory_slots_interval"),
        CheckConstraint("state IN ('OPEN', 'RETIRED')", name="ck_inventory_slots_state"),
        ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_inventory_slots_search", "organization_id", "channel_id", "starts_at", "ends_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SlotHoldRecord(Base):
    __tablename__ = "slot_holds"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint(
            "state IN ('ACTIVE', 'RELEASED', 'EXPIRED', 'CONVERTED')", name="ck_slot_holds_state"
        ),
        ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_slot_holds_expiry", "state", "expires_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    slot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    holder_reference: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    converted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SlotReservationRecord(Base):
    __tablename__ = "slot_reservations"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("hold_id"),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint("state IN ('ACTIVE', 'CANCELLED')", name="ck_slot_reservations_state"),
        ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["hold_id", "organization_id"],
            ["slot_holds.id", "slot_holds.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    slot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    hold_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    holder_reference: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SlotBlockRecord(Base):
    __tablename__ = "slot_blocks"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint("state IN ('ACTIVE', 'RELEASED')", name="ck_slot_blocks_state"),
        ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    slot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SlotClaimRecord(Base):
    __tablename__ = "slot_claims"
    __table_args__ = (
        CheckConstraint(
            "claim_type IN ('HOLD', 'RESERVATION', 'BLOCK')", name="ck_slot_claims_type"
        ),
        ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "claim_type", "claim_id"),
    )
    slot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    claim_type: Mapped[str] = mapped_column(String(16), nullable=False)
    claim_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SqlAlchemyInventoryUnitOfWork:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._factory = session_factory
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

    async def has_permission(
        self,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        permission: Permission,
        channel_id: uuid.UUID,
    ) -> bool:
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
        return bool(await self.session.scalar(select(or_(org, scoped))))

    async def channel_for_slot(self, organization_id: uuid.UUID, slot_id: uuid.UUID) -> uuid.UUID:
        value = await self.session.scalar(
            select(InventorySlotRecord.channel_id).where(
                InventorySlotRecord.id == slot_id,
                InventorySlotRecord.organization_id == organization_id,
            )
        )
        if value is None:
            raise ApplicationError("SLOT_NOT_FOUND", "Slot was not found.", 404)
        return value

    async def channel_for_hold(self, organization_id: uuid.UUID, hold_id: uuid.UUID) -> uuid.UUID:
        value = await self.session.scalar(
            select(InventorySlotRecord.channel_id)
            .join(SlotHoldRecord, SlotHoldRecord.slot_id == InventorySlotRecord.id)
            .where(SlotHoldRecord.id == hold_id, SlotHoldRecord.organization_id == organization_id)
        )
        if value is None:
            raise ApplicationError("HOLD_NOT_FOUND", "Hold was not found.", 404)
        return value

    async def channel_for_block(self, organization_id: uuid.UUID, block_id: uuid.UUID) -> uuid.UUID:
        value = await self.session.scalar(
            select(InventorySlotRecord.channel_id)
            .join(SlotBlockRecord, SlotBlockRecord.slot_id == InventorySlotRecord.id)
            .where(
                SlotBlockRecord.id == block_id, SlotBlockRecord.organization_id == organization_id
            )
        )
        if value is None:
            raise ApplicationError("BLOCK_NOT_FOUND", "Block was not found.", 404)
        return value

    async def create_slot(
        self,
        organization_id: uuid.UUID,
        channel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
    ) -> SlotView:
        channel = await self.session.scalar(
            select(ChannelRecord).where(
                ChannelRecord.id == channel_id,
                ChannelRecord.organization_id == organization_id,
                ChannelRecord.state == "ACTIVE",
            )
        )
        if channel is None:
            raise ApplicationError("CHANNEL_NOT_FOUND", "Channel was not found.", 404)
        existing = await self.session.scalar(
            select(InventorySlotRecord).where(
                InventorySlotRecord.organization_id == organization_id,
                InventorySlotRecord.channel_id == channel_id,
                InventorySlotRecord.starts_at == starts_at,
                InventorySlotRecord.ends_at == ends_at,
            )
        )
        if existing is not None:
            return self._slot(existing, True)
        row = InventorySlotRecord(
            organization_id=organization_id,
            channel_id=channel_id,
            starts_at=starts_at,
            ends_at=ends_at,
        )
        self.session.add(row)
        await self.session.flush()
        return self._slot(row, True)

    async def availability(
        self,
        organization_id: uuid.UUID,
        channel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        now: datetime,
    ) -> tuple[SlotView, ...]:
        slots = (
            await self.session.scalars(
                select(InventorySlotRecord)
                .where(
                    InventorySlotRecord.organization_id == organization_id,
                    InventorySlotRecord.channel_id == channel_id,
                    InventorySlotRecord.state == "OPEN",
                    InventorySlotRecord.starts_at >= starts_at,
                    InventorySlotRecord.ends_at <= ends_at,
                )
                .order_by(InventorySlotRecord.starts_at)
            )
        ).all()
        result = []
        for slot in slots:
            claim = await self.session.get(SlotClaimRecord, slot.id)
            available = claim is None
            if claim is not None and claim.claim_type == "HOLD":
                hold = await self.session.get(SlotHoldRecord, claim.claim_id)
                available = hold is not None and hold.state == "ACTIVE" and hold.expires_at <= now
            result.append(self._slot(slot, available))
        return tuple(result)

    async def list_slots(
        self,
        organization_id: uuid.UUID,
        channel_id: uuid.UUID,
        starts_at: datetime,
        ends_at: datetime,
        now: datetime,
    ) -> tuple[SlotCalendarView, ...]:
        slots = (
            await self.session.scalars(
                select(InventorySlotRecord)
                .where(
                    InventorySlotRecord.organization_id == organization_id,
                    InventorySlotRecord.channel_id == channel_id,
                    InventorySlotRecord.starts_at < ends_at,
                    InventorySlotRecord.ends_at > starts_at,
                )
                .order_by(InventorySlotRecord.starts_at)
            )
        ).all()
        result: list[SlotCalendarView] = []
        for slot in slots:
            claim = await self.session.get(SlotClaimRecord, slot.id)
            if claim is not None and claim.claim_type == "HOLD":
                await self._clear_expired_claim(slot, now)
                claim = await self.session.get(SlotClaimRecord, slot.id)
            hold = (
                await self.session.get(SlotHoldRecord, claim.claim_id)
                if claim and claim.claim_type == "HOLD"
                else None
            )
            block = (
                await self.session.get(SlotBlockRecord, claim.claim_id)
                if claim and claim.claim_type == "BLOCK"
                else None
            )
            result.append(
                SlotCalendarView(
                    slot.id,
                    slot.channel_id,
                    slot.starts_at,
                    slot.ends_at,
                    SlotState(slot.state),
                    slot.revision,
                    claim is None and slot.state == "OPEN",
                    ClaimType(claim.claim_type) if claim else None,
                    claim.claim_id if claim else None,
                    hold.expires_at if hold else None,
                    block.reason if block else None,
                )
            )
        return tuple(result)

    async def create_hold(
        self,
        organization_id: uuid.UUID,
        slot_id: uuid.UUID,
        holder_reference: uuid.UUID,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        expires_at: datetime,
    ) -> HoldView:
        existing = await self._idempotent(
            SlotHoldRecord, organization_id, idempotency_key, request_hash
        )
        if existing is not None:
            return self._hold(existing)
        slot = await self._slot_locked(organization_id, slot_id)
        require_open_slot(SlotState(slot.state))
        await self._clear_expired_claim(slot, now)
        existing = await self._idempotent(
            SlotHoldRecord, organization_id, idempotency_key, request_hash
        )
        if existing is not None:
            return self._hold(existing)
        if await self.session.get(SlotClaimRecord, slot.id) is not None:
            raise ApplicationError("SLOT_UNAVAILABLE", "The slot is no longer available.", 409)
        row = SlotHoldRecord(
            organization_id=organization_id,
            slot_id=slot_id,
            holder_reference=holder_reference,
            expires_at=expires_at,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        await self.session.flush()
        self.session.add(
            SlotClaimRecord(
                slot_id=slot.id, organization_id=organization_id, claim_type="HOLD", claim_id=row.id
            )
        )
        await self.session.flush()
        return self._hold(row)

    async def release_hold(
        self, organization_id: uuid.UUID, hold_id: uuid.UUID, now: datetime
    ) -> HoldView:
        hold = await self._hold_unlocked(organization_id, hold_id)
        await self._slot_locked(organization_id, hold.slot_id)
        hold = await self._hold_locked(organization_id, hold_id)
        state = effective_hold_state(HoldState(hold.state), hold.expires_at, now)
        if state is HoldState.CONVERTED:
            raise ApplicationError(
                "HOLD_ALREADY_CONVERTED", "A reserved hold cannot be released.", 409
            )
        if state is HoldState.ACTIVE:
            hold.state = "RELEASED"
            hold.released_at = now
        elif state is HoldState.EXPIRED and hold.state == "ACTIVE":
            hold.state = "EXPIRED"
        await self._delete_claim(hold.slot_id, "HOLD", hold.id)
        await self.session.flush()
        return self._hold(hold)

    async def reserve(
        self,
        organization_id: uuid.UUID,
        hold_id: uuid.UUID,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
    ) -> ReservationView:
        existing = await self._idempotent(
            SlotReservationRecord, organization_id, idempotency_key, request_hash
        )
        if existing is not None:
            return self._reservation(existing)
        hold = await self._hold_unlocked(organization_id, hold_id)
        await self._slot_locked(organization_id, hold.slot_id)
        hold = await self._hold_locked(organization_id, hold_id)
        prior = await self.session.scalar(
            select(SlotReservationRecord).where(SlotReservationRecord.hold_id == hold.id)
        )
        if prior is not None:
            return self._reservation(prior)
        state = effective_hold_state(HoldState(hold.state), hold.expires_at, now)
        if state is HoldState.EXPIRED and hold.state == "ACTIVE":
            hold.state = "EXPIRED"
            await self._delete_claim(hold.slot_id, "HOLD", hold.id)
        require_reservable_hold(state)
        claim = await self.session.get(SlotClaimRecord, hold.slot_id)
        if claim is None or claim.claim_type != "HOLD" or claim.claim_id != hold.id:
            raise ApplicationError("HOLD_NOT_ACTIVE", "The hold does not own the slot.", 409)
        row = SlotReservationRecord(
            organization_id=organization_id,
            slot_id=hold.slot_id,
            hold_id=hold.id,
            holder_reference=hold.holder_reference,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        await self.session.flush()
        hold.state = "CONVERTED"
        hold.converted_at = now
        claim.claim_type = "RESERVATION"
        claim.claim_id = row.id
        await self.session.flush()
        return self._reservation(row)

    async def block(
        self,
        organization_id: uuid.UUID,
        slot_id: uuid.UUID,
        reason: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
    ) -> BlockView:
        existing = await self._idempotent(
            SlotBlockRecord, organization_id, idempotency_key, request_hash
        )
        if existing is not None:
            return self._block(existing)
        slot = await self._slot_locked(organization_id, slot_id)
        require_open_slot(SlotState(slot.state))
        await self._clear_expired_claim(slot, now)
        if await self.session.get(SlotClaimRecord, slot.id) is not None:
            raise ApplicationError("SLOT_UNAVAILABLE", "The slot is no longer available.", 409)
        row = SlotBlockRecord(
            organization_id=organization_id,
            slot_id=slot.id,
            reason=reason,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self.session.add(row)
        await self.session.flush()
        self.session.add(
            SlotClaimRecord(
                slot_id=slot.id,
                organization_id=organization_id,
                claim_type="BLOCK",
                claim_id=row.id,
            )
        )
        await self.session.flush()
        return self._block(row)

    async def release_block(
        self, organization_id: uuid.UUID, block_id: uuid.UUID, now: datetime
    ) -> BlockView:
        block = await self.session.scalar(
            select(SlotBlockRecord)
            .where(
                SlotBlockRecord.id == block_id, SlotBlockRecord.organization_id == organization_id
            )
            .with_for_update()
        )
        if block is None:
            raise ApplicationError("BLOCK_NOT_FOUND", "Block was not found.", 404)
        await self._slot_locked(organization_id, block.slot_id)
        if block.state == "ACTIVE":
            block.state = "RELEASED"
            await self._delete_claim(block.slot_id, "BLOCK", block.id)
            await self.session.flush()
        return self._block(block)

    async def append_audit(self, event: AuditEvent) -> None:
        values: dict[str, Any] = {
            "organization_id": event.organization_id,
            "actor_user_id": event.actor_user_id,
            "event_type": event.event_type,
            "outcome": event.outcome,
            "target_type": event.target_type,
            "target_id": event.target_id,
            "correlation_id": event.correlation_id,
            "identifier_hash": event.identifier_hash,
            "details": event.details,
        }
        if event.occurred_at is not None:
            values["occurred_at"] = event.occurred_at
        self.session.add(AuditEventRecord(**values))

    async def _slot_locked(self, organization_id, slot_id):
        row = await self.session.scalar(
            select(InventorySlotRecord)
            .where(
                InventorySlotRecord.id == slot_id,
                InventorySlotRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if row is None:
            raise ApplicationError("SLOT_NOT_FOUND", "Slot was not found.", 404)
        return row

    async def _hold_locked(self, organization_id, hold_id):
        row = await self.session.scalar(
            select(SlotHoldRecord)
            .where(SlotHoldRecord.id == hold_id, SlotHoldRecord.organization_id == organization_id)
            .with_for_update()
        )
        if row is None:
            raise ApplicationError("HOLD_NOT_FOUND", "Hold was not found.", 404)
        return row

    async def _hold_unlocked(self, organization_id, hold_id):
        row = await self.session.scalar(
            select(SlotHoldRecord).where(
                SlotHoldRecord.id == hold_id,
                SlotHoldRecord.organization_id == organization_id,
            )
        )
        if row is None:
            raise ApplicationError("HOLD_NOT_FOUND", "Hold was not found.", 404)
        return row

    async def _clear_expired_claim(self, slot, now):
        claim = await self.session.get(SlotClaimRecord, slot.id)
        if claim is not None and claim.claim_type == "HOLD":
            hold = await self.session.get(SlotHoldRecord, claim.claim_id)
            if (
                hold is not None
                and effective_hold_state(HoldState(hold.state), hold.expires_at, now)
                is HoldState.EXPIRED
            ):
                hold.state = "EXPIRED"
                await self.session.delete(claim)
                await self.session.flush()

    async def _delete_claim(self, slot_id, claim_type, claim_id):
        claim = await self.session.get(SlotClaimRecord, slot_id)
        if claim is not None and claim.claim_type == claim_type and claim.claim_id == claim_id:
            await self.session.delete(claim)

    async def _idempotent(self, model, organization_id, key, request_hash):
        row = await self.session.scalar(
            select(model).where(
                model.organization_id == organization_id, model.idempotency_key == key
            )
        )
        if row is not None and row.request_hash != request_hash:
            raise ApplicationError(
                "IDEMPOTENCY_KEY_REUSED",
                "The idempotency key was used for a different request.",
                409,
            )
        return row

    def _slot(self, row, available):
        return SlotView(
            row.id,
            row.channel_id,
            row.starts_at,
            row.ends_at,
            SlotState(row.state),
            row.revision,
            available,
        )

    def _hold(self, row):
        return HoldView(
            row.id,
            row.slot_id,
            row.holder_reference,
            HoldState(row.state),
            row.expires_at,
            row.created_at,
        )

    def _reservation(self, row):
        return ReservationView(
            row.id,
            row.slot_id,
            row.hold_id,
            row.holder_reference,
            ReservationState(row.state),
            row.created_at,
        )

    def _block(self, row):
        return BlockView(row.id, row.slot_id, row.reason, BlockState(row.state), row.created_at)


class SqlAlchemyInventoryUnitOfWorkFactory:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._factory = session_factory

    def __call__(self) -> SqlAlchemyInventoryUnitOfWork:
        return SqlAlchemyInventoryUnitOfWork(self._factory)
