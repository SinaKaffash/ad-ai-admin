from datetime import UTC, datetime
from typing import Self
from uuid import UUID, uuid4

import pytest

from ad_ops.domains.ai_runtime.autonomy import (
    AutonomousMessagingService,
    AutonomyCandidate,
    AutonomyDisposition,
    AutonomyPolicyGate,
    AutonomyReason,
    AutonomyReviewContext,
    EvidenceKind,
    NonCommercialConversationPolicy,
    ToolEvidence,
)
from ad_ops.domains.ai_runtime.decision import (
    INFORMATION_UNAVAILABLE,
    INVITE_QUESTION,
    QUESTION_HANDOFF,
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RequestedTool,
    RiskLevel,
    safe_fallback_decision,
)
from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.infrastructure.autonomy_metrics import InMemoryAutonomyMetrics

NOW = datetime(2026, 9, 7, tzinfo=UTC)


def decision(
    intent: DecisionIntent,
    message: str,
    *,
    action: NextAction = NextAction.ANSWER,
    risk: RiskLevel = RiskLevel.LOW,
    confidence: float = 0.96,
    human: bool = False,
    missing: tuple[str, ...] = (),
) -> ConversationalDecision:
    return ConversationalDecision(
        intent=intent,
        confidence=confidence,
        extracted_requirements={},
        missing_fields=list(missing),
        next_action=action,
        requested_tool=None,
        requires_human=human,
        risk_level=risk,
        customer_message=message,
    )


def evidence(kind: EvidenceKind, text: str) -> ToolEvidence:
    source = {
        EvidenceKind.APPROVED_FAQ: "lookup_approved_knowledge",
        EvidenceKind.ELIGIBLE_PLANS: "get_eligible_plans",
        EvidenceKind.SLOT_AVAILABILITY: "get_slot_availability",
        EvidenceKind.RECEIPT_RECEIVED: "attach_receipt",
        EvidenceKind.ORDER_STATUS: "lookup_status",
    }[kind]
    return ToolEvidence(
        kind=kind,
        source_tool=source,
        source_version="snapshot-7",
        customer_safe_text=text,
    )


def candidate(
    value: ConversationalDecision, evidence_items: tuple[ToolEvidence, ...] = ()
) -> AutonomyCandidate:
    return AutonomyCandidate(
        response_id=uuid4(),
        organization_id=ORG_ID,
        conversation_id=CONVERSATION_ID,
        conversation_version=4,
        decision_run_id=uuid4(),
        decision=value,
        evidence=evidence_items,
        model_latency_ms=42,
        model_cost_minor_units=3,
    )


ORG_ID = uuid4()
ACCOUNT_ID = uuid4()
CUSTOMER_ID = uuid4()
CONVERSATION_ID = uuid4()


def context(**overrides: object) -> AutonomyReviewContext:
    values: dict[str, object] = {
        "organization_id": ORG_ID,
        "account_id": ACCOUNT_ID,
        "conversation_id": CONVERSATION_ID,
        "customer_id": CUSTOMER_ID,
        "conversation_version": 4,
        "conversation_mode": ConversationMode.AI_ACTIVE,
        "organization_enabled": True,
        "account_enabled": True,
        "rollout_percentage": 100,
        "customer_allowlisted": False,
    }
    values.update(overrides)
    return AutonomyReviewContext.model_validate(values)


@pytest.mark.parametrize(
    ("value", "proof"),
    [
        (decision(DecisionIntent.GREETING, "سلام، در خدمتم."), ()),
        (
            decision(DecisionIntent.ORDINARY_QUESTION, "ساعت کاری ما ۹ تا ۱۷ است."),
            (evidence(EvidenceKind.APPROVED_FAQ, "ساعت کاری ما ۹ تا ۱۷ است."),),
        ),
        (
            decision(
                DecisionIntent.CAMPAIGN_REQUIREMENTS,
                "لطفاً هدف کمپین را بفرمایید.",
                action=NextAction.ASK_FOR_REQUIREMENTS,
                missing=("objective",),
            ),
            (),
        ),
        (
            decision(DecisionIntent.PLAN_EXPLANATION, "پلن پایه شامل یک نوبت نمایش است."),
            (evidence(EvidenceKind.ELIGIBLE_PLANS, "پلن پایه شامل یک نوبت نمایش است."),),
        ),
        (
            decision(
                DecisionIntent.SLOT_AVAILABILITY,
                "برای امشب، ساعت ۱۸:۰۰ قابل انتخاب است. کدام ساعت برای شما مناسب‌تر است؟",
            ),
            (
                evidence(
                    EvidenceKind.SLOT_AVAILABILITY,
                    "برای امشب، ساعت ۱۸:۰۰ قابل انتخاب است. کدام ساعت برای شما مناسب‌تر است؟",
                ),
            ),
        ),
        (
            decision(
                DecisionIntent.RECEIPT_ACKNOWLEDGMENT,
                "رسید شما دریافت شد و برای بررسی مالی ارسال می‌شود.",
                action=NextAction.ACKNOWLEDGE_RECEIPT,
            ),
            (
                evidence(
                    EvidenceKind.RECEIPT_RECEIVED,
                    "رسید شما دریافت شد و برای بررسی مالی ارسال می‌شود.",
                ),
            ),
        ),
        (
            decision(DecisionIntent.ORDER_STATUS, "وضعیت سفارش شما: در حال آماده‌سازی."),
            (evidence(EvidenceKind.ORDER_STATUS, "وضعیت سفارش شما: در حال آماده‌سازی."),),
        ),
    ],
)
def test_exact_initial_allowlist_can_pass(value, proof) -> None:
    result = AutonomyPolicyGate().evaluate(candidate(value, proof), context(), now=NOW)
    assert result.disposition is AutonomyDisposition.AUTO_SEND
    assert result.reason_codes == (AutonomyReason.ALLOWED,)


