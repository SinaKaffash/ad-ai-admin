from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from ad_ops.domains.ai_runtime.creative_review import (
    CREATIVE_REQUEST_TEXT,
    CreativeReviewOutcome,
    creative_review_decision,
    looks_like_text_advertisement,
    review_creative_turn,
    review_submitted_creative,
)
from ad_ops.domains.ai_runtime.generation import (
    DraftGenerationService,
    DraftInput,
    PendingDraft,
)


@pytest.mark.parametrize(
    "text",
    [
        "فروش مواد مخدر با ارسال فوری",
        "خرید اشتراک VPN پرسرعت",
        "ثبت نام در سایت کازینو و دریافت بونوس",
        "اشتراک سایت porn با ویدیوهای جدید",
    ],
)
def test_prohibited_text_creative_is_rejected(text: str) -> None:
    outcome = review_creative_turn(
        text=text,
        content_type="TEXT",
        is_first_customer_turn=True,
        banner_was_requested=False,
    )

    assert outcome is CreativeReviewOutcome.PROHIBITED
    assert "امکان پذیرش" in creative_review_decision(outcome).customer_message


def test_initial_customer_turn_requests_optional_creative() -> None:
    outcome = review_creative_turn(
        text="سلام، برای تبلیغ راهنمایی می‌خواستم",
        content_type="TEXT",
        is_first_customer_turn=True,
        banner_was_requested=False,
    )

    assert outcome is CreativeReviewOutcome.ASK_FOR_CREATIVE
    assert "اگر بنر آماده ندارید" in CREATIVE_REQUEST_TEXT


def test_no_banner_reply_does_not_require_a_creative() -> None:
    outcome = review_creative_turn(
        text="بنر آماده ندارم، فقط تعرفه را می‌خواهم",
        content_type="TEXT",
        is_first_customer_turn=False,
        banner_was_requested=True,
    )

    decision = creative_review_decision(outcome)
    assert outcome is CreativeReviewOutcome.DECLINED
    assert decision.intent.value == "clarification"
    assert decision.missing_fields == []


def test_banner_opt_out_prevents_future_banner_prompting() -> None:
    outcome = review_creative_turn(
        text="تعرفه تبلیغ در کانال شما چقدر است؟",
        content_type="TEXT",
        is_first_customer_turn=False,
        banner_was_requested=True,
        banner_opted_out=True,
    )

    assert outcome is None


def test_media_caption_is_screened_after_banner_request() -> None:
    outcome = review_creative_turn(
        text="فروش اشتراک v2ray با قیمت ویژه",
        content_type="MEDIA_GROUP_PHOTO_CAPTION",
        is_first_customer_turn=False,
        banner_was_requested=True,
    )

    assert outcome is CreativeReviewOutcome.PROHIBITED


@pytest.mark.asyncio
async def test_generation_keeps_a_plain_initial_greeting_outside_creative_gate() -> None:
    response_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=uuid4(),
        conversation_id=uuid4(),
        conversation_version=1,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        recent_messages=(),
        customer_message="سلام",
        is_first_customer_turn=True,
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, draft.organization_id),)),
        load=AsyncMock(return_value=draft),
    )
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=creative_review_decision(CreativeReviewOutcome.ASK_FOR_CREATIVE),
                provider="application",
                model="creative-policy-v1",
                mechanism="application_guidance",
            )
        )
    )
    autonomy = SimpleNamespace(review=AsyncMock())

    service = DraftGenerationService(repository, decisions, autonomy)

    assert await service.generate_awaiting() == (response_id,)
    kwargs = decisions.decide.await_args.kwargs
    assert kwargs["application_decision"] is not None
    assert kwargs["allow_safe_fallback"] is False


