from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from ad_ops.domains.ai_runtime.decision import FAIL_CLOSED_DECISION
from ad_ops.domains.ai_runtime.generation import (
    DraftGenerationService,
    DraftInput,
    PendingDraft,
)
from ad_ops.domains.ai_runtime.orchestration import (
    LeadAction,
    LeadOrchestrator,
    human_handoff_reason,
)


def test_explicit_human_request_is_classified_for_handoff() -> None:
    assert human_handoff_reason("لطفاً با یک کارشناس صحبت کنم") == "CUSTOMER_REQUESTED_HUMAN"
    plan = LeadOrchestrator().plan("لطفاً با یک کارشناس صحبت کنم", ())
    assert plan.action is LeadAction.ESCALATE
    assert plan.requires_human is True


def test_payment_and_legal_disputes_are_classified_for_handoff() -> None:
    assert human_handoff_reason("برای پرداخت اعتراض دارم") == "CUSTOMER_DISPUTE"
    assert human_handoff_reason("این یک شکایت حقوقی است") == "CUSTOMER_DISPUTE"


def test_routine_sales_question_remains_automatic() -> None:
    assert human_handoff_reason("تعرفه تبلیغ در اخبارمشهد چقدره؟") is None


@pytest.mark.asyncio
async def test_explicit_human_request_transfers_conversation_control() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=2,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        recent_messages=(("INBOUND", "لطفاً با کارشناس صحبت کنم"),),
        customer_message="لطفاً با کارشناس صحبت کنم",
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
        handoff=AsyncMock(return_value=True),
    )
    decisions = SimpleNamespace(decide=AsyncMock())

    result = await DraftGenerationService(
        repository, decisions, SimpleNamespace(review=AsyncMock())
    ).generate_awaiting()

    assert result == (response_id,)
    repository.handoff.assert_awaited_once_with(draft, "CUSTOMER_REQUESTED_HUMAN")
    decisions.decide.assert_not_awaited()


@pytest.mark.asyncio
async def test_second_unresolved_factual_turn_hands_off() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=2,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(("INBOUND", "قوانین تبلیغات چیه؟"),),
        customer_message="قوانین تبلیغات چیه؟",
        prior_fact_clarification_sent=True,
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
        handoff=AsyncMock(return_value=True),
    )
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=FAIL_CLOSED_DECISION,
                provider="application",
                model="published-fact-v1",
                mechanism="application_guidance",
            )
        )
    )
    knowledge = SimpleNamespace(retrieve=AsyncMock(return_value=()))

    result = await DraftGenerationService(
        repository, decisions, SimpleNamespace(review=AsyncMock()), knowledge=knowledge
    ).generate_awaiting()

    assert result == (response_id,)
    repository.handoff.assert_awaited_once_with(
        draft, "AUTHORITATIVE_FACT_UNRESOLVED_AFTER_CLARIFICATION"
    )
    decisions.decide.assert_not_awaited()


@pytest.mark.asyncio
async def test_wellbeing_turn_never_hands_off_after_a_fact_clarification() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=2,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(("INBOUND", "سلام وقتتون بخیر باشه\nخوبی شما؟"),),
        customer_message="سلام وقتتون بخیر باشه\nخوبی شما؟",
        prior_fact_clarification_sent=True,
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
        handoff=AsyncMock(return_value=True),
    )
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=FAIL_CLOSED_DECISION,
                provider="test",
                model="test",
                mechanism="test",
            )
        )
    )

    result = await DraftGenerationService(
        repository, decisions, SimpleNamespace(review=AsyncMock()), knowledge=SimpleNamespace()
    ).generate_awaiting()

    assert result == (response_id,)
    repository.handoff.assert_not_awaited()
    decision = decisions.decide.await_args.kwargs["application_decision"]
    assert "احوال‌پرسی" in decision.customer_message


@pytest.mark.asyncio
async def test_first_greeting_batch_is_answered_without_a_provider_or_handoff() -> None:
    """The customer's two quick greeting messages are debounced into one safe AI reply."""

    response_id = uuid4()
    organization_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=1,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(("INBOUND", "سلام وقت بخیر عزیزم"), ("INBOUND", "خوبی؟")),
        customer_message="سلام وقت بخیر عزیزم\nخوبی؟",
        customer_message_parts=("سلام وقت بخیر عزیزم", "خوبی؟"),
        is_first_customer_turn=True,
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
        handoff=AsyncMock(return_value=True),
    )
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=FAIL_CLOSED_DECISION,
                provider="application",
                model="published-fact-v1",
                mechanism="application_guidance",
            )
        )
    )

    result = await DraftGenerationService(
        repository, decisions, SimpleNamespace(review=AsyncMock()), knowledge=SimpleNamespace()
    ).generate_awaiting()

    assert result == (response_id,)
    repository.handoff.assert_not_awaited()
    assert decisions.decide.await_args.kwargs["application_decision"].customer_message.startswith(
        "سلام، وقت‌تون بخیر. ممنون از احوال‌پرسی‌تون"
    )
