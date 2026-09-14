"""Deterministic authorization boundary for low-risk autonomous messages."""

import hashlib
import re
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from ad_ops.domains.ai_runtime.decision import (
    INFORMATION_UNAVAILABLE,
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RiskLevel,
)
from ad_ops.domains.conversations.entities import ConversationMode

POLICY_VERSION = "autonomy-v2"
MINIMUM_CONFIDENCE = 0.85


class EvidenceKind(StrEnum):
    APPROVED_FAQ = "approved_faq"
    ELIGIBLE_PLANS = "eligible_plans"
    SLOT_AVAILABILITY = "slot_availability"
    RECEIPT_RECEIVED = "receipt_received"
    ORDER_STATUS = "order_status"


class AutonomyDisposition(StrEnum):
    AUTO_SEND = "auto_send"
    DRAFT_ONLY = "draft_only"
    HUMAN_REVIEW = "human_review"


class AutonomyReason(StrEnum):
    ALLOWED = "ALLOWED"
    SAFE_CLARIFICATION_SUBSTITUTED = "SAFE_CLARIFICATION_SUBSTITUTED"
    ORGANIZATION_KILL_SWITCH = "ORGANIZATION_KILL_SWITCH"
    ACCOUNT_KILL_SWITCH = "ACCOUNT_KILL_SWITCH"
    CONVERSATION_NOT_AI_ACTIVE = "CONVERSATION_NOT_AI_ACTIVE"
    STALE_CONVERSATION_VERSION = "STALE_CONVERSATION_VERSION"
    INTENT_NOT_ALLOWLISTED = "INTENT_NOT_ALLOWLISTED"
    RISK_NOT_LOW = "RISK_NOT_LOW"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
    ROLLOUT_NOT_ELIGIBLE = "ROLLOUT_NOT_ELIGIBLE"
    TOOL_EVIDENCE_MISSING = "TOOL_EVIDENCE_MISSING"
    TOOL_EVIDENCE_MISMATCH = "TOOL_EVIDENCE_MISMATCH"
    UNSUPPORTED_COMMERCIAL_CLAIM = "UNSUPPORTED_COMMERCIAL_CLAIM"
    INVALID_INTENT_ACTION = "INVALID_INTENT_ACTION"


class ToolEvidence(BaseModel):
    """Safe application-produced evidence; raw tool payloads are never accepted here."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    kind: EvidenceKind
    source_tool: str = Field(min_length=1, max_length=80)
    source_version: str = Field(min_length=1, max_length=120)
    source_versions: tuple[str, ...] = Field(default=(), max_length=128)
    customer_safe_text: str = Field(min_length=1, max_length=4096)


class AutonomyCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    response_id: UUID
    organization_id: UUID
    conversation_id: UUID
    conversation_version: int = Field(gt=0)
    decision_run_id: UUID
    decision: ConversationalDecision
    evidence: tuple[ToolEvidence, ...] = Field(default=(), max_length=8)
    model_latency_ms: int = Field(default=0, ge=0)
    model_cost_minor_units: int = Field(default=0, ge=0)


class AutonomyReviewContext(BaseModel):
    """Authoritative state loaded under lock; never populated by the model."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    organization_id: UUID
    account_id: UUID
    conversation_id: UUID
    customer_id: UUID
    conversation_version: int = Field(gt=0)
    conversation_mode: ConversationMode
    organization_enabled: bool
    account_enabled: bool
    rollout_percentage: int = Field(ge=0, le=100)
    customer_allowlisted: bool


class AutonomyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: UUID
    policy_version: str
    disposition: AutonomyDisposition
    reason_codes: tuple[AutonomyReason, ...]
    rollout_bucket: int = Field(ge=0, le=99)
    decided_at: datetime

    @property
    def allowed(self) -> bool:
        return self.disposition is AutonomyDisposition.AUTO_SEND


