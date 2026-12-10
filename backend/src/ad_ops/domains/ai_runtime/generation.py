"""Application orchestration for turning inbound batches into policy-reviewed AI drafts."""

import logging
from dataclasses import dataclass, replace
from typing import Protocol, cast
from uuid import UUID

from pydantic import JsonValue

from ad_ops.domains.ai_runtime.autonomy import AutonomousMessagingService, AutonomyCandidate
from ad_ops.domains.ai_runtime.context import (
    ContextMessage,
    DecisionContext,
    MessageRole,
    WorkflowFact,
)
from ad_ops.domains.ai_runtime.creative_review import (
    CreativeReviewOutcome,
    creative_candidate_rejected_decision,
    creative_review_decision,
    is_media_content,
    is_no_creative_reply,
    looks_like_text_advertisement,
    review_submitted_creative,
)
from ad_ops.domains.ai_runtime.decision import (
    FAIL_CLOSED_DECISION,
    CustomerTurnKind,
    campaign_time_clarification_decision,
    classify_customer_turn,
    safe_fallback_decision,
    unknown_fact_handoff_decision,
)
from ad_ops.domains.ai_runtime.drafting import DraftDecisionService, ResponseCategory
from ad_ops.domains.ai_runtime.knowledge import (
    PublishedFact,
    PublishedKnowledgeReader,
    bind_published_answer,
)
from ad_ops.domains.ai_runtime.orchestration import (
    LeadAction,
    LeadOrchestrator,
    human_handoff_reason,
)
from ad_ops.domains.ai_runtime.ports import PromptRegistry
from ad_ops.domains.ai_runtime.provider import AIProvider, ProviderConfig
from ad_ops.domains.ai_runtime.sales_state import (
    AdvertisementState,
    SemanticStateExtractor,
    StateExtractionPatch,
    advertisement_readiness,
    discovery_decision,
)
from ad_ops.infrastructure.logging import CORRELATION_ID

logger = logging.getLogger(__name__)


# Tariffs are commercial facts, not prose that needs model authorship.  A
# selected catalog summary is already tenant-scoped, versioned and formatted
# for the customer; rendering it directly avoids a provider timeout or a
# rejected paraphrase turning a valid price enquiry into a generic greeting.
# Other factual replies can continue through the grounded-writer path.
_DIRECT_CATALOG_TARIFF_FACT_KINDS = frozenset(
    {
        "plan",
        "catalog_summary",
        "catalog_package_summary",
        "catalog_guidance",
        "catalog_clarification",
        "catalog_package_unavailable",
        "catalog_channel_summary",
        "channel",
        "faq",
        "policy",
    }
)
_DIRECT_LIVE_FACT_KINDS = frozenset({"slot_availability"})


# Facts are read from current tenant-scoped database records and passed as a
# bounded packet to the writer. Its natural-language response is then bound
# back to exactly one selected source before the autonomy and dispatch gates.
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
    source_message_id: UUID | None = None
    source_message_revision: int | None = None
    customer_message_parts: tuple[str, ...] = ()
    customer_content_type: str = "TEXT"
    is_first_customer_turn: bool = False
    banner_was_requested: bool = False
    banner_opted_out: bool = False
    # Repository-loaded inbound drafts explicitly use NEW for an un-gated
    # customer. This compatibility default keeps other application callers
    # from accidentally starting a gate without persisted state.
    creative_gate_state: str = "ELIGIBLE"
    deferred_customer_question: str | None = None
    creative_gate_rejection_pending: bool = False
    account_id: UUID | None = None
    # This is deliberately separate from the short provider conversation window.
    # It contains only customer-authored messages and is used only to resolve a
    # clearly referential catalog question to its most recently named channel.
    customer_channel_history: tuple[str, ...] = ()
    # Only true after a previous missing-fact clarification was delivered.
    # A second unresolved factual turn is handed to a person instead of
    # asking the customer to repeat themselves indefinitely.
    prior_fact_clarification_sent: bool = False
    sales_state: dict[str, object] | None = None
    customer_state_history: tuple[str, ...] = ()
    deterministic_discovery: bool = False
    advertisement_state: str = AdvertisementState.UNKNOWN.value
    pending_customer_intent: str | None = None


