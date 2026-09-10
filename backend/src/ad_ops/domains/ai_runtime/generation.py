"""Application orchestration for turning inbound batches into policy-reviewed AI drafts."""

import logging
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
from ad_ops.domains.ai_runtime.decision import FAIL_CLOSED_DECISION
from ad_ops.domains.ai_runtime.drafting import DraftDecisionService
from ad_ops.domains.ai_runtime.knowledge import (
    PublishedFact,
    PublishedKnowledgeReader,
    bind_published_answer,
)

logger = logging.getLogger(__name__)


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
    account_id: UUID | None = None
    # This is deliberately separate from the short provider conversation window.
    # It contains only customer-authored messages and is used only to resolve a
    # clearly referential catalog question to its most recently named channel.
    customer_channel_history: tuple[str, ...] = ()


class DraftInputRepository(Protocol):
    async def awaiting(self, limit: int) -> tuple[PendingDraft, ...]: ...
    async def load(self, item: PendingDraft) -> DraftInput | None: ...


class DraftGenerationService:
    def __init__(
        self,
        repository: DraftInputRepository,
        decisions: DraftDecisionService,
        autonomy: AutonomousMessagingService,
        knowledge: PublishedKnowledgeReader | None = None,
    ) -> None:
        self._repository = repository
        self._decisions = decisions
        self._autonomy = autonomy
        self._knowledge = knowledge

    async def generate_awaiting(self, *, limit: int = 50) -> tuple[UUID, ...]:
        generated: list[UUID] = []
        for pending in await self._repository.awaiting(limit):
            draft_input = await self._repository.load(pending)
            if draft_input is None:
                continue
            facts: tuple[PublishedFact, ...] = ()
            if self._knowledge is not None and draft_input.account_id is not None:
                # A tariff request often follows the customer's earlier naming of a
                # channel ("قیمتش را بفرمایید").  Catalog matching must use the
                # customer-owned conversational context, never assistant text, so
                # that a prior generic reply cannot influence live catalog facts.
                catalog_query = "\n".join(draft_input.customer_channel_history)
                if not catalog_query:
                    catalog_query = "\n".join(
                        text
                        for direction, text in draft_input.recent_messages
                        if direction == "INBOUND"
                    )
                if not catalog_query:
                    catalog_query = draft_input.customer_message
                facts = await self._knowledge.retrieve(
                    draft_input.organization_id,
                    draft_input.account_id,
                    draft_input.customer_message,
                    channel_context=catalog_query,
                )
                logger.info(
                    "Published catalog facts retrieved",
                    extra={
                        "fields": {
                            "response_id": str(draft_input.response_id),
                            "fact_count": len(facts),
                            "fact_kinds": [fact.kind for fact in facts],
                        }
                    },
                )
            deterministic_catalog_fact = next(
                (
                    fact
                    for fact in facts
                    if fact.kind
                    in {"catalog_clarification", "catalog_summary", "catalog_channel_summary"}
                ),
                None,
            )
            # The application renders deterministic catalog facts itself. Keep
            # that context compact and avoid exposing redundant per-plan passage
            # identifiers to a provider that will not be consulted for this turn.
            facts_for_context = (
                (deterministic_catalog_fact,) if deterministic_catalog_fact is not None else facts
            )
            context = DecisionContext(
                system_policy=(
                    "Only draft safe Telegram advertising-sales replies. Never invent prices, "
                    "availability, payment validation, approval, reservation, or publishing state."
                ),
                account_persona=(
                    "You are the warm, respectful Persian sales desk for "
                    f"{draft_input.account_name}. "
                    "Write concise, natural Persian; never claim to be a human employee."
                ),
                workflow_state=(
                    WorkflowFact(name="conversation_mode", value=draft_input.conversation_mode),
                ),
                live_tool_facts=(),
                approved_knowledge=tuple(f.passage() for f in facts_for_context),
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
            if deterministic_catalog_fact is not None:
                # A catalog clarification, tariff, or channel-profile answer is
                # built from application-owned published facts. Do not let an
                # optional model delay, omit, or replace it with a generic reply.
                decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, facts)
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=decision,
                )
            else:
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                )
                decision, evidence = bind_published_answer(outcome.decision, facts)
            review = await self._autonomy.review(
                AutonomyCandidate(
                    response_id=draft_input.response_id,
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    decision_run_id=outcome.run_id,
                    decision=decision,
                    evidence=evidence,
                )
            )
            logger.info(
                "AI reply policy reviewed",
                extra={
                    "fields": {
                        "response_id": str(draft_input.response_id),
                        "decision_run_id": str(outcome.run_id),
                        "provider": outcome.provider,
                        "model": outcome.model,
                        "mechanism": outcome.mechanism,
                        "disposition": review.disposition.value,
                        "reason_codes": [reason.value for reason in review.reason_codes],
                    }
                },
            )
            generated.append(draft_input.response_id)
        return tuple(generated)
