import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from ad_ops.domains.audit.entities import AuditEvent
from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.inventory.entities import (
    BlockView,
    HoldView,
    IntervalAvailabilityView,
    ReservationView,
    SlotCalendarView,
    SlotView,
)
from ad_ops.domains.inventory.ports import InventoryUnitOfWork, InventoryUnitOfWorkFactory
from ad_ops.domains.inventory.rules import validate_interval
from ad_ops.shared.errors import ApplicationError, permission_denied

Clock = Callable[[], datetime]


class InventoryService:
    def __init__(
        self,
        uow_factory: InventoryUnitOfWorkFactory,
        hold_ttl_seconds: int,
        clock: Clock | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._hold_ttl = timedelta(seconds=hold_ttl_seconds)
        self._clock = clock or (lambda: datetime.now(UTC))

    async def create_slot(
        self,
        principal: Principal,
        channel_id: UUID,
        starts_at: datetime,
        ends_at: datetime,
        correlation_id: str,
    ) -> SlotView:
        validate_interval(starts_at, ends_at)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.INVENTORY_MANAGE, channel_id)
            result = await uow.create_slot(
                principal.organization_id, channel_id, starts_at, ends_at
            )
            await self._audit(
                uow, principal, "INVENTORY_SLOT_CREATED", "slot", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def availability(
        self, principal: Principal, channel_id: UUID, starts_at: datetime, ends_at: datetime
    ) -> tuple[SlotView, ...]:
        validate_interval(starts_at, ends_at)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.INVENTORY_READ, channel_id)
            return await uow.availability(
                principal.organization_id, channel_id, starts_at, ends_at, self._clock()
            )

    async def list_slots(
        self,
        principal: Principal,
        channel_id: UUID,
        starts_at: datetime,
        ends_at: datetime,
        correlation_id: str,
    ) -> tuple[SlotCalendarView, ...]:
        validate_interval(starts_at, ends_at)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.INVENTORY_READ, channel_id)
            result = await uow.list_slots(
                principal.organization_id, channel_id, starts_at, ends_at, self._clock()
            )
            await self._audit(
                uow, principal, "INVENTORY_SLOTS_VIEWED", "channel", channel_id, correlation_id
            )
            await uow.commit()
            return result

    async def interval_status(
        self,
        principal: Principal,
        channel_id: UUID,
        starts_at: datetime,
        ends_at: datetime,
        correlation_id: str,
    ) -> IntervalAvailabilityView:
        slots = await self.list_slots(
            principal, channel_id, starts_at, ends_at, correlation_id
        )
        covering = tuple(
            slot for slot in slots
            if slot.starts_at <= starts_at and slot.ends_at >= ends_at
        )
        if not slots:
            status = "UNREGISTERED"
        elif any(slot.available for slot in covering):
            status = "AVAILABLE"
        elif covering:
            slot = covering[0]
            status = (
                slot.claim_type.value
                if slot.claim_type is not None
                else "RETIRED" if slot.state.value == "RETIRED" else "UNAVAILABLE"
            )
        else:
            status = "PARTIAL"
        return IntervalAvailabilityView(channel_id, starts_at, ends_at, status, slots)

    async def hold(
        self,
        principal: Principal,
        slot_id: UUID,
        holder_reference: UUID,
        idempotency_key: str,
        correlation_id: str,
    ) -> HoldView:
        key = self._key(idempotency_key)
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_slot(principal.organization_id, slot_id)
            await self._require(uow, principal, Permission.INVENTORY_MANAGE, channel_id)
            now = self._clock()
            result = await uow.create_hold(
                principal.organization_id,
                slot_id,
                holder_reference,
                key,
                self._hash(slot_id, holder_reference),
                now,
                now + self._hold_ttl,
            )
            await self._audit(
                uow, principal, "INVENTORY_HOLD_CREATED", "hold", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def release(self, principal: Principal, hold_id: UUID, correlation_id: str) -> HoldView:
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_hold(principal.organization_id, hold_id)
            await self._require(uow, principal, Permission.INVENTORY_MANAGE, channel_id)
            result = await uow.release_hold(principal.organization_id, hold_id, self._clock())
            await self._audit(
                uow, principal, "INVENTORY_HOLD_RELEASED", "hold", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def reserve(
        self, principal: Principal, hold_id: UUID, idempotency_key: str, correlation_id: str
    ) -> ReservationView:
        key = self._key(idempotency_key)
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_hold(principal.organization_id, hold_id)
            await self._require(uow, principal, Permission.INVENTORY_MANAGE, channel_id)
            result = await uow.reserve(
                principal.organization_id, hold_id, key, self._hash(hold_id), self._clock()
            )
            await self._audit(
                uow, principal, "INVENTORY_RESERVED", "reservation", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def block(
        self,
        principal: Principal,
        slot_id: UUID,
        reason: str,
        idempotency_key: str,
        correlation_id: str,
    ) -> BlockView:
        key = self._key(idempotency_key)
        clean_reason = reason.strip()
        if not clean_reason:
            raise ApplicationError("INVALID_BLOCK_REASON", "Block reason must not be blank.", 422)
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_slot(principal.organization_id, slot_id)
            await self._require(uow, principal, Permission.INVENTORY_MANAGE, channel_id)
            result = await uow.block(
                principal.organization_id,
                slot_id,
                clean_reason,
                key,
                self._hash(slot_id, clean_reason),
                self._clock(),
            )
            await self._audit(
                uow, principal, "INVENTORY_SLOT_BLOCKED", "block", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def release_block(
        self, principal: Principal, block_id: UUID, correlation_id: str
    ) -> BlockView:
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_block(principal.organization_id, block_id)
            await self._require(uow, principal, Permission.INVENTORY_MANAGE, channel_id)
            result = await uow.release_block(principal.organization_id, block_id, self._clock())
            await self._audit(
                uow, principal, "INVENTORY_SLOT_BLOCK_RELEASED", "block", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def _require(
        self,
        uow: InventoryUnitOfWork,
        principal: Principal,
        permission: Permission,
        channel_id: UUID,
    ) -> None:
        if not await uow.has_permission(
            principal.organization_id, principal.user_id, permission, channel_id
        ):
            raise permission_denied()

    async def _audit(
        self,
        uow: InventoryUnitOfWork,
        principal: Principal,
        event_type: str,
        target_type: str,
        target_id: UUID,
        correlation_id: str,
    ) -> None:
        await uow.append_audit(
            AuditEvent(
                event_type=event_type,
                outcome="SUCCESS",
                organization_id=principal.organization_id,
                actor_user_id=principal.user_id,
                target_type=target_type,
                target_id=target_id,
                correlation_id=correlation_id,
            )
        )

    def _key(self, value: str) -> str:
        clean = value.strip()
        if not clean or len(clean) > 128:
            raise ApplicationError(
                "INVALID_IDEMPOTENCY_KEY", "A valid Idempotency-Key is required.", 422
            )
        return clean

    def _hash(self, *values: object) -> str:
        return hashlib.sha256("|".join(str(value) for value in values).encode()).hexdigest()
