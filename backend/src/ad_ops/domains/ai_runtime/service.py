from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from ad_ops.domains.ai_runtime.autonomy import AutonomyMetrics, NullAutonomyMetrics
from ad_ops.domains.ai_runtime.entities import DispatchResult
from ad_ops.domains.ai_runtime.policy import DelayPolicy, retry_at
from ad_ops.domains.ai_runtime.ports import ResponseSender, RuntimeUnitOfWorkFactory

Clock = Callable[[], datetime]


class ResponseEngine:
    def __init__(
        self,
        uow_factory: RuntimeUnitOfWorkFactory,
        delay_policy: DelayPolicy,
        *,
        sender: ResponseSender | None = None,
        clock: Clock | None = None,
        retry_base_seconds: int = 5,
        retry_cap_seconds: int = 300,
        autonomy_metrics: AutonomyMetrics | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._policy = delay_policy
        self._sender = sender
        self._clock = clock or (lambda: datetime.now(UTC))
        self._retry_base = retry_base_seconds
        self._retry_cap = retry_cap_seconds
        self._metrics = autonomy_metrics or NullAutonomyMetrics()

    async def materialize_due_batches(self, *, limit: int = 100) -> tuple[UUID, ...]:
        now = self._clock()
        async with self._uow_factory() as uow:
            batches = await uow.due_batches(now, limit)
            created: list[UUID] = []
            for batch in batches:
                context = await uow.batch_delay_context(batch.id)
                due = self._policy.not_before(now=now, context=context)
                response = await uow.schedule_placeholder(batch.id, now, due)
                if response is not None:
                    created.append(response.id)
            await uow.commit()
        return tuple(created)

    async def due_response_ids(self, *, limit: int = 100) -> tuple[UUID, ...]:
        async with self._uow_factory() as uow:
            return await uow.due_responses(self._clock(), limit)

    async def recover_stuck_dispatches(
        self, *, timeout_seconds: int, limit: int = 100
    ) -> tuple[UUID, ...]:
        now = self._clock()
        async with self._uow_factory() as uow:
            recovered = await uow.recover_stuck_dispatches(
                now, now - timedelta(seconds=timeout_seconds), limit
            )
            await uow.commit()
            return recovered

    async def recover_confirmed_unavailable_deliveries(
        self, *, recovery_delay_seconds: int, recovery_window_seconds: int,
        max_attempts: int, limit: int = 100,
    ) -> tuple[UUID, ...]:
        """Reopen only replies proven not to have reached Telegram."""
        now = self._clock()
        async with self._uow_factory() as uow:
            recovered = await uow.recover_confirmed_unavailable_deliveries(
                now,
                failed_before=now - timedelta(seconds=recovery_delay_seconds),
                failed_after=now - timedelta(seconds=recovery_window_seconds),
                max_attempts=max_attempts,
                limit=limit,
            )
            await uow.commit()
            return recovered

    async def dispatch(self, response_id: UUID) -> DispatchResult:
        now = self._clock()
        async with self._uow_factory() as uow:
            work = await uow.authorize_dispatch(response_id, now)
            await uow.commit()
        if work is None:
            return DispatchResult(response_id, "SKIPPED")
        if self._sender is None:
            raise RuntimeError("A response sender is required for dispatch")
        try:
            external_id = await self._sender.send(work)
        except Exception as exc:
            code = getattr(exc, "code", "OUTBOUND_DEPENDENCY_FAILED")
            failed_at = self._clock()
            next_attempt = (
                None
                if code == "TELEGRAM_SEND_OUTCOME_UNKNOWN"
                else retry_at(
                    failed_at,
                    work.attempt_number,
                    base_seconds=self._retry_base,
                    cap_seconds=self._retry_cap,
                )
            )
            async with self._uow_factory() as uow:
                state = await uow.fail_dispatch(
                    response_id,
                    str(code),
                    failed_at,
                    retry_at=next_attempt,
                )
                await uow.commit()
            self._metrics.record_failure()
            return DispatchResult(response_id, state, str(code))
        async with self._uow_factory() as uow:
            await uow.complete_dispatch(response_id, external_id, self._clock())
            await uow.commit()
        self._metrics.record_send()
        return DispatchResult(response_id, "SENT")
