from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from ad_ops.domains.ai_runtime.entities import (
    BatchWork,
    DelayContext,
    DispatchWork,
    ScheduledResponse,
)
from ad_ops.domains.ai_runtime.prompts import PromptVersion

if TYPE_CHECKING:
    from ad_ops.domains.ai_runtime.drafting import DecisionTrace


class RuntimeUnitOfWork(Protocol):
    async def __aenter__(self) -> "RuntimeUnitOfWork": ...
    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...
    async def commit(self) -> None: ...
    async def due_batches(self, now: datetime, limit: int) -> tuple[BatchWork, ...]: ...
    async def schedule_placeholder(
        self, batch_id: UUID, now: datetime, not_before: datetime
    ) -> ScheduledResponse | None: ...
    async def due_responses(self, now: datetime, limit: int) -> tuple[UUID, ...]: ...
    async def authorize_dispatch(self, response_id: UUID, now: datetime) -> DispatchWork | None: ...
    async def complete_dispatch(
        self, response_id: UUID, external_message_id: int, now: datetime
    ) -> None: ...
    async def fail_dispatch(
        self,
        response_id: UUID,
        code: str,
        now: datetime,
        *,
        retry_at: datetime | None,
    ) -> str: ...
    async def recover_stuck_dispatches(
        self, now: datetime, stale_before: datetime, limit: int
    ) -> tuple[UUID, ...]: ...
    async def recover_confirmed_unavailable_deliveries(
        self, now: datetime, *, failed_before: datetime, failed_after: datetime,
        max_attempts: int, limit: int,
    ) -> tuple[UUID, ...]: ...
    async def batch_delay_context(self, batch_id: UUID) -> DelayContext: ...


RuntimeUnitOfWorkFactory = Callable[[], RuntimeUnitOfWork]


class ResponseSender(Protocol):
    async def send(self, work: DispatchWork) -> int: ...


class PromptRegistry(Protocol):
    async def active(self, organization_id: UUID, prompt_key: str) -> PromptVersion: ...


class DecisionTraceStore(Protocol):
    async def record(self, trace: "DecisionTrace") -> None: ...
