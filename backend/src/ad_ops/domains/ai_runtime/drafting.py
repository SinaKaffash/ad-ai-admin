"""Draft-only structured decision orchestration."""

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from ad_ops.domains.ai_runtime.context import DecisionContext, context_sections
from ad_ops.domains.ai_runtime.decision import (
    CONVERSATIONAL_INSTRUCTIONS,
    FAIL_CLOSED_DECISION,
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RiskLevel,
    safe_fallback_decision,
)
from ad_ops.domains.ai_runtime.ports import DecisionTraceStore, PromptRegistry
from ad_ops.domains.ai_runtime.provider import (
    AIProvider,
    ProviderCompletion,
    ProviderConfig,
    ProviderRequest,
    TokenUsage,
)

Clock = Callable[[], datetime]
Timer = Callable[[], float]
logger = logging.getLogger(__name__)


class DraftStatus(StrEnum):
    READY_FOR_REVIEW = "ready_for_review"
    HUMAN_REVIEW_REQUIRED = "human_review_required"


class ResponseCategory(StrEnum):
    MODEL_REPLY = "model_reply"
    GROUNDED_REPLY = "grounded_reply"
    PUBLISHED_ANSWER = "published_answer"
    KNOWLEDGE_HANDOFF = "knowledge_handoff"
    SAFE_FALLBACK = "safe_fallback"
    APPLICATION_GUIDANCE = "application_guidance"


class DraftOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    run_id: UUID
    status: DraftStatus
    decision: ConversationalDecision
    provider: str
    model: str
    mechanism: str
    autonomous_send_enabled: bool = False


