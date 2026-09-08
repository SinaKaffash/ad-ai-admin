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

from pydantic import BaseModel, ConfigDict, ValidationError

from ad_ops.domains.ai_runtime.context import DecisionContext, context_sections
from ad_ops.domains.ai_runtime.decision import (
    CONVERSATIONAL_INSTRUCTIONS,
    FAIL_CLOSED_DECISION,
    ConversationalDecision,
    DecisionIntent,
)
from ad_ops.domains.ai_runtime.ports import DecisionTraceStore, PromptRegistry
from ad_ops.domains.ai_runtime.provider import (
    AIProvider,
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


class DraftOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    run_id: UUID
    status: DraftStatus
    decision: ConversationalDecision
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
    ) -> DraftOutcome:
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

        if _contains_prompt_injection(context):
            error_code = "PROMPT_INJECTION_DETECTED"
            error_type = "PolicyViolation"
        else:
            request = ProviderRequest(
                prompt_version=str(prompt.version),
                instructions=(
                    f"{prompt.instructions}\n\n{CONVERSATIONAL_INSTRUCTIONS}\n"
                    "When approved_knowledge contains an answer, select exactly one matching passage_id "
                    "in selected_source_ids. Select only supplied IDs. Do not guess channel or source. "
                    "The application renders factual answers from the chosen source. "
                    "Use an empty list if no source answers the question or the channel is ambiguous."
                ),
                sections=context_sections(context),
                output_json_schema=ConversationalDecision.model_json_schema(),
                config=self._config,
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
                    if (
                        completion.provider != self._config.provider
                        or completion.model != self._config.model
                        or completion.config_version != self._config.config_version
                    ):
                        raise ValueError("provider completion metadata mismatch")
                    candidate = ConversationalDecision.model_validate_json(completion.output_json)
                    _validate_business_safety(candidate)
                    decision = candidate
                except (ValidationError, ValueError) as exc:
                    error_code = _safe_error_code(exc)
                    error_type = type(exc).__name__[:80]

        status = (
            DraftStatus.HUMAN_REVIEW_REQUIRED
            if decision.requires_human or error_code is not None
            else DraftStatus.READY_FOR_REVIEW
        )
        trace = DecisionTrace(
            id=run_id,
            organization_id=organization_id,
            conversation_id=conversation_id,
            conversation_version=conversation_version,
            prompt_version_id=prompt.id,
            provider=self._config.provider,
            model=self._config.model,
            config_version=self._config.config_version,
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
            created_at=self._clock(),
        )
        await self._traces.record(trace)
        logger.log(
            logging.WARNING if error_code else logging.INFO,
            "AI decision completed",
            extra={
                "fields": {
                    "decision_run_id": str(run_id),
                    "provider": self._config.provider,
                    "model": self._config.model,
                    "status": status.value,
                    "latency_ms": trace.latency_ms,
                    "error_code": error_code,
                    "error_type": error_type,
                }
            },
        )
        return DraftOutcome(run_id=run_id, status=status, decision=decision)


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


def _validate_business_safety(decision: ConversationalDecision) -> None:
    if decision.intent is DecisionIntent.RECEIPT_ACKNOWLEDGMENT:
        normalized = decision.customer_message.replace("‌", " ")
        if re.search(r"(پرداخت|رسید|واریز).{0,24}(تأیید|تا[یي]ید) شد", normalized):
            raise ValueError("receipt acknowledgment claimed validation")


def _safe_error_code(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "AI_OUTPUT_SCHEMA_INVALID"
    return "AI_OUTPUT_UNSAFE"