_ALLOWLIST = frozenset(
    {
        DecisionIntent.GREETING,
        DecisionIntent.CLARIFICATION,
        DecisionIntent.ORDINARY_QUESTION,
        DecisionIntent.CAMPAIGN_REQUIREMENTS,
        DecisionIntent.PLAN_EXPLANATION,
        DecisionIntent.SLOT_AVAILABILITY,
        DecisionIntent.RECEIPT_ACKNOWLEDGMENT,
        DecisionIntent.ORDER_STATUS,
    }
)
_EVIDENCE_BY_INTENT = {
    DecisionIntent.ORDINARY_QUESTION: EvidenceKind.APPROVED_FAQ,
    DecisionIntent.PLAN_EXPLANATION: EvidenceKind.ELIGIBLE_PLANS,
    DecisionIntent.SLOT_AVAILABILITY: EvidenceKind.SLOT_AVAILABILITY,
    DecisionIntent.RECEIPT_ACKNOWLEDGMENT: EvidenceKind.RECEIPT_RECEIVED,
    DecisionIntent.ORDER_STATUS: EvidenceKind.ORDER_STATUS,
}
_SOURCE_BY_EVIDENCE = {
    EvidenceKind.APPROVED_FAQ: "lookup_approved_knowledge",
    EvidenceKind.ELIGIBLE_PLANS: "get_eligible_plans",
    EvidenceKind.SLOT_AVAILABILITY: "get_slot_availability",
    EvidenceKind.RECEIPT_RECEIVED: "attach_receipt",
    EvidenceKind.ORDER_STATUS: "lookup_status",
}
_FORBIDDEN_CLAIMS = re.compile(
    r"(تخفیف|قیمت\s*اختصاصی|پرداخت.{0,20}(تأیید|تا[یي]ید|موفق)|"
    r"(تأیید|تا[یي]ید).{0,20}(پرداخت|رسید|واریز|تبلیغ)|"
    r"(اسلات|جایگاه|زمان).{0,20}(موجود|خالی|رزرو)|انتشار.{0,20}(انجام|قطعی))"
)
_PRICE_CLAIMS = re.compile(r"(قیمت|هزینه|تومان|ریال)")
_AVAILABILITY_CLAIMS = re.compile(r"(موجود|خالی|در دسترس|رزرو)")
_COMMERCIAL_TERMS = re.compile(
    r"(قیمت|هزینه|تومان|ریال|تخفیف|واریز|رسید|موجود|خالی|رزرو|پرداخت|تأیید|تا[یي]ید|انتشار)"
)
_URL_OR_HANDLE = re.compile(r"https?://|(?:^|\s)@[A-Za-z0-9_]{4,}")
_PAYMENT_OR_CARD_DETAIL = re.compile(r"(?<!\d)(?:\d[ -]?){8,19}(?!\d)")
_METRIC_CLAIMS = re.compile(r"(ممبر|عضو|اعضا|سابسکرایبر|بازدید|ویو|views|نرخ|درصد|kpi)", re.I)
_CONTROLLED_STATE_CLAIMS = re.compile(
    r"(قطعی|تأیید|تا[یي]ید|ثبت شد|ارسال شد|انجام شد|منتشر شد|رزرو شد|نگه داشته شد)"
)
_UNSUPPORTED_FACT_MARKERS = re.compile(
    r"(ساعت کاری|قانون|قوانین|شرایط|مقررات|پکیج|کانال|جایگاه|تعرفه|پلن)"
)
_SCRIPTED_CONVERSATIONAL_REPLIES = frozenset(
    {
        "حتماً، بفرمایید؛ سؤالتان چیست؟",
    }
)


def rollout_bucket(organization_id: UUID, account_id: UUID, customer_id: UUID) -> int:
    value = f"{organization_id}:{account_id}:{customer_id}".encode()
    return int.from_bytes(hashlib.sha256(value).digest()[:4], "big") % 100


