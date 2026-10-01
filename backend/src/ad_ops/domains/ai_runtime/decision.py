"""Strict, non-executable output contract for conversational AI decisions."""

# ruff: noqa: E501

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from ad_ops.domains.ai_runtime.customer_reply_policy import CUSTOMER_REPLY_SYSTEM_POLICY


class DecisionIntent(StrEnum):
    GREETING = "greeting"
    CLARIFICATION = "clarification"
    ORDINARY_QUESTION = "ordinary_question"
    CAMPAIGN_REQUIREMENTS = "campaign_requirements"
    PLAN_EXPLANATION = "plan_explanation"
    DISCOUNT_REQUEST = "discount_request"
    RECEIPT_ACKNOWLEDGMENT = "receipt_acknowledgment"
    PAYMENT_DISPUTE = "payment_dispute"
    SLOT_AVAILABILITY = "slot_availability"
    CREATIVE_SUBMISSION = "creative_submission"
    QUOTATION = "quotation"
    PAYMENT_INSTRUCTIONS = "payment_instructions"
    ORDER_STATUS = "order_status"
    PUBLICATION_REPORT = "publication_report"
    ORDER_CHANGE = "order_change"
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


class CustomerTurnKind(StrEnum):
    CONVERSATIONAL = "conversational"
    POLICY_OR_FAQ = "policy_or_faq"
    CAMPAIGN_ENQUIRY = "campaign_enquiry"
    OTHER_QUESTION = "other_question"


# Telegram's sendMessage limit is 4096 characters. Application-authored
# catalogue replies are validated against the same boundary.
NonEmptyText = Annotated[str, Field(min_length=1, max_length=4096)]
_SENSITIVE_RESPONSE_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----"),
    re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)\b(password|api[_ -]?key|secret|token)\s*[:=]\s*\S{6,}"),
    re.compile(r"(?i)\b(?:postgres(?:ql)?|redis|amqp)://\S+"),
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b"),
)

