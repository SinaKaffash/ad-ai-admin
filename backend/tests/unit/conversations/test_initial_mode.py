from types import SimpleNamespace

from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.domains.conversations.persistence import _initial_conversation_mode


def test_new_conversation_defaults_to_draft_only_without_account_opt_in() -> None:
    account = SimpleNamespace(autonomous_messaging_enabled=False, autonomous_rollout_percentage=100)
    assert _initial_conversation_mode(account) == ConversationMode.AI_DRAFT_ONLY.value


def test_new_conversation_enters_ai_active_only_after_positive_rollout_opt_in() -> None:
    account = SimpleNamespace(autonomous_messaging_enabled=True, autonomous_rollout_percentage=100)
    assert _initial_conversation_mode(account) == ConversationMode.AI_ACTIVE.value
