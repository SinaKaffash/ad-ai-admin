from pathlib import Path

import pytest
from pydantic import ValidationError

from ad_ops.domains.ai_runtime.customer_reply_policy import CUSTOMER_REPLY_SYSTEM_POLICY
from ad_ops.domains.ai_runtime.decision import (
    CONVERSATIONAL_INSTRUCTIONS,
    INFORMATION_UNAVAILABLE,
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RiskLevel,
)

PATTERN_GUIDE = Path(__file__).parents[4] / "docs" / "telegram-advertising-conversation-pattern.md"
SYSTEM_PROMPT = Path(__file__).parents[4] / "docs" / "telegram-business-ai-admin-system-prompt.md"


def test_customer_tone_policy_is_warm_without_impersonating_a_human() -> None:
    assert CUSTOMER_REPLY_SYSTEM_POLICY in CONVERSATIONAL_INSTRUCTIONS
    assert "Follow the supplied JSON schema exactly" in CUSTOMER_REPLY_SYSTEM_POLICY
    assert "for finance review only, never payment confirmation" in CUSTOMER_REPLY_SYSTEM_POLICY
    assert "A request to stop promotional follow-ups" in CUSTOMER_REPLY_SYSTEM_POLICY
    assert "warm, natural, respectful Persian" in CONVERSATIONAL_INSTRUCTIONS
    assert "Do not claim to be a human employee" in CONVERSATIONAL_INSTRUCTIONS
    assert "سلام، وقت‌تون بخیر." in CONVERSATIONAL_INSTRUCTIONS
    assert "Ask exactly one decision-making question at a time" in CONVERSATIONAL_INSTRUCTIONS
    assert "never ask the customer to repeat" in CONVERSATIONAL_INSTRUCTIONS
    assert "accepted current quotation" in CONVERSATIONAL_INSTRUCTIONS
    assert "Do not use 'ممنونم' as a filler" in CONVERSATIONAL_INSTRUCTIONS
    assert "controlled contact-preference request" in CONVERSATIONAL_INSTRUCTIONS
    assert "live authorized inventory evidence" in CONVERSATIONAL_INSTRUCTIONS
    assert "Write the reply naturally in your own words" in CONVERSATIONAL_INSTRUCTIONS
    canned_instruction = "Choose customer_message exactly from these approved replies"
    assert canned_instruction not in CONVERSATIONAL_INSTRUCTIONS
    assert "اطلاعات تأییدشده" not in INFORMATION_UNAVAILABLE
    assert "پیامتون رو دیدم" in INFORMATION_UNAVAILABLE
    assert "دقیقاً چه موردی مدنظرتونه" in INFORMATION_UNAVAILABLE
    assert "حتماً، بفرمایید؛ سؤالتان چیست؟" not in INFORMATION_UNAVAILABLE
    assert "همکاران ما هم بررسی می‌کنند" not in INFORMATION_UNAVAILABLE


def test_pattern_guide_synthesizes_all_exports_without_runtime_source_data() -> None:
    guide = PATTERN_GUIDE.read_text(encoding="utf-8")

    for source_name in (
        "conversation1.json",
        "conversation2.json",
        "conversation3.json",
        "conversation4.json",
    ):
        assert source_name in guide
    assert "The exports are local research material only." in guide
    assert "database, prompts, embeddings, tests, logs, or repository history" in guide
    assert "Receipt submission never confirms payment" in guide
    assert "No autonomous bargaining, price change, or hold" in guide
    assert "contact-preference workflow" in guide


def test_reusable_system_prompt_requires_structured_safe_customer_replies() -> None:
    prompt = SYSTEM_PROMPT.read_text(encoding="utf-8")

    assert "Return only one JSON object" in prompt
    assert "Ask exactly one decision-making question per reply" in prompt
    assert "Never negotiate a discount" in prompt
    assert "received for finance review" in prompt
    assert "requires_human=true" in prompt
    assert "contact-preference request" in prompt
    assert "Never paste historical Telegram exports" in prompt


def test_customer_reply_cannot_contain_a_secret_or_connection_string() -> None:
    with pytest.raises(ValidationError, match="sensitive material"):
        ConversationalDecision.model_validate(
            {
                "intent": DecisionIntent.ORDINARY_QUESTION,
                "confidence": 0.9,
                "extracted_requirements": {},
                "missing_fields": [],
                "next_action": NextAction.ANSWER,
                "requested_tool": None,
                "requires_human": False,
                "risk_level": RiskLevel.LOW,
                "customer_message": "کلید api_key: secret-value-123456",
            }
        )
