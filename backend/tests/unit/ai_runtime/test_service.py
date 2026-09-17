from datetime import UTC, datetime
from typing import Self
from uuid import UUID, uuid4

import pytest

from ad_ops.domains.ai_runtime.entities import DispatchWork
from ad_ops.domains.ai_runtime.policy import IntentDelayPolicy
from ad_ops.domains.ai_runtime.service import ResponseEngine


class ControlledClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeRuntimeUow:
    def __init__(self, response_id: UUID, *, max_attempts: int = 3) -> None:
        self.response_id = response_id
        self.state = "PENDING"
        self.attempts = 0
        self.max_attempts = max_attempts
        self.next_attempt_at: datetime | None = None
        self.failures: list[tuple[int, bool]] = []
        self.commits = 0
        self.recovered: tuple[UUID, ...] = ()
        self.unavailable_recovered: tuple[UUID, ...] = ()
        self.unavailable_recovery_args: dict[str, object] = {}

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1

    async def authorize_dispatch(self, response_id: UUID, now: datetime):
        if response_id != self.response_id or self.state != "PENDING":
            return None
        if self.next_attempt_at is not None and self.next_attempt_at > now:
            return None
        self.state = "SENDING"
        self.attempts += 1
        return DispatchWork(
            response_id, uuid4(), uuid4(), "template", "env:TOKEN", "bc", 1, self.attempts
        )

    async def complete_dispatch(self, response_id: UUID, external_message_id: int, now: datetime):
        self.state = "SENT"

    async def fail_dispatch(self, response_id: UUID, code: str, now: datetime, *, retry_at):
        terminal = retry_at is None or self.attempts >= self.max_attempts
        self.failures.append((self.attempts, terminal))
        self.state = "FAILED" if terminal else "PENDING"
        self.next_attempt_at = None if terminal else retry_at
        return self.state

    async def recover_stuck_dispatches(
        self, now: datetime, stale_before: datetime, limit: int
    ) -> tuple[UUID, ...]:
        return self.recovered[:limit]

    async def recover_confirmed_unavailable_deliveries(
        self, now: datetime, *, failed_before: datetime, failed_after: datetime,
        max_attempts: int, limit: int,
    ) -> tuple[UUID, ...]:
        self.unavailable_recovery_args = {
            "now": now,
            "failed_before": failed_before,
            "failed_after": failed_after,
            "max_attempts": max_attempts,
            "limit": limit,
        }
        return self.unavailable_recovered[:limit]


class Sender:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    async def send(self, work: DispatchWork) -> int:
        self.calls += 1
        if self.calls <= self.failures:
            raise OSError("synthetic dependency outage")
        return 99


class UnknownOutcomeSender:
    async def send(self, work: DispatchWork) -> int:
        raise UnknownOutcomeError("synthetic ambiguous result")


class UnknownOutcomeError(RuntimeError):
    code = "TELEGRAM_SEND_OUTCOME_UNKNOWN"


@pytest.mark.asyncio
async def test_duplicate_dispatch_is_idempotent() -> None:
    response_id = uuid4()
    uow = FakeRuntimeUow(response_id)
    sender = Sender(0)
    engine = ResponseEngine(
        lambda: uow,
        IntentDelayPolicy(),
        sender=sender,
        clock=ControlledClock(datetime(2026, 1, 1, tzinfo=UTC)),
    )

    first = await engine.dispatch(response_id)
    duplicate = await engine.dispatch(response_id)

    assert first.state == "SENT"
    assert duplicate.state == "SKIPPED"
    assert sender.calls == 1


