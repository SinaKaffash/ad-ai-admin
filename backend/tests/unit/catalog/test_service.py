# mypy: disable-error-code="arg-type,return-value,no-untyped-def,var-annotated"
from typing import Self
from uuid import UUID, uuid4

import pytest

from ad_ops.domains.catalog.entities import AccountView, LifecycleState, PlanHistory
from ad_ops.domains.catalog.service import CatalogService
from ad_ops.domains.identity.permissions import Permission
from ad_ops.shared.errors import ApplicationError
from tests.fakes import principal


class FakeCatalogUow:
    def __init__(self) -> None:
        self.allowed = False
        self.channel_id = uuid4()
        self.plan_id = uuid4()
        self.seen_organization: UUID | None = None
        self.events = []
        self.commits = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def has_permission(
        self,
        organization_id: UUID,
        user_id: UUID,
        permission: Permission,
        channel_id: UUID | None = None,
    ) -> bool:
        self.seen_organization = organization_id
        return self.allowed

    async def channel_for_plan(self, organization_id: UUID, plan_id: UUID) -> UUID:
        self.seen_organization = organization_id
        if plan_id != self.plan_id:
            raise ApplicationError("PLAN_NOT_FOUND", "Plan was not found.", 404)
        return self.channel_id

    async def history(self, organization_id: UUID, plan_id: UUID) -> PlanHistory:
        self.seen_organization = organization_id
        return PlanHistory(plan_id, self.channel_id, "PLAN", LifecycleState.ACTIVE, 1, ())

    async def create_account(self, organization_id: UUID, name: str) -> AccountView:
        self.seen_organization = organization_id
        return AccountView(uuid4(), name, "TELEGRAM_BUSINESS", LifecycleState.ACTIVE, 1)

    async def append_audit(self, event) -> None:
        self.events.append(event)

    async def commit(self) -> None:
        self.commits += 1


@pytest.mark.asyncio
async def test_history_requires_scoped_permission_and_uses_principal_tenant() -> None:
    uow = FakeCatalogUow()
    actor = principal()
    service = CatalogService(lambda: uow)
    with pytest.raises(ApplicationError) as denied:
        await service.history(actor, uow.plan_id)
    assert denied.value.code == "PERMISSION_DENIED"
    assert uow.seen_organization == actor.organization_id
    uow.allowed = True
    result = await service.history(actor, uow.plan_id)
    assert result.channel_id == uow.channel_id


@pytest.mark.asyncio
async def test_cross_tenant_plan_identifier_is_hidden() -> None:
    uow = FakeCatalogUow()
    uow.allowed = True
    actor = principal()
    with pytest.raises(ApplicationError) as missing:
        await CatalogService(lambda: uow).history(actor, uuid4())
    assert missing.value.code == "PLAN_NOT_FOUND"


@pytest.mark.asyncio
async def test_consequential_create_is_authorized_audited_and_atomic() -> None:
    uow = FakeCatalogUow()
    uow.allowed = True
    actor = principal()

    result = await CatalogService(lambda: uow).create_account(actor, "Sales account", "request-1")

    assert result.platform == "TELEGRAM_BUSINESS"
    assert uow.seen_organization == actor.organization_id
    assert uow.events[-1].event_type == "ACCOUNT_CREATED"
    assert uow.commits == 1