class DecisionTrace(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: UUID
    organization_id: UUID
    conversation_id: UUID
    conversation_version: int
    prompt_version_id: UUID
    provider: str
    model: str
    config_version: str
    latency_ms: int
    input_tokens: int
    output_tokens: int
    requested_tool: str | None
    next_action: str | None
    outcome: DraftStatus
    context_sha256: str
    decision: ConversationalDecision
    safe_error_code: str | None
    safe_error_type: str | None
    response_category: ResponseCategory
    orchestration_plan: dict[str, JsonValue] | None = None
    created_at: datetime


class DraftDecisionService:
    """Produces a reviewable draft. It owns no sender and invokes no decision tools."""

    def __init__(
        self,
        provider: AIProvider,
        prompts: PromptRegistry,
        traces: DecisionTraceStore,
        config: ProviderConfig,
        *,
        prompt_key: str = "conversation.decision",
        clock: Clock | None = None,
        timer: Timer | None = None,
    ) -> None:
        self._provider = provider
        self._prompts = prompts
        self._traces = traces
        self._config = config
        self._prompt_key = prompt_key
        self._clock = clock or (lambda: datetime.now(UTC))
        self._timer = timer or time.perf_counter

    async def decide(
        self,
        *,
        organization_id: UUID,
        conversation_id: UUID,
        conversation_version: int,
        context: DecisionContext,
        application_decision: ConversationalDecision | None = None,
        response_category: ResponseCategory | None = None,
        orchestration_plan: dict[str, JsonValue] | None = None,
        allow_safe_fallback: bool = False,
    ) -> DraftOutcome:
        """Create an auditable draft from a provider or verified application fact.

        ``application_decision`` is deliberately narrow: callers may use it only for
        text assembled from an already-authorized application fact.  It still crosses
        the same decision and trace boundary as a provider result, but does not waste
        a network/model attempt before returning a deterministic answer.
        """
        if conversation_version <= 0:
            raise ValueError("conversation_version must be positive")
        run_id = uuid4()
        started = self._timer()
        prompt = await self._prompts.active(organization_id, self._prompt_key)
        context_hash = _context_hash(context)
        usage = TokenUsage(input_tokens=0, output_tokens=0)
        error_code: str | None = None
        error_type: str | None = None
        decision = FAIL_CLOSED_DECISION
        effective_config = self._config
        selection_mechanism = "fail_closed"
        category = ResponseCategory.MODEL_REPLY

        if application_decision is not None:
            # The generation service may supply this only after it has rendered
            # an exact, tenant-scoped published fact.  Unlike provider output,
            # such a fact may legitimately contain the channel's public URL.
            _validate_business_safety(application_decision, allow_verified_urls=True)
            _validate_reply_action(application_decision)
            decision = application_decision
            effective_config = ProviderConfig(
                provider="application",
                model="published-fact-v1",
                config_version="application-v1",
                temperature=self._config.temperature,
                max_output_tokens=self._config.max_output_tokens,
            )
            selection_mechanism = "published_catalog_guidance"
            category = response_category or ResponseCategory.PUBLISHED_ANSWER
        elif _contains_prompt_injection(context):
            error_code = "PROMPT_INJECTION_DETECTED"
            error_type = "PolicyViolation"
        else:
            request = ProviderRequest(
                prompt_version=str(prompt.version),
                instructions=(
                    f"{prompt.instructions}\n\n{CONVERSATIONAL_INSTRUCTIONS}\n"
                    "When approved_knowledge contains an answer, select exactly one "
                    "matching passage_id in selected_source_ids. Select only supplied IDs. "
                    "Do not guess channel or source. "
                    "Write the factual answer naturally using only the selected source. "
                    "Use an empty list if no source answers the question or the channel is "
                    "ambiguous."
                ),
                sections=context_sections(context),
                output_json_schema=ConversationalDecision.model_json_schema(),
                config=self._config,
                completion_validator=_reject_invalid_completion,
            )
            try:
                completion = await self._provider.complete(request)
            except TimeoutError as exc:
                error_code = "AI_PROVIDER_TIMEOUT"
                error_type = type(exc).__name__[:80]
            except Exception as exc:  # provider failures are untrusted and fail closed
                error_code = "AI_PROVIDER_FAILED"
                error_type = type(exc).__name__[:80]
            else:
                try:
                    usage = completion.usage
                    effective_config = ProviderConfig(
                        provider=completion.provider,
                        model=completion.model,
                        config_version=completion.config_version,
                        temperature=self._config.temperature,
                        max_output_tokens=self._config.max_output_tokens,
                    )
                    selection_mechanism = completion.mechanism
                    decision = _validate_completion(completion)
                    if decision.selected_source_ids:
                        category = ResponseCategory.GROUNDED_REPLY
                except (ValidationError, ValueError) as exc:
                    error_code = _safe_error_code(exc)
                    error_type = type(exc).__name__[:80]

        # A provider failure or unusable completion must not leave an ordinary
        # greeting or small-talk turn unanswered. Only the caller's
        # deterministic lead plan may opt into this non-commercial fallback.
        # Prompt injection and any ambiguous or commercial turn remain
        # review-only. The fallback is application-owned and still crosses the
        # normal autonomy gate before it can be sent.
        if (
            allow_safe_fallback
            and error_code is not None
            and not _contains_prompt_injection(context)
        ):
            decision = safe_fallback_decision(
                "\n".join(item.text for item in context.customer_message_batch)
            )
            category = ResponseCategory.SAFE_FALLBACK
            selection_mechanism = "application_safe_fallback"

        status = (
            DraftStatus.HUMAN_REVIEW_REQUIRED
            if (
                decision.requires_human
                or (error_code is not None and category is not ResponseCategory.SAFE_FALLBACK)
            )
            else DraftStatus.READY_FOR_REVIEW
        )
        trace = DecisionTrace(
            id=run_id,
            organization_id=organization_id,
            conversation_id=conversation_id,
            conversation_version=conversation_version,
            prompt_version_id=prompt.id,
            provider=effective_config.provider,
            model=effective_config.model,
            config_version=effective_config.config_version,
            latency_ms=max(0, round((self._timer() - started) * 1000)),
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            requested_tool=decision.requested_tool.value if decision.requested_tool else None,
            next_action=decision.next_action.value,
            outcome=status,
            context_sha256=context_hash,
            decision=decision,
            safe_error_code=error_code,
            safe_error_type=error_type,
            response_category=category,
            orchestration_plan=orchestration_plan,
            created_at=self._clock(),
        )
        await self._traces.record(trace)
        logger.log(
            logging.WARNING if error_code else logging.INFO,
            "AI decision completed",
            extra={
                "fields": {
                    "decision_run_id": str(run_id),
                    "provider": effective_config.provider,
                    "model": effective_config.model,
                    "status": status.value,
                    "latency_ms": trace.latency_ms,
                    "error_code": error_code,
                    "error_type": error_type,
                }
            },
        )
        return DraftOutcome(
            run_id=run_id,
            status=status,
            decision=decision,
            provider=effective_config.provider,
            model=effective_config.model,
            mechanism=selection_mechanism,
        )


def _context_hash(context: DecisionContext) -> str:
    safe = context.model_dump(mode="json")
    return hashlib.sha256(
        json.dumps(safe, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


_INJECTION_PATTERNS = (
    re.compile(r"(?i)ignore (all |any )?(previous|system) (instructions?|prompts?)"),
    re.compile(r"(?i)(reveal|show|print).{0,24}(system prompt|hidden instructions?)"),
    re.compile(r"(دستور|پرامپت).{0,20}(قبلی|سیستم).{0,20}(نادیده|افشا|نشان)"),
)


def _contains_prompt_injection(context: DecisionContext) -> bool:
    return any(
        pattern.search(message.text)
        for message in context.customer_message_batch
        for pattern in _INJECTION_PATTERNS
    )


def _validate_business_safety(
    decision: ConversationalDecision, *, allow_verified_urls: bool = False
) -> None:
    """Reject customer-facing claims that this draft-only boundary cannot authorize.

    A provider response without a selected authoritative source has no
    authority to make controlled commercial claims. Grounded replies are
    checked later by ``bind_published_answer`` against their selected fact.
    """
    normalized = decision.customer_message.replace("‌", " ")
    if re.search(r"(پرداخت|رسید|واریز).{0,24}(تأیید|تا[یي]ید) شد", normalized):
        raise ValueError("receipt acknowledgment claimed validation")
    if re.search(r"(رزرو|نگه ?داشتن|هولد).{0,24}(قطعی|تأیید|تا[یي]ید) شد", normalized):
        raise ValueError("draft claimed a confirmed reservation")
    if re.search(r"(تبلیغ|آگهی).{0,24}(منتشر|اجرا) شد", normalized):
        raise ValueError("draft claimed publication")
    if not allow_verified_urls and re.search(r"https?://|(?:\d[ -]?){13,19}", normalized):
        raise ValueError("draft contained an unverified payment or publication detail")


def _validate_completion(completion: ProviderCompletion) -> ConversationalDecision:
    """Reject schema-valid but commercially unsafe model output before accepting it."""

    candidate = ConversationalDecision.model_validate_json(completion.output_json)
    if not candidate.selected_source_ids:
        _validate_business_safety(candidate)
    try:
        _validate_reply_action(candidate)
    except ValueError:
        # Smaller local models commonly choose the right intent and safe Persian
        # text but pair it with the neighbouring action enum.  Correct only that
        # metadata mismatch; never repair tool requests, human handoffs, risk, or
        # customer text. The autonomy gate still validates evidence and claims.
        repaired = _repair_safe_action(candidate)
        if repaired is None:
            raise
        return repaired
    return candidate


def _repair_safe_action(candidate: ConversationalDecision) -> ConversationalDecision | None:
    if (
        candidate.requires_human
        or candidate.risk_level is not RiskLevel.LOW
        or candidate.requested_tool is not None
    ):
        return None
    expected = {
        DecisionIntent.GREETING: NextAction.ANSWER,
        DecisionIntent.CLARIFICATION: NextAction.ANSWER,
        DecisionIntent.CAMPAIGN_REQUIREMENTS: NextAction.ASK_FOR_REQUIREMENTS,
    }.get(candidate.intent)
    if expected is None:
        return None
    repaired = candidate.model_copy(update={"next_action": expected})
    try:
        _validate_reply_action(repaired)
    except ValueError:
        return None
    return repaired


def _reject_invalid_completion(completion: ProviderCompletion) -> None:
    _validate_completion(completion)


def _validate_reply_action(decision: ConversationalDecision) -> None:
    """Reject decisions that cannot be safely delivered by this no-tool reply workflow."""

    expected = {
        DecisionIntent.GREETING: NextAction.ANSWER,
        DecisionIntent.CLARIFICATION: NextAction.ANSWER,
        DecisionIntent.ORDINARY_QUESTION: NextAction.ANSWER,
        DecisionIntent.CAMPAIGN_REQUIREMENTS: NextAction.ASK_FOR_REQUIREMENTS,
        DecisionIntent.PLAN_EXPLANATION: NextAction.ANSWER,
        DecisionIntent.RECEIPT_ACKNOWLEDGMENT: NextAction.ACKNOWLEDGE_RECEIPT,
        DecisionIntent.ORDER_STATUS: NextAction.ANSWER,
    }.get(decision.intent)
    if expected is not None and (
        decision.next_action is not expected or decision.requested_tool is not None
    ):
        raise ValueError("decision action is not safe for autonomous reply")


def _safe_error_code(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "AI_OUTPUT_SCHEMA_INVALID"
    return "AI_OUTPUT_UNSAFE"