@pytest.mark.asyncio
async def test_retry_exhaustion_records_terminal_failure() -> None:
    response_id = uuid4()
    clock = ControlledClock(datetime(2026, 1, 1, tzinfo=UTC))
    uow = FakeRuntimeUow(response_id, max_attempts=3)
    engine = ResponseEngine(
        lambda: uow,
        IntentDelayPolicy(),
        sender=Sender(5),
        clock=clock,
        retry_base_seconds=5,
        retry_cap_seconds=20,
    )

    states = []
    for timestamp in (0, 5, 15):
        clock.now = datetime(2026, 1, 1, 0, 0, timestamp, tzinfo=UTC)
        states.append((await engine.dispatch(response_id)).state)

    assert states == ["PENDING", "PENDING", "FAILED"]
    assert uow.failures == [(1, False), (2, False), (3, True)]


@pytest.mark.asyncio
async def test_transient_failure_retries_then_succeeds_when_due() -> None:
    response_id = uuid4()
    clock = ControlledClock(datetime(2026, 1, 1, tzinfo=UTC))
    uow = FakeRuntimeUow(response_id)
    sender = Sender(1)
    engine = ResponseEngine(
        lambda: uow,
        IntentDelayPolicy(),
        sender=sender,
        clock=clock,
        retry_base_seconds=5,
    )

    assert (await engine.dispatch(response_id)).state == "PENDING"
    clock.now = datetime(2026, 1, 1, 0, 0, 4, tzinfo=UTC)
    assert (await engine.dispatch(response_id)).state == "SKIPPED"
    clock.now = datetime(2026, 1, 1, 0, 0, 5, tzinfo=UTC)
    assert (await engine.dispatch(response_id)).state == "SENT"
    assert sender.calls == 2


@pytest.mark.asyncio
async def test_cancelled_or_stale_work_is_skipped_without_sending() -> None:
    response_id = uuid4()
    uow = FakeRuntimeUow(response_id)
    uow.state = "STALE"
    sender = Sender(0)
    engine = ResponseEngine(
        lambda: uow,
        IntentDelayPolicy(),
        sender=sender,
        clock=ControlledClock(datetime(2026, 1, 1, tzinfo=UTC)),
    )

    result = await engine.dispatch(response_id)

    assert result.state == "SKIPPED"
    assert sender.calls == 0


@pytest.mark.asyncio
async def test_ambiguous_telegram_outcome_is_not_retried() -> None:
    response_id = uuid4()
    uow = FakeRuntimeUow(response_id)
    engine = ResponseEngine(
        lambda: uow,
        IntentDelayPolicy(),
        sender=UnknownOutcomeSender(),
        clock=ControlledClock(datetime(2026, 1, 1, tzinfo=UTC)),
    )

    result = await engine.dispatch(response_id)

    assert result.state == "FAILED"
    assert uow.failures == [(1, True)]


@pytest.mark.asyncio
async def test_stuck_send_recovery_is_committed() -> None:
    response_id = uuid4()
    clock = ControlledClock(datetime(2026, 1, 1, tzinfo=UTC))
    uow = FakeRuntimeUow(response_id)
    uow.recovered = (response_id,)
    engine = ResponseEngine(lambda: uow, IntentDelayPolicy(), clock=clock)

    recovered = await engine.recover_stuck_dispatches(timeout_seconds=120)

    assert recovered == (response_id,)
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_confirmed_unavailable_delivery_recovery_is_bounded_and_committed() -> None:
    response_id = uuid4()
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    uow = FakeRuntimeUow(response_id)
    uow.unavailable_recovered = (response_id,)
    engine = ResponseEngine(lambda: uow, IntentDelayPolicy(), clock=ControlledClock(now))

    recovered = await engine.recover_confirmed_unavailable_deliveries(
        recovery_delay_seconds=300,
        recovery_window_seconds=3600,
        max_attempts=8,
    )

    assert recovered == (response_id,)
    assert uow.commits == 1
    assert uow.unavailable_recovery_args["failed_before"] == datetime(
        2026, 1, 1, 11, 55, tzinfo=UTC
    )
    assert uow.unavailable_recovery_args["failed_after"] == datetime(2026, 1, 1, 11, tzinfo=UTC)
    assert uow.unavailable_recovery_args["max_attempts"] == 8