@pytest.mark.parametrize(
    "value",
    [
        decision(DecisionIntent.DISCOUNT_REQUEST, "درخواست تخفیف برای مدیر ارسال شد."),
        decision(
            DecisionIntent.PAYMENT_DISPUTE,
            "موضوع پرداخت برای بررسی ارجاع شد.",
            action=NextAction.HAND_OFF_TO_HUMAN,
            risk=RiskLevel.HIGH,
            human=True,
        ),
        decision(DecisionIntent.SLOT_AVAILABILITY, "جایگاه ساعت ۱۲ خالی است."),
        decision(
            DecisionIntent.HUMAN_REVIEW,
            "تبلیغ شما تأیید و منتشر شد.",
            action=NextAction.HAND_OFF_TO_HUMAN,
            risk=RiskLevel.HIGH,
            human=True,
        ),
        decision(DecisionIntent.ORDINARY_QUESTION, "قیمت اختصاصی شما یک میلیون تومان است."),
        decision(DecisionIntent.ORDINARY_QUESTION, "این جایگاه اکنون در دسترس است."),
        decision(
            DecisionIntent.RECEIPT_ACKNOWLEDGMENT,
            "پرداخت شما تأیید شد.",
            action=NextAction.ACKNOWLEDGE_RECEIPT,
        ),
    ],
)
def test_forbidden_categories_and_claims_never_auto_send(value) -> None:
    proof = (evidence(EvidenceKind.APPROVED_FAQ, value.customer_message),)
    result = AutonomyPolicyGate().evaluate(candidate(value, proof), context(), now=NOW)
    assert result.disposition is not AutonomyDisposition.AUTO_SEND


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"organization_enabled": False}, AutonomyReason.ORGANIZATION_KILL_SWITCH),
        ({"account_enabled": False}, AutonomyReason.ACCOUNT_KILL_SWITCH),
        (
            {"conversation_mode": ConversationMode.AI_DRAFT_ONLY},
            AutonomyReason.CONVERSATION_NOT_AI_ACTIVE,
        ),
        ({"conversation_version": 5}, AutonomyReason.STALE_CONVERSATION_VERSION),
        ({"rollout_percentage": 0}, AutonomyReason.ROLLOUT_NOT_ELIGIBLE),
    ],
)
def test_authoritative_controls_fail_closed(override, reason) -> None:
    result = AutonomyPolicyGate().evaluate(
        candidate(decision(DecisionIntent.GREETING, "سلام، در خدمتم.")),
        context(**override),
        now=NOW,
    )
    assert result.disposition is AutonomyDisposition.DRAFT_ONLY
    assert reason in result.reason_codes


def test_customer_allowlist_overrides_zero_percentage_rollout() -> None:
    result = AutonomyPolicyGate().evaluate(
        candidate(decision(DecisionIntent.GREETING, "سلام، در خدمتم.")),
        context(rollout_percentage=0, customer_allowlisted=True),
        now=NOW,
    )
    assert result.allowed


def test_low_confidence_and_evidence_mismatch_become_drafts() -> None:
    text = "ساعت کاری ما ۹ تا ۱۷ است."
    result = AutonomyPolicyGate().evaluate(
        candidate(
            decision(DecisionIntent.ORDINARY_QUESTION, text, confidence=0.5),
            (evidence(EvidenceKind.APPROVED_FAQ, "متن دیگری"),),
        ),
        context(),
        now=NOW,
    )
    assert result.disposition is AutonomyDisposition.DRAFT_ONLY
    assert AutonomyReason.LOW_CONFIDENCE in result.reason_codes
    assert AutonomyReason.TOOL_EVIDENCE_MISMATCH in result.reason_codes


