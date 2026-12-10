"""Deterministic first-pass screening for customer-supplied Telegram creatives.

This is deliberately application policy, not an LLM judgement.  It only screens
the text Telegram provides (a text post or a media caption); image/video OCR and
semantic review remain a separate, human-controlled capability.
"""

import re
from enum import StrEnum

from ad_ops.domains.ai_runtime.decision import (
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RiskLevel,
)


class CreativeReviewOutcome(StrEnum):
    ASK_FOR_CREATIVE = "ask_for_creative"
    DECLINED = "declined"
    RECEIVED = "received"
    PROHIBITED = "prohibited"
    PENDING_MANUAL_REVIEW = "pending_manual_review"


CREATIVE_REQUEST_TEXT = (
    "برای بررسی اولیه محتوا، لطفاً پست تبلیغاتی‌تون را همین‌جا ارسال کنید؛ "
    "متن، عکس یا ویدئو همراه با کپشن، و آلبوم هم قابل بررسی است. "
    "اگر بنر آماده ندارید، اشکالی ندارد؛ بفرمایید درباره چه موردی راهنمایی می‌خواهید."
)

_MEDIA_CONTENT_PREFIXES = ("PHOTO", "VIDEO", "ANIMATION", "DOCUMENT", "AUDIO", "VOICE")
_NO_CREATIVE_PATTERNS = (
    re.compile(r"\b(i|we) (do not|don't|dont) have (an? )?(ad|banner|creative)\b", re.I),
    re.compile(r"(بنر|طرح|پست تبلیغاتی|محتوا).{0,18}(ندار|آماده نیست|ندارم)"),
    re.compile(r"(ندارم|نداریم).{0,18}(بنر|طرح|پست تبلیغاتی|محتوا)"),
)
# These expressions intentionally match a promotion/sale context, rather than
# every neutral mention of a category (for example, a customer asking what is
# prohibited).  Normalization below covers common Persian/Arabic variants.
_PROHIBITED_PATTERNS = (
    re.compile(
        r"(?:خرید|فروش|سفارش|ارسال|تحویل|عرضه).{0,28}(?:مواد|مخدر|تریاک|حشیش|ماری[\s‌]?جوانا|گل|شیشه|کوکائین|هروئین)"
    ),
    re.compile(
        r"(?:مواد|مخدر|تریاک|حشیش|ماری[\s‌]?جوانا|شیشه|کوکائین|هروئین).{0,28}(?:خرید|فروش|سفارش|ارسال|تحویل|عرضه)"
    ),
    re.compile(
        r"\b(?:buy|sell|order|delivery).{0,28}(?:drug|cannabis|weed|marijuana|cocaine|heroin)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:drug|cannabis|weed|marijuana|cocaine|heroin).{0,28}(?:buy|sell|order|delivery)\b",
        re.I,
    ),
    re.compile(
        r"(?:خرید|فروش|اشتراک|اکانت|فیلترشکن).{0,28}(?:vpn|وی[\s‌-]?پی[\s‌-]?ان|v2ray|vless|proxy|پروکسی)\b",
        re.I,
    ),
    re.compile(
        r"(?:vpn|وی[\s‌-]?پی[\s‌-]?ان|v2ray|vless|proxy|پروکسی).{0,28}(?:خرید|فروش|اشتراک|اکانت|فیلترشکن)",
        re.I,
    ),
    re.compile(
        r"(?:کازینو|قمار|شرط[\s‌]?بندی|پیش[\s‌]?بینی).{0,28}(?:سایت|بازی|ثبت[\s‌]?نام|جایزه|برد|بونوس)"
    ),
    re.compile(
        r"(?:سایت|بازی|ثبت[\s‌]?نام|جایزه|برد|بونوس).{0,28}(?:کازینو|قمار|شرط[\s‌]?بندی|پیش[\s‌]?بینی)"
    ),
    re.compile(
        r"\b(?:casino|gambling|bet(?:ting)?|sportsbook).{0,28}(?:site|bonus|win|register|signup)\b",
        re.I,
    ),
    re.compile(
        r"(?:پورن|پورنو|محتوای[\s‌]?جنسی|سکس|سکسی).{0,28}(?:سایت|کانال|فیلم|ویدیو|اشتراک|ثبت[\s‌]?نام|خرید|فروش)",
    ),
    re.compile(
        r"(?:سایت|کانال|فیلم|ویدیو|اشتراک|ثبت[\s‌]?نام|خرید|فروش).{0,28}(?:پورن|پورنو|محتوای[\s‌]?جنسی|سکس|سکسی)",
    ),
    re.compile(
        r"\b(?:porn|porno|xxx|adult|explicit).{0,28}(?:site|video|content|channel|subscription|signup|buy)\b",
        re.I,
    ),
    re.compile(r"\b(?:porn|porno|xxx|adult|explicit).{0,28}(?:سایت|ویدیو|کانال|اشتراک)"),
)


def is_media_content(content_type: str) -> bool:
    return content_type.startswith(_MEDIA_CONTENT_PREFIXES) or content_type.startswith(
        "MEDIA_GROUP"
    )


def is_no_creative_reply(text: str) -> bool:
    normalized = _normalize(text)
    return any(pattern.search(normalized) for pattern in _NO_CREATIVE_PATTERNS)


def is_captionless_media(content_type: str, text: str) -> bool:
    return is_media_content(content_type) and not text.strip()


def contains_prohibited_creative_content(text: str) -> bool:
    normalized = _normalize(text)
    return bool(normalized) and any(pattern.search(normalized) for pattern in _PROHIBITED_PATTERNS)


