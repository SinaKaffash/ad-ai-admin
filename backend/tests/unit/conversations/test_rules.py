from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ad_ops.domains.conversations.entities import ConversationMode, OutboundContext
from ad_ops.domains.conversations.service import (
    reply_eligibility_failure,
    reply_window_open,
    validate_mode_transition,
)
from ad_ops.shared.errors import ApplicationError


def test_reply_window_is_inclusive_at_24_hours() -> None:
    now = datetime(2026, 1, 2, tzinfo=UTC)

    assert reply_window_open(now - timedelta(hours=24), now)
    assert not reply_window_open(now - timedelta(hours=24, microseconds=1), now)
    assert not reply_window_open(None, now)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"account_active": False}, "MESSAGING_ACCOUNT_DISABLED"),
        ({"connection_active": False}, "TELEGRAM_CONNECTION_REVOKED"),
        ({"can_reply": False}, "TELEGRAM_REPLY_NOT_ALLOWED"),
        ({"chat_type": "group"}, "TELEGRAM_REPLY_WINDOW_CLOSED"),
        ({"latest_inbound_at": None}, "TELEGRAM_REPLY_WINDOW_CLOSED"),
        ({"token_secret_ref": None}, "TELEGRAM_CREDENTIAL_NOT_CONFIGURED"),
    ],
)
def test_ineligible_reply_has_stable_escalation_code(change, expected) -> None:
    now = datetime(2026, 1, 2, tzinfo=UTC)
    values = {
        "organization_id": uuid4(),
        "account_id": uuid4(),
        "conversation_id": uuid4(),
        "external_chat_id": 1,
        "chat_type": "private",
        "external_connection_id": "bc",
        "token_secret_ref": "env:TOKEN",
        "latest_inbound_at": now,
        "account_active": True,
        "connection_active": True,
        "can_reply": True,
    }
    values.update(change)

    assert reply_eligibility_failure(OutboundContext(**values), now) == expected


def test_closed_conversation_can_only_reopen_under_human_control() -> None:
    validate_mode_transition(ConversationMode.CLOSED, ConversationMode.HUMAN_ACTIVE)

    with pytest.raises(ApplicationError) as caught:
        validate_mode_transition(ConversationMode.CLOSED, ConversationMode.AI_ACTIVE)
    assert caught.value.code == "CONVERSATION_MODE_TRANSITION_INVALID"