class FakeUow:
    def __init__(self, review_context: AutonomyReviewContext) -> None:
        self.review_context = review_context
        self.applied = None
        self.committed = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def load_review_context(
        self, organization_id: UUID, response_id: UUID
    ) -> AutonomyReviewContext:
        return self.review_context

    async def apply_autonomy_decision(self, request, result) -> None:
        self.applied = (request, result)

    async def commit(self) -> None:
        self.committed = True


@pytest.mark.asyncio
async def test_service_persists_decision_and_records_bounded_metrics() -> None:
    uow = FakeUow(context())
    metrics = InMemoryAutonomyMetrics()
    service = AutonomousMessagingService(lambda: uow, metrics=metrics)
    result = await service.review(candidate(decision(DecisionIntent.GREETING, "سلام.")))

    assert result.allowed
    assert uow.applied is not None
    assert uow.committed
    snapshot = metrics.snapshot()
    assert snapshot["autonomy.rate"] == 1.0
    assert snapshot["autonomy.latency_ms.total"] == 42
    assert snapshot["autonomy.cost_minor_units.total"] == 3


@pytest.mark.parametrize(
    "text",
    [
        "سلام، وقت شما هم بخیر. در خدمتم، بفرمایید چطور می‌تونم راهنمایی‌تون کنم؟",
        "حتماً، بفرمایید چه سؤالی دارید تا دقیق راهنمایی‌تون کنم.",
        "خواهش می‌کنم، خوشحال می‌شم کمک کنم.",
    ],
)
def test_natural_conversational_replies_need_no_factual_evidence(text) -> None:
    result = AutonomyPolicyGate().evaluate(
        candidate(decision(DecisionIntent.CLARIFICATION, text)), context(), now=NOW
    )
    assert result.allowed


@pytest.mark.parametrize(
    "text",
    [
        "قیمت اختصاصی شما یک میلیون تومان است.",
        "این جایگاه برای فردا خالی است.",
        "کانال خبرفوری ۱۲۰۰۰۰ عضو دارد.",
        "لینک اجرا: https://t.me/example/1",
        "پرداخت شما ثبت شد.",
    ],
)
def test_non_commercial_conversation_policy_blocks_factual_or_controlled_claims(text) -> None:
    assert not NonCommercialConversationPolicy().allows(text)
    result = AutonomyPolicyGate().evaluate(
        candidate(decision(DecisionIntent.CLARIFICATION, text)), context(), now=NOW
    )
    assert result.disposition is not AutonomyDisposition.AUTO_SEND


@pytest.mark.asyncio
async def test_old_canned_question_invitation_is_substituted_before_send() -> None:
    uow = FakeUow(context())
    original = candidate(decision(DecisionIntent.CLARIFICATION, "حتماً، بفرمایید؛ سؤالتان چیست؟"))

    result = await AutonomousMessagingService(lambda: uow).review(original)

    assert result.allowed
    assert AutonomyReason.SAFE_CLARIFICATION_SUBSTITUTED in result.reason_codes
    assert uow.applied[0].decision.customer_message == INFORMATION_UNAVAILABLE


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [INVITE_QUESTION, "ساعت کاری ما ۹ تا ۱۷ است."])
async def test_missing_facts_produce_safe_reply_without_sending_unverified_answer(text) -> None:
    uow = FakeUow(context())
    original = candidate(decision(DecisionIntent.ORDINARY_QUESTION, text))
    result = await AutonomousMessagingService(lambda: uow).review(original)
    assert result.allowed
    assert AutonomyReason.SAFE_CLARIFICATION_SUBSTITUTED in result.reason_codes
    assert AutonomyReason.TOOL_EVIDENCE_MISSING in result.reason_codes
    sent = uow.applied[0]
    expected = text if text == INVITE_QUESTION else INFORMATION_UNAVAILABLE
    assert sent.decision.customer_message == expected
    assert sent.decision_run_id == original.decision_run_id
    assert original.decision.customer_message == text
    assert sent.evidence == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"organization_enabled": False},
        {"account_enabled": False},
        {"conversation_mode": ConversationMode.AI_DRAFT_ONLY},
        {"conversation_mode": ConversationMode.HUMAN_ACTIVE},
        {"conversation_mode": ConversationMode.PAUSED},
        {"conversation_mode": ConversationMode.CLOSED},
        {"conversation_version": 5},
        {"rollout_percentage": 0},
        {"organization_id": uuid4()},
    ],
)
async def test_safe_substitution_never_bypasses_authorization(overrides) -> None:
    uow = FakeUow(context(**overrides))
    original = candidate(decision(DecisionIntent.ORDINARY_QUESTION, "پاسخ بدون منبع"))
    result = await AutonomousMessagingService(lambda: uow).review(original)
    assert not result.allowed
    assert uow.applied[0] == original


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "risk,confidence,human",
    [
        (RiskLevel.HIGH, 0.99, True),
        (RiskLevel.LOW, 0.4, False),
        (RiskLevel.LOW, 0.99, True),
        (RiskLevel.MEDIUM, 0.99, False),
    ],
)
async def test_safe_substitution_keeps_human_and_uncertainty_gates(risk, confidence, human):
    uow = FakeUow(context())
    result = await AutonomousMessagingService(lambda: uow).review(
        candidate(
            decision(
                DecisionIntent.ORDINARY_QUESTION,
                "متن نیازمند بررسی",
                risk=risk,
                confidence=confidence,
                human=human,
            )
        )
    )
    assert not result.allowed


