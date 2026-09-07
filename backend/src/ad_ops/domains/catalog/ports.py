from collections.abc import Callable
from datetime import datetime
from typing import Protocol, Self
from uuid import UUID

from ad_ops.domains.audit.entities import AuditEvent
from ad_ops.domains.catalog.entities import (
    AccountView,
    ChannelView,
    DraftData,
    PlanHistory,
    PlanVersionView,
)
from ad_ops.domains.identity.permissions import Permission


class CatalogUnitOfWork(Protocol):
    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...
    async def has_permission(
        self,
        organization_id: UUID,
        user_id: UUID,
        permission: Permission,
        channel_id: UUID | None = None,
    ) -> bool: ...
    async def create_account(self, organization_id: UUID, name: str) -> AccountView: ...
    async def create_channel(
        self, organization_id: UUID, account_id: UUID, name: str
    ) -> ChannelView: ...
    async def update_channel(
        self,
        organization_id: UUID,
        channel_id: UUID,
        name: str | None,
        retire: bool,
        expected_revision: int,
    ) -> ChannelView: ...
    async def create_plan(
        self, organization_id: UUID, channel_id: UUID, code: str, data: DraftData
    ) -> PlanVersionView: ...
    async def channel_for_plan(self, organization_id: UUID, plan_id: UUID) -> UUID: ...
    async def channel_for_version(self, organization_id: UUID, version_id: UUID) -> UUID: ...
    async def create_draft_version(
        self, organization_id: UUID, plan_id: UUID, expected_plan_revision: int
    ) -> PlanVersionView: ...
    async def update_draft(
        self, organization_id: UUID, version_id: UUID, expected_revision: int, data: DraftData
    ) -> PlanVersionView: ...
    async def publish(
        self, organization_id: UUID, version_id: UUID, expected_revision: int
    ) -> PlanVersionView: ...
    async def retire_plan(
        self, organization_id: UUID, plan_id: UUID, expected_revision: int
    ) -> PlanHistory: ...
    async def current(
        self, organization_id: UUID, channel_id: UUID, at: datetime
    ) -> tuple[PlanVersionView, ...]: ...
    async def history(self, organization_id: UUID, plan_id: UUID) -> PlanHistory: ...
    async def append_audit(self, event: AuditEvent) -> None: ...
    async def commit(self) -> None: ...


CatalogUnitOfWorkFactory = Callable[[], CatalogUnitOfWork]