class AutonomyPolicyGate:
    def __init__(self, *, minimum_confidence: float = MINIMUM_CONFIDENCE) -> None:
        if not 0 <= minimum_confidence <= 1:
            raise ValueError("minimum_confidence must be between zero and one")
        self._minimum_confidence = minimum_confidence

    def evaluate(
        self,
        candidate: AutonomyCandidate,
        context: AutonomyReviewContext,
        *,
        now: datetime | None = None,
    ) -> AutonomyDecision:
        reasons: list[AutonomyReason] = []
        decision = candidate.decision
        bucket = rollout_bucket(context.organization_id, context.account_id, context.customer_id)
        if (
            candidate.organization_id != context.organization_id
            or candidate.conversation_id != context.conversation_id
        ):
            reasons.append(AutonomyReason.STALE_CONVERSATION_VERSION)
        if candidate.conversation_version != context.conversation_version:
            reasons.append(AutonomyReason.STALE_CONVERSATION_VERSION)
        if context.conversation_mode is not ConversationMode.AI_ACTIVE:
            reasons.append(AutonomyReason.CONVERSATION_NOT_AI_ACTIVE)
        if not context.organization_enabled:
            reasons.append(AutonomyReason.ORGANIZATION_KILL_SWITCH)
        if not context.account_enabled:
            reasons.append(AutonomyReason.ACCOUNT_KILL_SWITCH)
        if decision.intent not in _ALLOWLIST:
            reasons.append(AutonomyReason.INTENT_NOT_ALLOWLISTED)
        if decision.risk_level is not RiskLevel.LOW:
            reasons.append(AutonomyReason.RISK_NOT_LOW)
        if decision.confidence < self._minimum_confidence:
            reasons.append(AutonomyReason.LOW_CONFIDENCE)
        if decision.requires_human:
            reasons.append(AutonomyReason.HUMAN_REVIEW_REQUIRED)
        if not context.customer_allowlisted and bucket >= context.rollout_percentage:
            reasons.append(AutonomyReason.ROLLOUT_NOT_ELIGIBLE)
        reasons.extend(self._validate_intent_action(candidate))
        reasons.extend(self._validate_evidence_and_claims(candidate))
        reasons = list(dict.fromkeys(reasons))
        disposition = AutonomyDisposition.AUTO_SEND
        if reasons:
            disposition = (
                AutonomyDisposition.HUMAN_REVIEW
                if decision.requires_human or decision.risk_level is RiskLevel.HIGH
                else AutonomyDisposition.DRAFT_ONLY
            )
        return AutonomyDecision(
            id=uuid4(),
            policy_version=POLICY_VERSION,
            disposition=disposition,
            reason_codes=tuple(reasons) if reasons else (AutonomyReason.ALLOWED,),
            rollout_bucket=bucket,
            decided_at=now or datetime.now(UTC),
        )

    @staticmethod
    def _validate_intent_action(candidate: AutonomyCandidate) -> list[AutonomyReason]:
        decision = candidate.decision
        expected = {
            DecisionIntent.GREETING: NextAction.ANSWER,
            DecisionIntent.CLARIFICATION: NextAction.ANSWER,
            DecisionIntent.ORDINARY_QUESTION: NextAction.ANSWER,
            DecisionIntent.CAMPAIGN_REQUIREMENTS: NextAction.ASK_FOR_REQUIREMENTS,
            DecisionIntent.PLAN_EXPLANATION: NextAction.ANSWER,
            DecisionIntent.SLOT_AVAILABILITY: NextAction.ANSWER,
            DecisionIntent.RECEIPT_ACKNOWLEDGMENT: NextAction.ACKNOWLEDGE_RECEIPT,
            DecisionIntent.ORDER_STATUS: NextAction.ANSWER,
        }.get(decision.intent)
        if (
            expected is None
            or decision.next_action is not expected
            or decision.requested_tool is not None
        ):
            return [AutonomyReason.INVALID_INTENT_ACTION]
        if decision.intent is DecisionIntent.CAMPAIGN_REQUIREMENTS and not decision.missing_fields:
            return [AutonomyReason.INVALID_INTENT_ACTION]
        return []

    @staticmethod
    def _validate_evidence_and_claims(candidate: AutonomyCandidate) -> list[AutonomyReason]:
        decision = candidate.decision
        if decision.intent is DecisionIntent.CLARIFICATION:
            return (
                []
                if NonCommercialConversationPolicy().allows(decision.customer_message)
                else [AutonomyReason.UNSUPPORTED_COMMERCIAL_CLAIM]
            )
        evidence_kinds = {item.kind for item in candidate.evidence}
        # The evidence text is set only after selected-fact verification. It
        # permits a grounded writer to mention a supported tariff, availability
        # or state without reopening the deterministic-data boundary.
        grounded = bool(candidate.evidence) and any(
            _normalize(item.customer_safe_text) == _normalize(decision.customer_message)
            for item in candidate.evidence
        )
        if _FORBIDDEN_CLAIMS.search(decision.customer_message.replace("‌", " ")) and not grounded:
            return [AutonomyReason.UNSUPPORTED_COMMERCIAL_CLAIM]
        if _PRICE_CLAIMS.search(decision.customer_message) and (
            EvidenceKind.ELIGIBLE_PLANS not in evidence_kinds
            or decision.intent is not DecisionIntent.PLAN_EXPLANATION
        ):
            return [AutonomyReason.UNSUPPORTED_COMMERCIAL_CLAIM]
        if _AVAILABILITY_CLAIMS.search(decision.customer_message) and (
            EvidenceKind.SLOT_AVAILABILITY not in evidence_kinds
            or decision.intent is not DecisionIntent.SLOT_AVAILABILITY
        ):
            return [AutonomyReason.UNSUPPORTED_COMMERCIAL_CLAIM]
        required = _EVIDENCE_BY_INTENT.get(decision.intent)
        matching = [item for item in candidate.evidence if item.kind is required]
        if required is not None and not matching:
            return [AutonomyReason.TOOL_EVIDENCE_MISSING]
        if matching and matching[0].source_tool != _SOURCE_BY_EVIDENCE[matching[0].kind]:
            return [AutonomyReason.TOOL_EVIDENCE_MISMATCH]
        if matching and _normalize(matching[0].customer_safe_text) != _normalize(
            decision.customer_message
        ):
            return [AutonomyReason.TOOL_EVIDENCE_MISMATCH]
        if required is None and _COMMERCIAL_TERMS.search(decision.customer_message):
            return [AutonomyReason.UNSUPPORTED_COMMERCIAL_CLAIM]
        return []