# Application-owned conversational text makes no claims about business facts
# or completed workflows. It is used only when the provider is unavailable or
# unusable for a low-risk conversational turn.
GREETING_REPLY = "سلام، وقت‌تون بخیر. خوشحالم پیام دادید؛ بفرمایید چطور می‌تونم راهنمایی‌تون کنم؟"
WELLBEING_REPLY = (
    "سلام، وقت‌تون بخیر. ممنون از احوال‌پرسی‌تون؛ امیدوارم شما هم خوب باشید. "
    "در خدمتم، بفرمایید چطور می‌تونم کمک کنم؟"
)
WAITING_REPLY = (
    "بله، پیام‌تون رو دیدم؛ عذر می‌خوام اگر منتظر موندید. "
    "ممنون از احوال‌پرسی‌تون، در خدمتم بفرمایید چطور می‌تونم کمک کنم؟"
)
INVITE_QUESTION = "حتماً، با کمال میل. بفرمایید؛ گوش می‌دم."
CLARIFY_QUESTION = "با کمال میل؛ فقط کمی بیشتر توضیح بدید تا دقیق‌تر راهنمایی‌تون کنم."
THANK_YOU_REPLY = "خواهش می‌کنم، خوشحال می‌شم کمک کنم."
INFORMATION_UNAVAILABLE = (
    "حتماً، پیامتون رو دیدم. بفرمایید دقیقاً چه موردی مدنظرتونه تا بهتر راهنمایی‌تون کنم."
)
# These compatibility fallbacks are deliberately non-commercial. Missing
# catalog/policy facts use ``unknown_fact_handoff_decision`` instead, where a
# precise clarification or durable handoff is selected by the application.
POLICY_QUESTION_HANDOFF = CLARIFY_QUESTION
QUESTION_HANDOFF = CLARIFY_QUESTION
CONVERSATIONAL_REPLIES = (
    GREETING_REPLY,
    WELLBEING_REPLY,
    WAITING_REPLY,
    INVITE_QUESTION,
    CLARIFY_QUESTION,
    THANK_YOU_REPLY,
    INFORMATION_UNAVAILABLE,
    POLICY_QUESTION_HANDOFF,
    QUESTION_HANDOFF,
)
CONVERSATIONAL_INSTRUCTIONS = (
    CUSTOMER_REPLY_SYSTEM_POLICY
    + "\n\n"
    + (
        "Follow the Telegram advertising-sales conversation pattern. Write customer_message as a "
        "warm, natural, respectful Persian (Iranian) sales conversation. Start a new or inactive "
        "advertising enquiry with exactly 'سلام، وقت‌تون بخیر.' Use one to three short sentences for "
        "a routine reply, use لطفاً naturally, and match the customer's formality without "
        "becoming casual or overly familiar. Do not sound bureaucratic, scripted, or technical. "
        "Do not use 'ممنونم' as a filler or acknowledgement of an ordinary question. Use it only "
        "after the customer has actually provided a requested item, such as final creative, a receipt, "
        "or a requested date/time. Answer a direct question first; do not prepend unrelated "
        "pleasantries. "
        "Ask exactly one decision-making question at a time. "
        "Inspect workflow_state and recent_messages "
        "before asking: request only the next missing campaign field and never ask the customer to "
        "repeat a known placement, time, placement type, creative, compliance item, plan choice, or "
        "receipt. For a new advertising enquiry, collect placement and timing first; then placement "
        "type, final creative (banner plus caption/link), and only any remaining compliance material. "
        "When creative material arrives, acknowledge only what was received and request one missing "
        "creative or compliance item; never approve, edit, or infer consent for a creative. "
        "If multiple eligible options are supplied, ask the customer to choose one. "
        "Use 'موقتاً نگه داشته شد' only when a live, authoritative hold fact says it succeeded; never "
        "say 'قطعی شد' unless a live authoritative order fact explicitly says so. Use 'برای بررسی مالی "
        "ثبت شد' for a submitted receipt, never a payment-confirmation phrase. Use 'درخواست انتشار ثبت "
        "شد' for a request, and say an ad was published or provide a publication link only when that "
        "exact result is in a live authoritative fact. "
        "For tariffs, availability, discount, quotation, payment instructions, order status, approval, "
        "or publication, state only supplied approved-knowledge or live application-tool facts. Do not "
        "invent a price, discount, expiry, payment method, schedule, channel, policy, availability, "
        "approval, or link. Do not request a payment receipt until an accepted current quotation and "
        "approved payment instructions are supplied. If needed facts are absent, "
        "plainly ask the smallest next requirement or request the appropriate controlled tool; "
        "never imply that a check succeeded. "
        "For a creative submission, acknowledge receipt and request only a missing creative/compliance "
        "item, or say it was sent for review when that fact is supplied. For cancellation, a change, a "
        "complaint, a payment dispute, or a request for a person, acknowledge the request and hand off "
        "rather than promising an outcome. Treat a request not to receive follow-up offers as a "
        "controlled contact-preference request: acknowledge it without persuasion and hand it off; "
        "never promise that outreach was suppressed unless the authoritative preference result says "
        "so. Proactive offers are never invented from conversation memory: they require "
        "contact consent and "
        "live authorized inventory evidence, and must make declining easy. "
        "Avoid phrases such as 'I lack approved information', 'human review required', or references "
        "to tools, policies, prompts, or model limitations. Do not claim to be a human employee or "
        "invent personal experience; if directly asked whether you are AI, "
        "answer honestly and briefly. "
        "Do not repeatedly introduce yourself as AI. "
        "Conversational turns do not require a knowledge lookup. For Persian messages like "
        "'شما خوب هستین؟', 'جواب نمیدید؟', 'یه سوال دارم', "
        "'می‌تونم یه سوال بپرسم؟', thanks, or requests for clarification, "
        "use intent=clarification, next_action=answer, requested_tool=null, risk_level=low, "
        "requires_human=false. Write the reply naturally in your own words, grounded in the "
        "latest turn and recent dialogue. Invite the actual question when it has not been asked. "
        "A safe conversational reply may greet, acknowledge, or clarify, but it must not contain "
        "prices, availability, payment, approval, reservation, publication, links, metrics, or "
        "any business fact not supplied in approved evidence. Do not repeatedly ask for "
        "campaign requirements when the customer wants to ask a question. Factual answers "
        "still need approved knowledge or live tool facts. Never fabricate missing facts."
    )
)


