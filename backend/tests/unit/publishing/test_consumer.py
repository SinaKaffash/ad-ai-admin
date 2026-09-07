from datetime import UTC, datetime
from typing import Self
from uuid import UUID, uuid4

import pytest

from ad_ops.domains.publishing.entities import (
    DeliveryMode,
    PlatformErrorKind,
    PlatformPublishError,
    PublicationCommand,
    PublishResult,
    ReconciliationResult,
)
from ad_ops.domains.publishing.service import PublicationConsumer
from ad_ops.infrastructure.publishing import SandboxPublishingAdapter

NOW = datetime(2026, 9, 7, 12, tzinfo=UTC)


class FakeState:
    def __init__(self, *, max_attempts: int = 3) -> None:
        self.job_id = uuid4()
        self.state = "PENDING"
        self.attempts = 0
        self.max_attempts = max_attempts
        self.retry_at: datetime | None = None
        self.external_id: str | None = None
        self.errors: list[str] = []
        self.commits = 0


class FakeUow:
    def __init__(self, state: FakeState) -> None:
        self.state = state

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    async def commit(self) -> None:
        self.state.commits += 1

    async def authorize_delivery(self, job_id: UUID, now: datetime) -> PublicationCommand | None:
        if job_id != self.state.job_id or self.state.state not in {"PENDING", "RETRY_WAIT"}:
            return None
        self.state.attempts += 1
        self.state.state = "PUBLISHING"
        return PublicationCommand(
            job_id,
            uuid4(),
            uuid4(),
            {"text": "synthetic"},
            f"publication:{job_id}",
            DeliveryMode.SANDBOX,
            self.state.attempts,
        )

    async def record_success(self, job_id: UUID, external_id: str, now: datetime) -> None:
        if self.state.state == "PUBLISHING":
            self.state.state = "PUBLISHED"
            self.state.external_id = external_id

    async def record_failure(
        self,
        job_id: UUID,
        kind: str,
        code: str,
        now: datetime,
        retry_at: datetime | None,
    ) -> None:
        self.state.errors.append(code)
        if kind == "AMBIGUOUS":
            self.state.state = "RECONCILING"
        elif kind == "PERMANENT" or self.state.attempts >= self.state.max_attempts:
            self.state.state = "DEAD_LETTER"
        else:
            self.state.state = "RETRY_WAIT"
            self.state.retry_at = retry_at

    async def reconciliation_command(self, job_id: UUID) -> PublicationCommand | None:
        if self.state.state != "RECONCILING":
            return None
        return PublicationCommand(
            job_id,
            uuid4(),
            uuid4(),
            {},
            f"publication:{job_id}",
            DeliveryMode.SANDBOX,
            self.state.attempts,
        )

    async def record_reconciliation(
        self,
        job_id: UUID,
        external_id: str | None,
        now: datetime,
        retry_at: datetime | None,
    ) -> None:
        self.state.state = "PUBLISHED" if external_id else "DEAD_LETTER"
        self.state.external_id = external_id


class FakeFactory:
    def __init__(self, state: FakeState) -> None:
        self.state = state

    def __call__(self) -> FakeUow:
        return FakeUow(self.state)


class CountingAdapter(SandboxPublishingAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    async def publish(self, command: PublicationCommand) -> PublishResult:
        self.calls += 1
        return await super().publish(command)


class FailingAdapter:
    def __init__(self, kind: PlatformErrorKind) -> None:
        self.kind = kind
        self.calls = 0

    async def publish(self, command: PublicationCommand) -> PublishResult:
        self.calls += 1
        raise PlatformPublishError(self.kind, "PLATFORM_FAILURE", "Synthetic failure")

    async def reconcile(self, command: PublicationCommand) -> ReconciliationResult:
        return ReconciliationResult(False)


@pytest.mark.asyncio
async def test_duplicate_consumer_delivery_publishes_once() -> None:
    state, adapter = FakeState(), CountingAdapter()
    consumer = PublicationConsumer(FakeFactory(state), adapter, clock=lambda: NOW)  # type: ignore[arg-type]

    await consumer.consume(state.job_id)
    await consumer.consume(state.job_id)

    assert adapter.calls == 1
    assert state.state == "PUBLISHED"
    assert state.external_id == f"sandbox:{state.job_id}"


@pytest.mark.asyncio
async def test_transient_failures_back_off_and_exhaust_into_dead_letter() -> None:
    state, adapter = FakeState(max_attempts=3), FailingAdapter(PlatformErrorKind.TRANSIENT)
    consumer = PublicationConsumer(
        FakeFactory(state),  # type: ignore[arg-type]
        adapter,
        retry_base_seconds=5,
        retry_cap_seconds=30,
        clock=lambda: NOW,
    )

    await consumer.consume(state.job_id)
    assert state.state == "RETRY_WAIT" and state.retry_at is not None
    assert (state.retry_at - NOW).total_seconds() == 5
    await consumer.consume(state.job_id)
    assert (state.retry_at - NOW).total_seconds() == 10
    await consumer.consume(state.job_id)

    assert adapter.calls == 3
    assert state.state == "DEAD_LETTER"
    assert state.errors == ["PLATFORM_FAILURE"] * 3


@pytest.mark.asyncio
async def test_ambiguous_failure_requires_reconciliation_and_never_republishes() -> None:
    state, adapter = FakeState(), FailingAdapter(PlatformErrorKind.AMBIGUOUS)
    consumer = PublicationConsumer(FakeFactory(state), adapter, clock=lambda: NOW)  # type: ignore[arg-type]

    await consumer.consume(state.job_id)
    await consumer.consume(state.job_id)
    await consumer.reconcile(state.job_id)

    assert adapter.calls == 1
    assert state.state == "DEAD_LETTER"