class DraftInputRepository(Protocol):
    async def awaiting(self, limit: int) -> tuple[PendingDraft, ...]: ...
    async def load(self, item: PendingDraft) -> DraftInput | None: ...
    async def handoff(self, draft: DraftInput, reason: str) -> bool: ...
    async def persist_state_extraction(
        self, draft: DraftInput, patch: StateExtractionPatch | None
    ) -> dict[str, object]: ...

    async def record_creative_gate(
        self, draft: DraftInput, outcome: CreativeReviewOutcome, *, source_is_question: bool
    ) -> None: ...

    async def record_advertisement_candidate(
        self, draft: DraftInput, outcome: CreativeReviewOutcome
    ) -> str: ...


class DraftGenerationService:
    def __init__(
        self,
        repository: DraftInputRepository,
        decisions: DraftDecisionService,
        autonomy: AutonomousMessagingService,
        knowledge: PublishedKnowledgeReader | None = None,
        lead: LeadOrchestrator | None = None,
        routing_provider: AIProvider | None = None,
        routing_prompts: PromptRegistry | None = None,
        routing_config: ProviderConfig | None = None,
        state_extractor: SemanticStateExtractor | None = None,
    ) -> None:
        self._repository = repository
        self._decisions = decisions
        self._autonomy = autonomy
        self._knowledge = knowledge
        self._lead = lead or LeadOrchestrator()
        self._routing_provider = routing_provider
        self._routing_prompts = routing_prompts
        self._routing_config = routing_config
        self._state_extractor = state_extractor

    async def generate_awaiting(self, *, limit: int = 50) -> tuple[UUID, ...]:
        generated: list[UUID] = []
        for pending in await self._repository.awaiting(limit):
            draft_input = await self._repository.load(pending)
            if draft_input is None:
                continue
            if self._state_extractor is not None:
                patch = await self._state_extractor.extract(draft_input.customer_state_history)
                state = await self._repository.persist_state_extraction(draft_input, patch)
                draft_input = replace(draft_input, sales_state=state)
            CORRELATION_ID.set(str(draft_input.conversation_id))
            handoff_reason = human_handoff_reason(draft_input.customer_message)
            if handoff_reason is not None:
                handoff = getattr(self._repository, "handoff", None)
                if handoff is not None and await handoff(draft_input, handoff_reason):
                    generated.append(draft_input.response_id)
                    continue
            facts: tuple[PublishedFact, ...] = ()
            # Sales questions must be handled even when no banner exists. A text
            # post is creative only after the customer said it was ready; media is
            # a candidate itself. This keeps a tariff enquiry out of validation.
            is_candidate = (
                is_media_content(draft_input.customer_content_type)
                or looks_like_text_advertisement(draft_input.customer_message)
                or (
                    draft_input.advertisement_state == AdvertisementState.READY_NOT_SUBMITTED.value
                    and bool(draft_input.customer_message.strip())
                    and advertisement_readiness(draft_input.customer_message) is None
                )
            )
            creative_outcome = (
                review_submitted_creative(
                    text=draft_input.customer_message,
                    content_type=draft_input.customer_content_type,
                )
                if is_candidate
                else None
            )
            if creative_outcome is not None:
                recorder = getattr(self._repository, "record_advertisement_candidate", None)
                if recorder is not None:
                    candidate_state = await recorder(draft_input, creative_outcome)
                    draft_input = replace(draft_input, advertisement_state=candidate_state)
                    if candidate_state == AdvertisementState.VALIDATED.value:
                        creative_outcome = CreativeReviewOutcome.RECEIVED
                    elif candidate_state == AdvertisementState.REJECTED.value:
                        creative_outcome = CreativeReviewOutcome.PROHIBITED
            effective_question = (
                draft_input.deferred_customer_question
                if creative_outcome is CreativeReviewOutcome.RECEIVED
                and draft_input.deferred_customer_question
                else draft_input.deferred_customer_question
                if (
                    is_no_creative_reply(draft_input.customer_message)
                    and draft_input.deferred_customer_question
                )
                else "\n".join(
                    dict.fromkeys(
                        part.strip()
                        for part in (
                            draft_input.deferred_customer_question,
                            draft_input.customer_message,
                        )
                        if part and part.strip()
                    )
                )
                if creative_outcome
                in {CreativeReviewOutcome.DECLINED, CreativeReviewOutcome.RECEIVED}
                else draft_input.customer_message
            )
            # A "no banner" reply may defer to an earlier substantive customer
            # question; route based on that effective question, not the short
            # acknowledgement that carried it.
            turn_kind = classify_customer_turn(effective_question)
            is_conversational = turn_kind is CustomerTurnKind.CONVERSATIONAL
            if (
                not is_conversational
                and self._knowledge is not None
                and draft_input.account_id is not None
            ):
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
                    catalog_query = effective_question
                requirements = (draft_input.sales_state or {}).get("requirements", {})
                needs_recommendations = (
                    isinstance(requirements, dict)
                    and bool(requirements.get("advertising"))
                    and bool(requirements.get("business_type"))
                    and not requirements.get("channel")
                )
                knowledge_question = (
                    effective_question + "\nپیشنهاد بهترین کانال پربازدید تعرفه قیمت"
                    if needs_recommendations
                    else effective_question
                )
                facts = await self._knowledge.retrieve(
                    draft_input.organization_id,
                    draft_input.account_id,
                    knowledge_question,
                    channel_context=catalog_query,
                    conversation_id=draft_input.conversation_id,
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
            plan = self._lead.plan(effective_question, facts)
            missing_fact_fallback = (
                not facts
                and plan.action is LeadAction.WRITE_REPLY
                and plan.reason in {"authoritative_answer_missing", "lead_model_unavailable"}
            )
            if (
                not is_conversational
                and missing_fact_fallback
                and draft_input.prior_fact_clarification_sent
            ):
                handoff = getattr(self._repository, "handoff", None)
                if handoff is not None and await handoff(
                    draft_input, "AUTHORITATIVE_FACT_UNRESOLVED_AFTER_CLARIFICATION"
                ):
                    generated.append(draft_input.response_id)
                    continue
            if not missing_fact_fallback:
                plan = await self._lead.refine_ambiguous(
                    plan,
                    organization_id=draft_input.organization_id,
                    message=effective_question,
                    provider=self._routing_provider,
                    prompts=self._routing_prompts,
                    config=self._routing_config,
                )
            # The lead deliberately bounds factual context; the writer receives
            # only facts selected by the tenant-scoped database reader.
            facts_for_context = tuple(fact for fact in facts if fact.id in plan.approved_fact_ids)
            direct_fact = next(
                (
                    fact
                    for fact in facts_for_context
                    if fact.kind in _DIRECT_CATALOG_TARIFF_FACT_KINDS | _DIRECT_LIVE_FACT_KINDS
                ),
                None,
            )
            context = DecisionContext(
                system_policy=(
                    "Only draft safe Telegram advertising-sales replies. Never invent prices, "
                    "availability, payment validation, approval, reservation, or publishing state."
                ),
                account_persona=(
                    "You are the warm, respectful Persian sales desk for "
                    f"{draft_input.account_name}. "
                    "Write concise, natural, friendly Persian and continue from the supplied "
                    "recent dialogue without asking the customer to repeat known details; "
                    "never claim to be a human employee."
                ),
                workflow_state=(
                    WorkflowFact(name="conversation_mode", value=draft_input.conversation_mode),
                    WorkflowFact(name="lead_action", value=plan.action.value),
                    WorkflowFact(name="lead_requires_human", value=plan.requires_human),
                    WorkflowFact(name="lead_reason", value=plan.reason),
                    WorkflowFact(name="creative_gate_state", value=draft_input.creative_gate_state),
                    WorkflowFact(name="advertisement_state", value=draft_input.advertisement_state),
                    WorkflowFact(
                        name="pending_customer_intent", value=draft_input.pending_customer_intent
                    ),
                    WorkflowFact(
                        name="sales_state", value=cast(JsonValue, draft_input.sales_state or {})
                    ),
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
                customer_message_batch=tuple(
                    ContextMessage(role=MessageRole.CUSTOMER, text=part)
                    for part in (
                        draft_input.customer_message_parts
                        or (effective_question or "[media without caption]",)
                    )
                ),
            )
            campaign_time_guidance = campaign_time_clarification_decision(
                effective_question, draft_input.recent_messages
            )
            if draft_input.deterministic_discovery:
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=discovery_decision(draft_input.sales_state or {}),
                    response_category=ResponseCategory.APPLICATION_GUIDANCE,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=False,
                )
            elif campaign_time_guidance is not None:
                # Asking for a clock time after the customer gave a channel and
                # day contains no commercial fact.  Render it locally instead
                # of consuming a model call, then use the inventory reader only
                # when the customer supplies a specific time.
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=campaign_time_guidance,
                    response_category=ResponseCategory.APPLICATION_GUIDANCE,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=False,
                )
            elif is_conversational:
                # Greetings, wellbeing, thanks and invitations to ask a question
                # are not commercial or factual requests. Render every such turn
                # locally, including the first inbound batch, so an unavailable
                # or misconfigured LLM cannot leave a new customer waiting or
                # redirect them into campaign discovery.
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=safe_fallback_decision(draft_input.customer_message),
                    response_category=ResponseCategory.APPLICATION_GUIDANCE,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=False,
                )
            elif draft_input.advertisement_state == AdvertisementState.REJECTED.value:
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=creative_candidate_rejected_decision(),
                    response_category=ResponseCategory.APPLICATION_GUIDANCE,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=False,
                )
            elif creative_outcome is not None and creative_outcome not in {
                CreativeReviewOutcome.DECLINED,
                CreativeReviewOutcome.RECEIVED,
            }:
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=creative_review_decision(creative_outcome),
                    response_category=ResponseCategory.APPLICATION_GUIDANCE,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=False,
                )
            elif missing_fact_fallback:
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=unknown_fact_handoff_decision(effective_question),
                    response_category=ResponseCategory.KNOWLEDGE_HANDOFF,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=False,
                )
            elif direct_fact is not None:
                # The catalog reader constructed this exact response from the
                # current published plan or inventory rows. Do not ask an LLM
                # to repeat, select, or paraphrase a commercial amount or live
                # availability result.
                application_decision, _ = bind_published_answer(
                    FAIL_CLOSED_DECISION, (direct_fact,)
                )
                if creative_outcome is CreativeReviewOutcome.RECEIVED:
                    application_decision = application_decision.model_copy(
                        update={
                            "customer_message": (
                                "پست شما در بررسی اولیه تأیید شد.\n"
                                f"{application_decision.customer_message}"
                            )
                        }
                    )
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    application_decision=application_decision,
                    response_category=ResponseCategory.PUBLISHED_ANSWER,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=False,
                )
            else:
                outcome = await self._decisions.decide(
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    context=context,
                    orchestration_plan=plan.model_dump(mode="json"),
                    allow_safe_fallback=(
                        plan.action is LeadAction.WRITE_REPLY and not facts_for_context
                    ),
                )
            # Facts remain application-authoritative, but the customer writer
            # composes their wording.  Binding below verifies its selected
            # packet before evidence can unlock an autonomous send.
            decision, evidence = bind_published_answer(
                outcome.decision, facts_for_context, allow_application_render=False
            )
            if plan.action is LeadAction.ESCALATE:
                handoff = getattr(self._repository, "handoff", None)
                if handoff is not None and await handoff(draft_input, "POLICY_REQUIRES_HUMAN"):
                    generated.append(draft_input.response_id)
                    continue
                decision = FAIL_CLOSED_DECISION
                evidence = ()
            review = await self._autonomy.review(
                AutonomyCandidate(
                    response_id=draft_input.response_id,
                    organization_id=draft_input.organization_id,
                    conversation_id=draft_input.conversation_id,
                    conversation_version=draft_input.conversation_version,
                    decision_run_id=outcome.run_id,
                    decision=decision,
                    evidence=evidence,
                ),
                # This application-owned text contains no commercial fact or
                # completed action. It may replace unusable model output, but
                # only after the autonomy service rechecks mode, tenant state,
                # rollout, and conversation version under its database lock.
                safe_fallback=(
                    safe_fallback_decision(draft_input.customer_message)
                    if (plan.action is LeadAction.WRITE_REPLY and not facts_for_context)
                    else None
                ),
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