def review_creative_turn(
    *,
    text: str,
    content_type: str,
    is_first_customer_turn: bool,
    banner_was_requested: bool,
    banner_opted_out: bool = False,
) -> CreativeReviewOutcome | None:
    """Return an outcome only when this turn belongs to the creative flow."""

    if is_captionless_media(content_type, text):
        return CreativeReviewOutcome.PENDING_MANUAL_REVIEW
    if is_first_customer_turn and not is_media_content(content_type):
        # The first text-only message can itself be a complete Telegram ad post.
        if contains_prohibited_creative_content(text):
            return CreativeReviewOutcome.PROHIBITED
        return CreativeReviewOutcome.ASK_FOR_CREATIVE
    if (not banner_was_requested or banner_opted_out) and not is_media_content(content_type):
        return None
    if is_no_creative_reply(text):
        return CreativeReviewOutcome.DECLINED
    if is_media_content(content_type) or banner_was_requested:
        return (
            CreativeReviewOutcome.PROHIBITED
            if contains_prohibited_creative_content(text)
            else CreativeReviewOutcome.RECEIVED
        )
    return None


def review_submitted_creative(*, text: str, content_type: str) -> CreativeReviewOutcome:
    """Screen content already identified as a customer advertisement candidate.

    Unlike the legacy gate helper this never treats a sales enquiry as creative.
    It only consumes a source message that orchestration has established is an
    actual candidate.
    """

    if is_captionless_media(content_type, text):
        return CreativeReviewOutcome.PENDING_MANUAL_REVIEW
    if contains_prohibited_creative_content(text):
        return CreativeReviewOutcome.PROHIBITED
    return CreativeReviewOutcome.RECEIVED


def looks_like_text_advertisement(text: str) -> bool:
    """Conservatively recognize a pasted text post without treating questions as ads."""

    normalized = _normalize(text)
    promotion = bool(re.search(r"(?:خرید|فروش|سفارش|ثبت[ ]?نام|تخفیف|ارسال|قیمت ویژه)", normalized))
    call_to_action = bool(
        re.search(r"(?:@\w+|https?://|t\.me/|تماس|دایرکت|۰?9\d{9}|09\d{9})", normalized)
    )
    return promotion and call_to_action


def creative_review_decision(outcome: CreativeReviewOutcome) -> ConversationalDecision:
    if outcome is CreativeReviewOutcome.ASK_FOR_CREATIVE:
        message = CREATIVE_REQUEST_TEXT
        missing = ["advertisement_creative_optional"]
    elif outcome is CreativeReviewOutcome.PROHIBITED:
        message = (
            "متأسفیم، امکان پذیرش این پست برای تبلیغ را نداریم، چون محتوای مرتبط با "
            "مواد مخدر، ابزار عبور از فیلتر یا قمار و شرط‌بندی پذیرفته نمی‌شود. "
            "اگر محتوای مجاز دیگری دارید، لطفاً آن را ارسال کنید."
        )
        missing = ["compliant_advertisement_creative"]
    elif outcome is CreativeReviewOutcome.RECEIVED:
        message = (
            "ممنونم، پست شما دریافت شد و متن یا کپشن آن در بررسی اولیه، "
            "موارد ممنوع را نشان نمی‌دهد. بررسی تکمیلی جداگانه انجام می‌شود."
        )
        missing = ["campaign_requirements"]
    elif outcome is CreativeReviewOutcome.PENDING_MANUAL_REVIEW:
        message = (
            "بنر شما کپشن ندارد و برای بررسی دستی ثبت شد. پس از اعلام نتیجه، "
            "به سؤال قبلی‌تان پاسخ می‌دهیم."
        )
        missing = ["manual_advertisement_creative_review"]
    else:
        message = "اشکالی ندارد؛ بفرمایید درباره چه موردی راهنمایی می‌خواهید."
        # A no-banner response is expressly optional and must not force a creative.
        return ConversationalDecision(
            intent=DecisionIntent.CLARIFICATION,
            confidence=1.0,
            extracted_requirements={},
            missing_fields=[],
            next_action=NextAction.ANSWER,
            requested_tool=None,
            requires_human=False,
            risk_level=RiskLevel.LOW,
            customer_message=message,
        )
    return ConversationalDecision(
        intent=DecisionIntent.CAMPAIGN_REQUIREMENTS,
        confidence=1.0,
        extracted_requirements={},
        missing_fields=missing,
        next_action=NextAction.ASK_FOR_REQUIREMENTS,
        requested_tool=None,
        requires_human=False,
        risk_level=RiskLevel.LOW,
        customer_message=message,
    )


def creative_candidate_rejected_decision() -> ConversationalDecision:
    """A neutral response for an authorized/manual rejection without invented evidence."""

    return ConversationalDecision(
        intent=DecisionIntent.CAMPAIGN_REQUIREMENTS,
        confidence=1.0,
        extracted_requirements={},
        missing_fields=["compliant_advertisement_creative"],
        next_action=NextAction.ASK_FOR_REQUIREMENTS,
        requested_tool=None,
        requires_human=False,
        risk_level=RiskLevel.LOW,
        customer_message=(
            "متأسفیم، این نسخه برای انتشار قابل پذیرش نیست. "
            "اگر نسخه مجاز دیگری دارید، لطفاً همان را ارسال کنید."
        ),
    )


def _normalize(value: str) -> str:
    return " ".join(value.replace("ي", "ی").replace("ك", "ک").replace("‌", " ").lower().split())
