# mypy: disable-error-code="arg-type,return-value,no-untyped-def,var-annotated"
from datetime import UTC, datetime
from typing import Self
from uuid import UUID, uuid4

import pytest

from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.inventory.entities import HoldState, HoldView
from ad_ops.domains.inventory.service import InventoryService
from ad_ops.shared.errors import ApplicationError
from tests.fakes import principal


class FakeInventoryUow:
    def __init__(self) -> None:
        self.allowed = False
        self.channel_id = uuid4()
        self.slot_id = uuid4()
        self.seen_org: UUID | None = None
        self.events = []
        self.commits = 0
        self.hold: HoldView | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def has_permission(
        self, organization_id: UUID, user_id: UUID, permission: Permission, channel_id: UUID
    ) -> bool:
        self.seen_org = organization_id
        return self.allowed

    async def channel_for_slot(self, organization_id: UUID, slot_id: UUID) -> UUID:
        self.seen_org = organization_id
        if slot_id != self.slot_id:
            raise ApplicationError("SLOT_NOT_FOUND", "Slot was not found.", 404)
        return self.channel_id

    async def create_hold(
        self,
        organization_id: UUID,
        slot_id: UUID,
        holder_reference: UUID,
        idempotency_key: str,
        request_hash: str,
        now: datetime,
        expires_at: datetime,
    ) -> HoldView:
        self.seen_org = organization_id
        if self.hold is None:
            self.hold = HoldView(
                uuid4(), slot_id, holder_reference, HoldState.ACTIVE, expires_at, now
            )
        return self.hold

    async def append_audit(self, event) -> None:
        self.events.append(event)

    async def commit(self) -> None:
        self.commits += 1


@pytest.mark.asyncio
async def test_hold_requires_permission_and_uses_principal_tenant() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    uow = FakeInventoryUow()
    actor = principal()
    service = InventoryService(lambda: uow, 300, lambda: now)
    with pytest.raises(ApplicationError) as denied:
        await service.hold(actor, uow.slot_id, uuid4(), "request-1", "corr")
    assert denied.value.code == "PERMISSION_DENIED"
    assert uow.seen_org == actor.organization_id


@pytest.mark.asyncio
async def test_duplicate_hold_retry_returns_same_result_and_audits() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    uow = FakeInventoryUow()
    uow.allowed = True
    actor = principal()
    holder = uuid4()
    service = InventoryService(lambda: uow, 300, lambda: now)
    first = await service.hold(actor, uow.slot_id, holder, "request-1", "corr-1")
    second = await service.hold(actor, uow.slot_id, holder, "request-1", "corr-2")
    assert first.id == second.id
    assert uow.commits == 2
    assert all(event.organization_id == actor.organization_id for event in uow.events)


@pytest.mark.asyncio
async def test_cross_tenant_slot_identifier_is_hidden() -> None:
    uow = FakeInventoryUow()
    uow.allowed = True
    with pytest.raises(ApplicationError) as missing:
        await InventoryService(lambda: uow, 300).hold(principal(), uuid4(), uuid4(), "key", "corr")
    assert missing.value.code == "SLOT_NOT_FOUND"
