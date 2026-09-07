"""Application orchestration for turning inbound batches into policy-reviewed AI drafts."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from ad_ops.domains.ai_runtime.autonomy import AutonomousMessagingService, AutonomyCandidate
from ad_ops.domains.ai_runtime.context import (
    ContextMessage,
    DecisionContext,
    MessageRole,
    WorkflowFact,
)
from ad_ops.domains.ai_runtime.drafting import DraftDecisionService


@dataclass(frozen=True, slots=True)
class PendingDraft:
    response_id: UUID
    organization_id: UUID


@dataclass(frozen=True, slots=True)
class DraftInput:
    response_id: UUID
    organization_id: UUID
    conversation_id: UUID
    conversation_version: int
    conversation_mode: str
    account_name: str
    recent_messages: tuple[tuple[str, str], ...]
    customer_message: str


class DraftInputRepository(Protocol):
    async def awaiting(self, limit: int) -> tuple[PendingDraft, ...]: ...
    async def load(self, item: PendingDraft) -> DraftInput | None: ...


class DraftGenerationService:
    def __init__(
        self,
        repository: DraftInputRepository,
        decisions: DraftDecisionService,
        autonomy: AutonomousMessagingService,
    ) -> None:
        self._repository = repository
        self._decisions = decisions
        self._autonomy = autonomy

    async def generate_awaiting(self, *, limit: int = 50) -> tuple[UUID, ...]:
        generated: list[UUID] = []
        for pending in await self._repository.awaiting(limit):
            draft_input = await self._repository.load(pending)
            if draft_input is None:
                continue
            context = DecisionContext(
                system_policy=(
                    "Only draft safe Telegram advertising-sales replies. Never invent prices, "
                    "availability, payment validation, approval, reservation, or publishing state."
                ),
                account_persona=(
                    f"You are the disclosed AI assistant for {draft_input.account_name}. "
                    "Write concise, natural Persian."
                ),
                workflow_state=(
                    WorkflowFact(name="conversation_mode", value=draft_input.conversation_mode),
                ),
                live_tool_facts=(),
                approved_knowledge=(),
                recent_messages=tuple(
                    ContextMessage(
                        role=(
                            MessageRole.CUSTOMER
                            if direction == "INBOUND"
                            else MessageRole.ASSISTANT
                        ),
                        text=text,
                    )
                    for direction, text in draft_input.recent_messages
                ),
                older_summary=None,
                customer_message_batch=(
                    ContextMessage(role=MessageRole.CUSTOMER, text=draft_input.customer_message),
                ),
            )
            outcome = await self._decisions.decide(
                organization_id=draft_input.organization_id,
                conversation_id=draft_input.conversation_id,
                conversation_version=draft_input.conversation_version,
                context=context,
            )
            await self._autonomy.review(
                AutonomyCandidate(
                    response_id=draft_input.response_id,
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    decision_run_id=outcome.run_id,
                    decision=outcome.decision,
                )
            )
            generated.append(draft_input.response_id)
        return tuple(generated)