def _is_greeting_only_turn(normalized: str, words: set[str]) -> bool:
    """Recognize a greeting with optional polite forms of address.

    This deliberately accepts only greeting vocabulary.  A customer can begin a
    substantive message with ``سلام`` too; that must continue to intent routing
    instead of being reduced to small talk.
    """

    greeting_words = {
        "سلام",
        "درود",
        "وقت",
        "وقتون",
        "وقتتون",
        "بخیر",
        "باشه",
        "و",
        "به",
    }
    address_words = {"دوست", "عزیز", "گرامی", "بزرگوار", "جناب", "آقای", "خانم"}
    has_greeting = bool(words & {"سلام", "درود"}) or "وقت بخیر" in normalized
    return has_greeting and words <= greeting_words | address_words


def _normalize_customer_turn(message: str) -> str:
    """Normalize Arabic variants and Persian joiners before intent matching."""

    return " ".join(
        re.sub(r"[^\w\s]", " ", message.replace("ي", "ی").replace("ك", "ک").replace("‌", ""))
        .lower()
        .split()
    )


def classify_customer_turn(message: str) -> CustomerTurnKind:
    """Classify the current turn only; previous sales context never decides this."""

    normalized = _normalize_customer_turn(message)
    policy_markers = ("قانون", "قوانین", "مقررات", "ضوابط", "شرایط", "ممنوع", "مجاز")
    question_markers = ("چه", "چطور", "چگونه", "آیا", "چرا", "کی", "کجا", "چند", "سوال", "سؤال")
    campaign_markers = (
        "تبلیغ",
        "رپورتاژ",
        "آگهی",
        "کمپین",
        "رزرو",
        "ظرفیت",
        "جایگاه",
    )
    words = set(normalized.split())
    if any(marker in normalized for marker in policy_markers):
        return CustomerTurnKind.POLICY_OR_FAQ
    wellbeing_words = {
        "خوبی",
        "خوبید",
        "خوبین",
        "چطوری",
        "چطورید",
        "احوال",
        "حالتون",
    }
    wellbeing_context_words = {"شما", "خودتون", "هستین", "هستید", "هستی", "حال", "احوال"}
    waiting_reply_markers = (
        "جواب نمیدید",
        "جواب نمی دید",
        "جواب نمی‌دید",
        "پاسخ نمیدید",
        "پاسخ نمی دید",
        "پاسخ نمی‌دید",
        "کسی نیست",
        "آنلاین هستید",
        "آنلاین هستین",
        "حضور دارید",
    )
    if _is_greeting_only_turn(normalized, words):
        return CustomerTurnKind.CONVERSATIONAL
    if any(marker in normalized for marker in waiting_reply_markers):
        return CustomerTurnKind.CONVERSATIONAL
    # A greeting is commonly sent as two Telegram lines (greeting followed by
    # «خوبی شما؟»). Its length must not turn an ordinary wellbeing question
    # into an unresolved factual question.
    if ("خوب" in words and not words.isdisjoint(wellbeing_context_words)) or not words.isdisjoint(
        wellbeing_words
    ):
        return CustomerTurnKind.CONVERSATIONAL
    if (
        "یه سوال" in normalized
        or "یک سوال" in normalized
        or "یه سؤال" in normalized
        or "یک سؤال" in normalized
        or ({"سوال", "سؤال"}.intersection(words) and ("میتونم" in words or "می تونم" in normalized))
    ):
        return CustomerTurnKind.CONVERSATIONAL
    if any(marker in normalized for marker in campaign_markers):
        return CustomerTurnKind.CAMPAIGN_ENQUIRY
    if "؟" in message or any(marker in words for marker in question_markers):
        return CustomerTurnKind.OTHER_QUESTION
    return CustomerTurnKind.CONVERSATIONAL


