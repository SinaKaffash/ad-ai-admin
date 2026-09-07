from collections.abc import Callable
from datetime import datetime
from typing import Protocol
from uuid import UUID

from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.publishing.entities import (
    AdvertisementView,
    ContentVersionView,
    PublicationCommand,
    PublicationJobView,
    PublishResult,
    ReconciliationResult,
)


class PublishingUnitOfWork(Protocol):
    async def __aenter__(self) -> "PublishingUnitOfWork": ...
    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...
    async def commit(self) -> None: ...
    async def has_permission(
        self,
        principal: Principal,
        permission: Permission,
        channel_id: UUID | None = None,
    ) -> bool: ...
    async def create_advertisement(
        self,
        organization_id: UUID,
        order_id: UUID,
        actor_id: UUID,
        now: datetime,
        idempotency_key: str,
    ) -> AdvertisementView: ...
    async def add_content_version(
        self,
        organization_id: UUID,
        advertisement_id: UUID,
        body: dict[str, object],
        actor_id: UUID,
        now: datetime,
        idempotency_key: str,
    ) -> ContentVersionView: ...
    async def approve_content(
        self, organization_id: UUID, content_version_id: UUID, actor_id: UUID, now: datetime
    ) -> ContentVersionView: ...
    async def create_publication_job(
        self,
        organization_id: UUID,
        advertisement_id: UUID,
        channel_id: UUID,
        reservation_id: UUID,
        content_version_id: UUID,
        scheduled_at: datetime,
        actor_id: UUID,
        now: datetime,
        max_attempts: int,
        production_enabled: bool,
    ) -> PublicationJobView: ...
    async def cancel_job(
        self, organization_id: UUID, job_id: UUID, actor_id: UUID, reason: str, now: datetime
    ) -> PublicationJobView: ...
    async def reschedule_job(
        self,
        organization_id: UUID,
        job_id: UUID,
        scheduled_at: datetime,
        actor_id: UUID,
        reason: str,
        now: datetime,
    ) -> PublicationJobView: ...
    async def due_outbox_ids(self, now: datetime, limit: int) -> tuple[UUID, ...]: ...
    async def mark_outbox_dispatched(self, outbox_id: UUID, now: datetime) -> UUID | None: ...
    async def authorize_delivery(
        self, job_id: UUID, now: datetime
    ) -> PublicationCommand | None: ...
    async def record_success(self, job_id: UUID, external_id: str, now: datetime) -> None: ...
    async def record_failure(
        self, job_id: UUID, kind: str, code: str, now: datetime, retry_at: datetime | None
    ) -> None: ...
    async def reconciliation_command(self, job_id: UUID) -> PublicationCommand | None: ...
    async def record_reconciliation(
        self, job_id: UUID, external_id: str | None, now: datetime, retry_at: datetime | None
    ) -> None: ...
    async def jobs_requiring_reconciliation(
        self, now: datetime, limit: int
    ) -> tuple[UUID, ...]: ...
    async def list_dead_letters(self, organization_id: UUID) -> tuple[PublicationJobView, ...]: ...


PublishingUnitOfWorkFactory = Callable[[], PublishingUnitOfWork]


class PublishingAdapter(Protocol):
    async def publish(self, command: PublicationCommand) -> PublishResult: ...
    async def reconcile(self, command: PublicationCommand) -> ReconciliationResult: ...
