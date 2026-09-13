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
from ad_ops.domains.ai_runtime.knowledge import PublishedFact


@pytest.mark.asyncio
async def test_catalog_lookup_uses_recent_customer_channel_reference_for_tariff_request() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    account_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=3,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=account_id,
        recent_messages=(
            ("INBOUND", "من میخواستم در کانال خبرفوری تبلیغ کنم"),
            ("OUTBOUND", "لطفاً نام کانال را بفرمایید"),
            ("INBOUND", "لطفا فقط تعرفه تبلیغ را بفرمایید"),
        ),
        customer_message="لطفا فقط تعرفه تبلیغ را بفرمایید",
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
    )
    knowledge = SimpleNamespace(retrieve=AsyncMock(return_value=()))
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
    autonomy = SimpleNamespace(review=AsyncMock())

    service = DraftGenerationService(repository, decisions, autonomy, knowledge=knowledge)

    assert await service.generate_awaiting() == (response_id,)
    assert knowledge.retrieve.await_args.args[2] == "لطفا فقط تعرفه تبلیغ را بفرمایید"
    context = knowledge.retrieve.await_args.kwargs["channel_context"]
    assert "کانال خبرفوری" in context
    assert "تعرفه تبلیغ" in context
    assert "لطفاً نام کانال" not in context


@pytest.mark.asyncio
async def test_catalog_lookup_uses_durable_customer_channel_memory_beyond_recent_window() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=3,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        # The short model context no longer contains the original channel name.
        recent_messages=(("INBOUND", "چقدر ممبر دارد؟"),),
        customer_message="چقدر ممبر دارد؟",
        customer_channel_history=(
            "من میخواستم در کانال خبرفوری تبلیغ کنم",
            "لطفا ممبرش را بفرمایید",
            "چقدر ممبر دارد؟",
        ),
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
    )
    knowledge = SimpleNamespace(retrieve=AsyncMock(return_value=()))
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
    autonomy = SimpleNamespace(review=AsyncMock())

    service = DraftGenerationService(repository, decisions, autonomy, knowledge=knowledge)

    assert await service.generate_awaiting() == (response_id,)
    assert knowledge.retrieve.await_args.kwargs["channel_context"] == "\n".join(
        draft.customer_channel_history
    )


@pytest.mark.asyncio
async def test_greeting_does_not_retrigger_a_tariff_from_prior_customer_context() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    greeting = "سلام خوبی داداش"
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=4,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(
            ("INBOUND", "لطفا تعرفه تبلیغ در کانال خبرفوری را بفرمایید"),
            ("OUTBOUND", "تعرفه‌های منتشرشده برای تبلیغ در کانال خبرفوری..."),
            ("INBOUND", greeting),
        ),
        customer_message=greeting,
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
    )
    knowledge = SimpleNamespace(retrieve=AsyncMock(return_value=()))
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
    autonomy = SimpleNamespace(review=AsyncMock())

    service = DraftGenerationService(repository, decisions, autonomy, knowledge=knowledge)

    assert await service.generate_awaiting() == (response_id,)
    assert knowledge.retrieve.await_args.args[2] == greeting
    assert "تعرفه تبلیغ" in knowledge.retrieve.await_args.kwargs["channel_context"]


