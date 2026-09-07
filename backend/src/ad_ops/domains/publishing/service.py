from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.publishing.entities import (
    AdvertisementView,
    ContentVersionView,
    PlatformErrorKind,
    PlatformPublishError,
    PublicationJobView,
)
from ad_ops.domains.publishing.ports import PublishingAdapter, PublishingUnitOfWorkFactory
from ad_ops.shared.errors import ApplicationError

Clock = Callable[[], datetime]
Enqueue = Callable[[UUID], Awaitable[None]]


class PublishingService:
    """Only application entry point for publication state changes.

    The readiness query and job/outbox inserts execute in one database transaction. No AI
    tool is exposed for this service; callers must supply an authenticated Principal.
    """

    def __init__(
        self,
        factory: PublishingUnitOfWorkFactory,
        *,
        production_enabled: bool = False,
        max_attempts: int = 5,
        clock: Clock | None = None,
    ) -> None:
        self._factory = factory
        self._production_enabled = production_enabled
        self._max_attempts = max_attempts
        self._clock = clock or (lambda: datetime.now(UTC))

    async def create_advertisement(
        self, principal: Principal, order_id: UUID, idempotency_key: str
    ) -> AdvertisementView:
        async with self._factory() as uow:
            if not await uow.has_permission(principal, Permission.PUBLISHING_MANAGE):
                raise ApplicationError("PERMISSION_DENIED", "You do not have permission.", 403)
            result = await uow.create_advertisement(
                principal.organization_id,
                order_id,
                principal.user_id,
                self._clock(),
                self._key(idempotency_key),
            )
            await uow.commit()
            return result

    async def add_content_version(
        self,
        principal: Principal,
        advertisement_id: UUID,
        body: dict[str, object],
        idempotency_key: str,
    ) -> ContentVersionView:
        if not body:
            raise ApplicationError("CONTENT_EMPTY", "Advertisement content is required.", 422)
        async with self._factory() as uow:
            if not await uow.has_permission(principal, Permission.PUBLISHING_MANAGE):
                raise ApplicationError("PERMISSION_DENIED", "You do not have permission.", 403)
            result = await uow.add_content_version(
                principal.organization_id,
                advertisement_id,
                body,
                principal.user_id,
                self._clock(),
                self._key(idempotency_key),
            )
            await uow.commit()
            return result

    async def approve_content(
        self, principal: Principal, content_version_id: UUID
    ) -> ContentVersionView:
        async with self._factory() as uow:
            if not await uow.has_permission(principal, Permission.PUBLISHING_MANAGE):
                raise ApplicationError("PERMISSION_DENIED", "You do not have permission.", 403)
            result = await uow.approve_content(
                principal.organization_id, content_version_id, principal.user_id, self._clock()
            )
            await uow.commit()
            return result

    async def schedule(
        self,
        principal: Principal,
        advertisement_id: UUID,
        channel_id: UUID,
        reservation_id: UUID,
        content_version_id: UUID,
        scheduled_at: datetime,
    ) -> PublicationJobView:
        if scheduled_at.tzinfo is None:
            raise ApplicationError(
                "SCHEDULE_TIME_INVALID", "Schedule must include a timezone.", 422
            )
        now = self._clock()
        async with self._factory() as uow:
            if not await uow.has_permission(principal, Permission.PUBLISHING_MANAGE, channel_id):
                raise ApplicationError("PERMISSION_DENIED", "You do not have permission.", 403)
            result = await uow.create_publication_job(
                principal.organization_id,
                advertisement_id,
                channel_id,
                reservation_id,
                content_version_id,
                scheduled_at,
                principal.user_id,
                now,
                self._max_attempts,
                self._production_enabled,
            )
            await uow.commit()
            return result

    async def cancel(self, principal: Principal, job_id: UUID, reason: str) -> PublicationJobView:
        if not reason.strip():
            raise ApplicationError("TRANSITION_REASON_REQUIRED", "A reason is required.", 422)
        async with self._factory() as uow:
            if not await uow.has_permission(principal, Permission.PUBLISHING_MANAGE):
                raise ApplicationError("PERMISSION_DENIED", "You do not have permission.", 403)
            result = await uow.cancel_job(
                principal.organization_id, job_id, principal.user_id, reason.strip(), self._clock()
            )
            await uow.commit()
            return result

    async def reschedule(
        self, principal: Principal, job_id: UUID, scheduled_at: datetime, reason: str
    ) -> PublicationJobView:
        if scheduled_at.tzinfo is None or not reason.strip():
            raise ApplicationError(
                "RESCHEDULE_INVALID", "A timezone-aware schedule and reason are required.", 422
            )
        async with self._factory() as uow:
            if not await uow.has_permission(principal, Permission.PUBLISHING_MANAGE):
                raise ApplicationError("PERMISSION_DENIED", "You do not have permission.", 403)
            result = await uow.reschedule_job(
                principal.organization_id,
                job_id,
                scheduled_at,
                principal.user_id,
                reason.strip(),
                self._clock(),
            )
            await uow.commit()
            return result

    async def dead_letters(self, principal: Principal) -> tuple[PublicationJobView, ...]:
        async with self._factory() as uow:
            if not await uow.has_permission(principal, Permission.PUBLISHING_READ):
                raise ApplicationError("PERMISSION_DENIED", "You do not have permission.", 403)
            return await uow.list_dead_letters(principal.organization_id)

    def _key(self, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 128:
            raise ApplicationError(
                "INVALID_IDEMPOTENCY_KEY", "A valid Idempotency-Key is required.", 422
            )
        return value


class OutboxDispatcher:
    def __init__(
        self, factory: PublishingUnitOfWorkFactory, enqueue: Enqueue, clock: Clock | None = None
    ) -> None:
        self._factory, self._enqueue = factory, enqueue
        self._clock = clock or (lambda: datetime.now(UTC))

    async def dispatch_due(self, limit: int = 100) -> int:
        async with self._factory() as uow:
            ids = await uow.due_outbox_ids(self._clock(), limit)
        sent = 0
        for outbox_id in ids:
            async with self._factory() as uow:
                job_id = await uow.mark_outbox_dispatched(outbox_id, self._clock())
                if job_id is None:
                    continue
                await self._enqueue(job_id)
                await uow.commit()
                sent += 1
        return sent


class PublicationConsumer:
    def __init__(
        self,
        factory: PublishingUnitOfWorkFactory,
        adapter: PublishingAdapter,
        *,
        retry_base_seconds: int = 5,
        retry_cap_seconds: int = 300,
        clock: Clock | None = None,
    ) -> None:
        self._factory, self._adapter = factory, adapter
        self._base, self._cap = retry_base_seconds, retry_cap_seconds
        self._clock = clock or (lambda: datetime.now(UTC))

    async def consume(self, job_id: UUID) -> None:
        now = self._clock()
        async with self._factory() as uow:
            command = await uow.authorize_delivery(job_id, now)
            await uow.commit()
        if command is None:
            return
        try:
            result = await self._adapter.publish(command)
        except PlatformPublishError as exc:
            delay = min(self._cap, self._base * (2 ** max(0, command.attempt_number - 1)))
            retry_at = (
                now + timedelta(seconds=delay) if exc.kind is PlatformErrorKind.TRANSIENT else None
            )
            async with self._factory() as uow:
                await uow.record_failure(job_id, exc.kind.value, exc.code, now, retry_at)
                await uow.commit()
            return
        async with self._factory() as uow:
            await uow.record_success(job_id, result.external_publication_id, self._clock())
            await uow.commit()

    async def reconcile(self, job_id: UUID) -> None:
        async with self._factory() as uow:
            command = await uow.reconciliation_command(job_id)
            await uow.commit()
        if command is None:
            return
        result = await self._adapter.reconcile(command)
        async with self._factory() as uow:
            await uow.record_reconciliation(
                job_id,
                result.external_publication_id if result.found else None,
                self._clock(),
                self._clock() + timedelta(seconds=self._base),
            )
            await uow.commit()
