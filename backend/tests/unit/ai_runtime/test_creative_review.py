from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from ad_ops.domains.ai_runtime.creative_review import (
    CREATIVE_REQUEST_TEXT,
    CreativeReviewOutcome,
    creative_review_decision,
    review_creative_turn,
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
async def test_generation_uses_application_policy_before_llm_for_initial_turn() -> None:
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
    assert kwargs["application_decision"].customer_message == CREATIVE_REQUEST_TEXT
    assert kwargs["allow_safe_fallback"] is False