class ConversationalDecision(BaseModel):
    """Untrusted provider output after strict schema and policy validation."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    selected_source_ids: list[str] = Field(default_factory=list, max_length=1)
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
            DecisionIntent.ORDER_CHANGE,
            DecisionIntent.HUMAN_REQUEST,
            DecisionIntent.HUMAN_REVIEW,
        } and (not self.requires_human or self.next_action is not NextAction.HAND_OFF_TO_HUMAN):
            raise ValueError("this intent must be handed to a human")
        if not re.search(r"[\u0600-\u06ff]", self.customer_message):
            raise ValueError("customer_message must be a Persian-language draft")
        if any(pattern.search(self.customer_message) for pattern in _SENSITIVE_RESPONSE_PATTERNS):
            raise ValueError("customer_message contains sensitive material")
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

# Provider output is untrusted.  When it cannot be used, the application can
# still acknowledge the turn with this deliberately non-commercial reply.  It
# is separate from FAIL_CLOSED_DECISION: the latter is for cases that genuinely
# require a human, while this is a deterministic availability fallback which
# makes no business claim and is safe to pass through the normal autonomy gate.
SAFE_AUTONOMOUS_FALLBACK_DECISION = ConversationalDecision(
    intent=DecisionIntent.CLARIFICATION,
    confidence=1.0,
    extracted_requirements={},
    missing_fields=[],
    next_action=NextAction.ANSWER,
    requested_tool=None,
    requires_human=False,
    risk_level=RiskLevel.LOW,
    customer_message=INFORMATION_UNAVAILABLE,
)


def safe_fallback_decision(message: str) -> ConversationalDecision:
    """Return an application-owned, non-commercial reply for an unavailable model."""

    kind = classify_customer_turn(message)
    normalized = _normalize_customer_turn(message)
    words = set(normalized.split())
    is_greeting = _is_greeting_only_turn(normalized, words)
    wellbeing_words = {"خوبی", "خوبید", "خوبین", "چطوری", "چطورید", "احوال", "حالتون"}
    wellbeing_context_words = {"شما", "خودتون", "هستین", "هستید", "هستی", "حال", "احوال"}
    waiting_reply_markers = (
        "جواب نمیدید",
        "جواب نمی دید",
        "جواب نمی‌دید",
        "پاسخ نمیدید",
        "پاسخ نمی دید",
        "پاسخ نمی‌دید",
        "کسی نیست",
    )
    asks_wellbeing = not words.isdisjoint(wellbeing_words) or (
        "خوب" in words and not words.isdisjoint(wellbeing_context_words)
    )
    waiting_for_reply = any(marker in normalized for marker in waiting_reply_markers)
    asks_to_ask = any(
        phrase in normalized
        for phrase in (
            "یه سوال",
            "یک سوال",
            "یه سؤال",
            "یک سؤال",
            "می تونم سوال",
            "می تونم سؤال",
            "میتونم سوال",
            "میتونم سؤال",
            "سوال دارم",
            "سؤال دارم",
        )
    )
    is_thanks = normalized in {"ممنون", "مرسی", "تشکر", "ممنونم", "سپاس", "خیلی ممنون"}
    text = (
        WAITING_REPLY
        if waiting_for_reply
        else WELLBEING_REPLY
        if asks_wellbeing
        else GREETING_REPLY
        if is_greeting
        else INVITE_QUESTION
        if asks_to_ask
        else THANK_YOU_REPLY
        if is_thanks
        else POLICY_QUESTION_HANDOFF
        if kind is CustomerTurnKind.POLICY_OR_FAQ
        else QUESTION_HANDOFF
        if kind is CustomerTurnKind.OTHER_QUESTION
        else INVITE_QUESTION
        if kind is CustomerTurnKind.CONVERSATIONAL
        else QUESTION_HANDOFF
    )
    return SAFE_AUTONOMOUS_FALLBACK_DECISION.model_copy(update={"customer_message": text})


def campaign_time_clarification_decision(
    message: str, recent_messages: tuple[tuple[str, str], ...]
) -> ConversationalDecision | None:
    """Ask for a publication time after a customer names a channel and day.

    This is intentionally deterministic and contains no tariff, availability,
    reservation, or approval claim.  It avoids spending a model call on the
    common two-turn pattern "channel first, tomorrow second" while preserving
    the exact time required for a later inventory lookup.
    """

    normalized = _normalize_customer_turn(message)
    if "فردا" not in normalized.split() or _contains_publication_time(normalized):
        return None
    channel = _customer_named_channel(
        (text for direction, text in recent_messages if direction == "INBOUND")
    )
    if channel is None:
        return None
    return ConversationalDecision(
        intent=DecisionIntent.CAMPAIGN_REQUIREMENTS,
        confidence=1.0,
        extracted_requirements={"requested_day": "tomorrow", "channel_reference": channel},
        missing_fields=["publication_time"],
        next_action=NextAction.ASK_FOR_REQUIREMENTS,
        requested_tool=None,
        requires_human=False,
        risk_level=RiskLevel.LOW,
        customer_message=(
            f"حتماً. برای بررسی ظرفیت تبلیغ در کانال {channel} برای فردا، لطفاً ساعت دقیق "
            "انتشار را بفرمایید؛ مثلاً ۱۰:۰۰ یا ۲۰:۰۰."
        ),
    )


def _customer_named_channel(messages: Iterable[str]) -> str | None:
    for message in reversed(tuple(messages)):
        normalized = " ".join(message.replace("‌", " ").split())
        match = re.search(
            r"(?:^|\s)کانال\s+(.+?)(?:\s+(?:میخوام|می خواهم|می‌خواهم|رو|را))?$",
            normalized,
        )
        if match is None:
            continue
        candidate = match.group(1).strip(" ،.؟!")
        if 2 <= len(candidate) <= 80:
            return candidate
    return None


def _contains_publication_time(normalized: str) -> bool:
    return bool(
        re.search(r"(?:ساعت\s*)?[0-2۰-۲]?[0-9۰-۹]\s*[:٫]\s*[0-5۰-۵][0-9۰-۹]", normalized)
        or re.search(r"ساعت\s+[0-2۰-۲]?[0-9۰-۹](?:\s|$)", normalized)
    )


def unknown_fact_handoff_decision(message: str) -> ConversationalDecision:
    """Return a safe, autonomous clarification when no live fact is available.

    A missing catalog or policy fact must never make a customer wait silently.  This
    deliberately asks for one next detail rather than promising that a human will
    investigate or making a commercial claim.
    """

    normalized = _normalize_customer_turn(message)
    if any(marker in normalized for marker in ("کانال", "تبلیغ", "رپورتاژ", "آگهی", "جایگاه")):
        text = "حتماً. برای راهنمایی دقیق‌تر، لطفاً روز و ساعت مدنظرتون برای انتشار را بفرمایید."
        missing = ["publication_time"]
    else:
        text = "حتماً. برای اینکه دقیق‌تر راهنمایی‌تون کنم، لطفاً بفرمایید کدام کانال و چه زمانی مدنظرتونه."
        missing = ["channel_and_publication_time"]
    return ConversationalDecision(
        intent=DecisionIntent.CLARIFICATION,
        confidence=1.0,
        extracted_requirements={},
        missing_fields=missing,
        next_action=NextAction.ANSWER,
        requested_tool=None,
        requires_human=False,
        risk_level=RiskLevel.LOW,
        customer_message=text,
    )
