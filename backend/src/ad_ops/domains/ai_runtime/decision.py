"""Strict, non-executable output contract for conversational AI decisions."""

import re
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class DecisionIntent(StrEnum):
    GREETING = "greeting"
    ORDINARY_QUESTION = "ordinary_question"
    CAMPAIGN_REQUIREMENTS = "campaign_requirements"
    PLAN_EXPLANATION = "plan_explanation"
    DISCOUNT_REQUEST = "discount_request"
    RECEIPT_ACKNOWLEDGMENT = "receipt_acknowledgment"
    PAYMENT_DISPUTE = "payment_dispute"
    SLOT_AVAILABILITY = "slot_availability"
    ORDER_STATUS = "order_status"
    HUMAN_REQUEST = "human_request"
    HUMAN_REVIEW = "human_review"


class NextAction(StrEnum):
    ANSWER = "answer"
    ASK_FOR_REQUIREMENTS = "ask_for_requirements"
    ACKNOWLEDGE_RECEIPT = "acknowledge_receipt"
    REQUEST_CONTROLLED_TOOL = "request_controlled_tool"
    HAND_OFF_TO_HUMAN = "hand_off_to_human"


class RequestedTool(StrEnum):
    """Allowlisted narrow tools. A decision names one but this runtime never executes it."""

    LOOKUP_APPROVED_KNOWLEDGE = "lookup_approved_knowledge"
    CAPTURE_REQUIREMENTS = "capture_requirements"
    GET_ELIGIBLE_PLANS = "get_eligible_plans"
    GET_SLOT_AVAILABILITY = "get_slot_availability"
    DRAFT_QUOTATION = "draft_quotation"
    REQUEST_SLOT_HOLD = "request_slot_hold"
    SUBMIT_DISCOUNT_REQUEST = "submit_discount_request"
    ATTACH_RECEIPT = "attach_receipt"
    LOOKUP_STATUS = "lookup_status"
    ESCALATE_TO_HUMAN = "escalate_to_human"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


NonEmptyText = Annotated[str, Field(min_length=1, max_length=4000)]


class ConversationalDecision(BaseModel):
    """Untrusted provider output after strict schema and policy validation."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    intent: DecisionIntent
    confidence: Annotated[float, Field(ge=0, le=1)]
    extracted_requirements: dict[str, JsonValue]
    missing_fields: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(max_length=32)
    next_action: NextAction
    requested_tool: RequestedTool | None
    requires_human: bool
    risk_level: RiskLevel
    customer_message: NonEmptyText

    @model_validator(mode="after")
    def validate_safe_shape(self) -> "ConversationalDecision":
        has_tool_action = self.next_action is NextAction.REQUEST_CONTROLLED_TOOL
        if has_tool_action != (self.requested_tool is not None):
            raise ValueError("requested_tool must be present only for request_controlled_tool")
        if self.risk_level is RiskLevel.HIGH and not self.requires_human:
            raise ValueError("high-risk decisions require human review")
        if self.intent in {
            DecisionIntent.PAYMENT_DISPUTE,
            DecisionIntent.HUMAN_REQUEST,
        } and (not self.requires_human or self.next_action is not NextAction.HAND_OFF_TO_HUMAN):
            raise ValueError("this intent must be handed to a human")
        if not re.search(r"[\u0600-\u06ff]", self.customer_message):
            raise ValueError("customer_message must be a Persian-language draft")
        return self


FAIL_CLOSED_DECISION = ConversationalDecision.model_validate_json(
    """{
      "intent": "human_review",
      "confidence": 0.0,
      "extracted_requirements": {},
      "missing_fields": [],
      "next_action": "hand_off_to_human",
      "requested_tool": null,
      "requires_human": true,
      "risk_level": "high",
      "customer_message": "این گفتگو برای بررسی به کارشناس ارجاع شد."
    }"""
)
