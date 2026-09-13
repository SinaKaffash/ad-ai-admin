import pytest
from pydantic import ValidationError

from ad_ops.domains.ai_runtime.context import (
    RECENT_MESSAGE_LIMIT,
    ContextMessage,
    DecisionContext,
    MessageRole,
)
from ad_ops.domains.ai_runtime.customer_reply_policy import CUSTOMER_REPLY_SYSTEM_POLICY


def make_context(history_size: int) -> DecisionContext:
    return DecisionContext(
        system_policy="Only answer safely.",
        account_persona="Warm Persian advertising desk.",
        workflow_state=(),
        live_tool_facts=(),
        approved_knowledge=(),
        recent_messages=tuple(
            ContextMessage(
                role=(MessageRole.CUSTOMER if index % 2 == 0 else MessageRole.ASSISTANT),
                text=f"پیام قبلی {index}",
            )
            for index in range(history_size)
        ),
        older_summary=None,
        customer_message_batch=(
            ContextMessage(role=MessageRole.CUSTOMER, text="پیام جدید"),
        ),
    )


def test_context_accepts_exactly_ten_prior_messages_with_roles_preserved() -> None:
    context = make_context(RECENT_MESSAGE_LIMIT)

    assert len(context.recent_messages) == 10
    assert context.recent_messages[0].role is MessageRole.CUSTOMER
    assert context.recent_messages[-1].role is MessageRole.ASSISTANT
    assert context.customer_message_batch[0].text not in {
        message.text for message in context.recent_messages
    }


def test_context_rejects_more_than_ten_prior_messages() -> None:
    with pytest.raises(ValidationError):
        make_context(RECENT_MESSAGE_LIMIT + 1)


def test_customer_reply_policy_uses_history_without_trusting_stale_business_facts() -> None:
    assert "Read recent_messages in chronological order" in CUSTOMER_REPLY_SYSTEM_POLICY
    assert "Do not ask for information already present there" in CUSTOMER_REPLY_SYSTEM_POLICY
    assert "Conversation memory is" in CUSTOMER_REPLY_SYSTEM_POLICY
    assert "not authoritative evidence" in CUSTOMER_REPLY_SYSTEM_POLICY