@pytest.mark.asyncio
async def test_catalog_profile_answer_bypasses_the_model_and_is_preserved_verbatim() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    answer = "اطلاعات منتشرشده کانال:\n«خبرفوری»:\n• تعداد اعضا: 1,234,567"
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=5,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(("INBOUND", "کانال خبرفوری چقدر ممبر دارد؟"),),
        customer_message="کانال خبرفوری چقدر ممبر دارد؟",
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
    )
    knowledge = SimpleNamespace(
        retrieve=AsyncMock(
            return_value=(
                PublishedFact(
                    "catalog:channel-profile",
                    None,
                    "اطلاعات کانال",
                    answer,
                    "catalog_channel_summary",
                    (f"channel:{uuid4()}",),
                ),
            )
        )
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
    autonomy = SimpleNamespace(review=AsyncMock())

    service = DraftGenerationService(repository, decisions, autonomy, knowledge=knowledge)

    assert await service.generate_awaiting() == (response_id,)
    application_decision = decisions.decide.await_args.kwargs["application_decision"]
    assert application_decision.customer_message == answer
    assert application_decision.selected_source_ids == ["catalog:channel-profile"]
    assert decisions.decide.await_args.kwargs["response_category"].value == "published_answer"


@pytest.mark.asyncio
async def test_published_policy_answer_is_passed_to_the_customer_model() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    answer = "متن تبلیغ باید پیش از انتشار با قوانین کانال مطابقت داشته باشد."
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=6,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(
            ("INBOUND", "یک سوال دیگه داشتم"),
            ("OUTBOUND", "حتماً، بفرمایید؛ سؤالتان چیست؟"),
            ("INBOUND", "چه قوانینی برای درج تبلیغات وجود داره؟"),
        ),
        customer_message="چه قوانینی برای درج تبلیغات وجود داره؟",
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
    )
    knowledge = SimpleNamespace(
        retrieve=AsyncMock(
            return_value=(
                PublishedFact(
                    "content:published-policy",
                    None,
                    "قوانین درج تبلیغات",
                    answer,
                    "policy",
                    ("policy:published-policy:v2",),
                ),
            )
        )
    )
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=FAIL_CLOSED_DECISION,
                provider="application",
                model="published-fact-v1",
                mechanism="published_catalog_guidance",
            )
        )
    )
    autonomy = SimpleNamespace(review=AsyncMock())

    service = DraftGenerationService(repository, decisions, autonomy, knowledge=knowledge)

    assert await service.generate_awaiting() == (response_id,)
    assert "application_decision" not in decisions.decide.await_args.kwargs
    assert decisions.decide.await_args.kwargs["context"].approved_knowledge[0].content == answer
    assert knowledge.retrieve.await_args.args[2] == draft.customer_message


@pytest.mark.asyncio
async def test_unmatched_policy_question_uses_immediate_application_fallback() -> None:
    response_id = uuid4()
    organization_id = uuid4()
    question = "چه قوانینی برای درج تبلیغات وجود داره؟"
    draft = DraftInput(
        response_id=response_id,
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=7,
        conversation_mode="AI_ACTIVE",
        account_name="Advertising Desk",
        account_id=uuid4(),
        recent_messages=(("INBOUND", "یک سوال دیگه داشتم"), ("INBOUND", question)),
        customer_message=question,
    )
    repository = SimpleNamespace(
        awaiting=AsyncMock(return_value=(PendingDraft(response_id, organization_id),)),
        load=AsyncMock(return_value=draft),
    )
    knowledge = SimpleNamespace(retrieve=AsyncMock(return_value=()))
    decisions = SimpleNamespace(
        decide=AsyncMock(
            return_value=SimpleNamespace(
                run_id=uuid4(),
                decision=FAIL_CLOSED_DECISION,
                provider="application",
                model="published-fact-v1",
                mechanism="published_catalog_guidance",
            )
        )
    )
    autonomy = SimpleNamespace(review=AsyncMock())

    service = DraftGenerationService(repository, decisions, autonomy, knowledge=knowledge)

    assert await service.generate_awaiting() == (response_id,)
    application_decision = decisions.decide.await_args.kwargs["application_decision"]
    assert application_decision.customer_message
    assert decisions.decide.await_args.kwargs["response_category"].value == "knowledge_handoff"
    assert decisions.decide.await_args.kwargs["context"].workflow_state[2].value is True
    fallback = autonomy.review.await_args.kwargs["safe_fallback"]
    assert fallback.customer_message
    assert not fallback.requires_human
    assert fallback.risk_level.value == "low"