def _normalize(value: str) -> str:
    return " ".join(value.replace("‌", " ").split())


class NonCommercialConversationPolicy:
    """Allow natural small-talk only when it makes no business or state claim."""

    def allows(self, text: str) -> bool:
        normalized = _normalize(text)
        if normalized in _SCRIPTED_CONVERSATIONAL_REPLIES:
            return False
        if not re.search(r"[\u0600-\u06ff]", normalized):
            return False
        if len(normalized) > 320:
            return False
        if _URL_OR_HANDLE.search(normalized):
            return False
        if _PAYMENT_OR_CARD_DETAIL.search(normalized):
            return False
        if _COMMERCIAL_TERMS.search(normalized):
            return False
        if _METRIC_CLAIMS.search(normalized):
            return False
        if _CONTROLLED_STATE_CLAIMS.search(normalized):
            return False
        return not _UNSUPPORTED_FACT_MARKERS.search(normalized)


class AutonomyMetrics(Protocol):
    def record_evaluation(self, result: AutonomyDecision, candidate: AutonomyCandidate) -> None: ...
    def record_send(self) -> None: ...
    def record_takeover(self) -> None: ...
    def record_correction(self) -> None: ...
    def record_failure(self) -> None: ...


class NullAutonomyMetrics:
    def record_evaluation(self, result: AutonomyDecision, candidate: AutonomyCandidate) -> None:
        return None

    def record_send(self) -> None:
        return None

    def record_takeover(self) -> None:
        return None

    def record_correction(self) -> None:
        return None

    def record_failure(self) -> None:
        return None


class AutonomyUnitOfWork(Protocol):
    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...
    async def load_review_context(
        self, organization_id: UUID, response_id: UUID
    ) -> AutonomyReviewContext: ...
    async def apply_autonomy_decision(
        self, candidate: AutonomyCandidate, result: AutonomyDecision
    ) -> None: ...
    async def commit(self) -> None: ...


class AutonomousMessagingService:
    """Reviews a draft and is the only path that can promote it to PENDING."""

    def __init__(
        self,
        uow_factory: Callable[[], AutonomyUnitOfWork],
        *,
        gate: AutonomyPolicyGate | None = None,
        metrics: AutonomyMetrics | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._gate = gate or AutonomyPolicyGate()
        self._metrics = metrics or NullAutonomyMetrics()

    async def review(
        self,
        candidate: AutonomyCandidate,
        *,
        safe_fallback: ConversationalDecision | None = None,
    ) -> AutonomyDecision:
        async with self._uow_factory() as uow:
            context = await uow.load_review_context(
                candidate.organization_id, candidate.response_id
            )
            result = self._gate.evaluate(candidate, context)
            # An unavailable factual answer must not strand an ordinary customer
            # turn. Substitute only application-owned text, then recheck every
            # authorization gate under the same lock. Never send the blocked text.
            recoverable = {
                AutonomyReason.INVALID_INTENT_ACTION,
                AutonomyReason.TOOL_EVIDENCE_MISSING,
                AutonomyReason.TOOL_EVIDENCE_MISMATCH,
                AutonomyReason.UNSUPPORTED_COMMERCIAL_CLAIM,
                AutonomyReason.INTENT_NOT_ALLOWLISTED,
            }
            replacement = safe_fallback
            if not result.allowed and (
                replacement is not None or set(result.reason_codes) <= recoverable
            ):
                original_reasons = result.reason_codes
                if replacement is None:
                    replacement = ConversationalDecision(
                        intent=DecisionIntent.CLARIFICATION,
                        confidence=candidate.decision.confidence,
                        extracted_requirements={},
                        missing_fields=[],
                        next_action=NextAction.ANSWER,
                        requested_tool=None,
                        requires_human=False,
                        risk_level=RiskLevel.LOW,
                        customer_message=(
                            candidate.decision.customer_message
                            if NonCommercialConversationPolicy().allows(
                                candidate.decision.customer_message
                            )
                            else INFORMATION_UNAVAILABLE
                        ),
                    )
                replacement_candidate = candidate.model_copy(
                    update={"decision": replacement, "evidence": ()}
                )
                replacement_result = self._gate.evaluate(replacement_candidate, context)
                if replacement_result.allowed:
                    candidate = replacement_candidate
                    result = result.model_copy(
                        update={
                            "disposition": replacement_result.disposition,
                            "reason_codes": (
                                AutonomyReason.ALLOWED,
                                AutonomyReason.SAFE_CLARIFICATION_SUBSTITUTED,
                                *original_reasons,
                            ),
                        }
                    )
            await uow.apply_autonomy_decision(candidate, result)
            await uow.commit()
        self._metrics.record_evaluation(result, candidate)
        return result
