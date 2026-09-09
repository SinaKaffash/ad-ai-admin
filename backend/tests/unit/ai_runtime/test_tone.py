import pytest
from pydantic import ValidationError

from ad_ops.domains.ai_runtime.decision import (
    CONVERSATIONAL_INSTRUCTIONS,
    INFORMATION_UNAVAILABLE,
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RiskLevel,
)


def test_customer_tone_policy_is_warm_without_impersonating_a_human() -> None:
    assert "warm, natural, respectful Persian" in CONVERSATIONAL_INSTRUCTIONS
    assert "Do not claim to be a human employee" in CONVERSATIONAL_INSTRUCTIONS
    assert "اطلاعات تأییدشده" not in INFORMATION_UNAVAILABLE
    assert "راهنمایی‌تان" in INFORMATION_UNAVAILABLE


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
