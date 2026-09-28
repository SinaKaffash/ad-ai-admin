from collections.abc import Callable
from datetime import datetime
from typing import Protocol, Self
from uuid import UUID

from ad_ops.domains.audit.entities import AuditEvent
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.inventory.entities import (
    BlockView,
    HoldView,
    ReservationView,
    SlotCalendarView,
    SlotView,
)


class InventoryUnitOfWork(Protocol):
    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...
    async def has_permission(
        self, organization_id: UUID, user_id: UUID, permission: Permission, channel_id: UUID
    ) -> bool: ...
    async def channel_for_slot(self, organization_id: UUID, slot_id: UUID) -> UUID: ...
    async def channel_for_hold(self, organization_id: UUID, hold_id: UUID) -> UUID: ...
    async def create_slot(
        self, organization_id: UUID, channel_id: UUID, starts_at: datetime, ends_at: datetime
    ) -> SlotView: ...
    async def availability(
        self,
        organization_id: UUID,
        channel_id: UUID,
        starts_at: datetime,
        ends_at: datetime,
        now: datetime,
    ) -> tuple[SlotView, ...]: ...
    async def list_slots(
        self,
        organization_id: UUID,
        channel_id: UUID,
        starts_at: datetime,
        ends_at: datetime,
        now: datetime,
    ) -> tuple[SlotCalendarView, ...]: ...
    async def create_hold(
        self,
        organization_id: UUID,
        slot_id: UUID,
        holder_reference: UUID,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        expires_at: datetime,
    ) -> HoldView: ...
    async def release_hold(
        self, organization_id: UUID, hold_id: UUID, now: datetime
    ) -> HoldView: ...
    async def reserve(
        self,
        organization_id: UUID,
        hold_id: UUID,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
    ) -> ReservationView: ...
    async def block(
        self,
        organization_id: UUID,
        slot_id: UUID,
        reason: str,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
    ) -> BlockView: ...
    async def channel_for_block(self, organization_id: UUID, block_id: UUID) -> UUID: ...
    async def release_block(
        self, organization_id: UUID, block_id: UUID, now: datetime
    ) -> BlockView: ...
    async def append_audit(self, event: AuditEvent) -> None: ...
    async def commit(self) -> None: ...


InventoryUnitOfWorkFactory = Callable[[], InventoryUnitOfWork]