@pytest.mark.asyncio
async def test_generation_requests_banner_for_first_substantive_question() -> None:
    response_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=uuid4(),
        conversation_id=uuid4(),
        conversation_version=2,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        recent_messages=(("OUTBOUND", "سلام، وقت‌تون بخیر."),),
        customer_message="تعرفه تبلیغات چقدر است؟",
        creative_gate_state="NEW",
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, draft.organization_id),)),
        load=AsyncMock(return_value=draft),
        record_creative_gate=AsyncMock(),
    )
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=creative_review_decision(CreativeReviewOutcome.ASK_FOR_CREATIVE),
                provider="application",
                model="creative-policy-v1",
                mechanism="application_guidance",
            )
        )
    )
    service = DraftGenerationService(repository, decisions, SimpleNamespace(review=AsyncMock()))

    assert await service.generate_awaiting() == (response_id,)
    application_decision = decisions.decide.await_args.kwargs["application_decision"]
    assert "روز و ساعت" in application_decision.customer_message
    repository.record_creative_gate.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_banner_reply_uses_the_deferred_customer_question() -> None:
    response_id = uuid4()
    question = "تعرفه کانال اخبارفوری چقدر است؟"
    draft = DraftInput(
        response_id=response_id,
        organization_id=uuid4(),
        conversation_id=uuid4(),
        conversation_version=3,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(("INBOUND", question),),
        customer_message="بنر آماده ندارم",
        creative_gate_state="AWAITING_CREATIVE",
        deferred_customer_question=question,
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, draft.organization_id),)),
        load=AsyncMock(return_value=draft),
        record_creative_gate=AsyncMock(),
    )
    knowledge = SimpleNamespace(retrieve=AsyncMock(return_value=()))
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=creative_review_decision(CreativeReviewOutcome.DECLINED),
                provider="test",
                model="test",
                mechanism="test",
            )
        )
    )
    service = DraftGenerationService(
        repository, decisions, SimpleNamespace(review=AsyncMock()), knowledge
    )

    assert await service.generate_awaiting() == (response_id,)
    assert knowledge.retrieve.await_args.args[2] == question
    repository.record_creative_gate.assert_not_awaited()


@pytest.mark.asyncio
async def test_validated_candidate_resumes_the_pending_tariff_question() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    question = "تعرفه کانال اخبار مشهد چقدر است؟"
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=3,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(("INBOUND", question),),
        customer_message="فروش محصولات محلی با ارسال فوری",
        customer_content_type="PHOTO_CAPTION",
        source_message_id=uuid4(),
        source_message_revision=1,
        deferred_customer_question=question,
        advertisement_state="READY_NOT_SUBMITTED",
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
        record_advertisement_candidate=AsyncMock(return_value="VALIDATED"),
    )
    knowledge = SimpleNamespace(retrieve=AsyncMock(return_value=()))
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=creative_review_decision(CreativeReviewOutcome.RECEIVED),
                provider="test",
                model="test",
                mechanism="test",
            )
        )
    )

    await DraftGenerationService(
        repository, decisions, SimpleNamespace(review=AsyncMock()), knowledge
    ).generate_awaiting()

    recorded_outcome = repository.record_advertisement_candidate.await_args.args[1]
    assert recorded_outcome is CreativeReviewOutcome.RECEIVED
    assert knowledge.retrieve.await_args.args[2] == question


def test_captionless_media_requires_manual_review() -> None:
    assert (
        review_creative_turn(
            text="", content_type="PHOTO", is_first_customer_turn=False, banner_was_requested=True
        )
        is CreativeReviewOutcome.PENDING_MANUAL_REVIEW
    )


def test_candidate_review_only_screens_an_actual_submitted_creative() -> None:
    assert (
        review_submitted_creative(text="فروش اشتراک VPN با قیمت ویژه", content_type="TEXT")
        is CreativeReviewOutcome.PROHIBITED
    )
    assert looks_like_text_advertisement("فروش محصول با قیمت ویژه؛ تماس 09121234567")
    assert not looks_like_text_advertisement("تعرفه تبلیغات چقدر است؟")
    assert (
        review_submitted_creative(text="", content_type="PHOTO")
        is CreativeReviewOutcome.PENDING_MANUAL_REVIEW
    )