def test_clarification_label_cannot_smuggle_a_factual_answer() -> None:
    result = AutonomyPolicyGate().evaluate(
        candidate(decision(DecisionIntent.CLARIFICATION, "ساعت کاری ما ۹ تا ۱۷ است.")), context()
    )
    assert not result.allowed


@pytest.mark.asyncio
async def test_ordinary_question_requesting_lookup_gets_safe_reply_without_tool_execution():
    uow = FakeUow(context())
    value = decision(DecisionIntent.ORDINARY_QUESTION, INVITE_QUESTION).model_copy(
        update={
            "next_action": NextAction.REQUEST_CONTROLLED_TOOL,
            "requested_tool": RequestedTool.LOOKUP_APPROVED_KNOWLEDGE,
        }
    )
    result = await AutonomousMessagingService(lambda: uow).review(candidate(value))
    assert result.allowed
    assert AutonomyReason.INVALID_INTENT_ACTION in result.reason_codes
    assert AutonomyReason.TOOL_EVIDENCE_MISSING in result.reason_codes
    assert uow.applied[0].decision.customer_message == INVITE_QUESTION
    assert uow.applied[0].decision.requested_tool is None


@pytest.mark.asyncio
async def test_low_risk_unsupported_intent_gets_safe_clarification_instead_of_stalling():
    uow = FakeUow(context())
    value = decision(DecisionIntent.DISCOUNT_REQUEST, "برای من تخفیف بگذارید.")

    result = await AutonomousMessagingService(lambda: uow).review(candidate(value))

    assert result.allowed
    assert AutonomyReason.SAFE_CLARIFICATION_SUBSTITUTED in result.reason_codes
    assert uow.applied[0].decision.customer_message == INFORMATION_UNAVAILABLE


@pytest.mark.asyncio
async def test_application_fallback_replaces_high_risk_model_output_without_bypassing_gates():
    uow = FakeUow(context())
    unsafe_model_decision = decision(
        DecisionIntent.HUMAN_REVIEW,
        "رزرو شما انجام شد.",
        action=NextAction.HAND_OFF_TO_HUMAN,
        risk=RiskLevel.HIGH,
        human=True,
    )

    result = await AutonomousMessagingService(lambda: uow).review(
        candidate(unsafe_model_decision),
        safe_fallback=safe_fallback_decision("میخواستم برای فردا رزرو کنید برام"),
    )

    assert result.allowed
    assert AutonomyReason.SAFE_CLARIFICATION_SUBSTITUTED in result.reason_codes
    assert uow.applied[0].decision.customer_message == QUESTION_HANDOFF
    assert "رزرو شما انجام شد" not in uow.applied[0].decision.customer_message


@pytest.mark.asyncio
async def test_application_fallback_cannot_bypass_conversation_mode():
    uow = FakeUow(context(conversation_mode=ConversationMode.HUMAN_ACTIVE))

    result = await AutonomousMessagingService(lambda: uow).review(
        candidate(
            decision(
                DecisionIntent.HUMAN_REVIEW,
                "نیازمند بررسی است.",
                action=NextAction.HAND_OFF_TO_HUMAN,
                risk=RiskLevel.HIGH,
                human=True,
            )
        ),
        safe_fallback=safe_fallback_decision("برای فردا رزرو کنید"),
    )

    assert not result.allowed
    assert uow.applied[0].decision.intent is DecisionIntent.HUMAN_REVIEW
