"""Deterministic, non-commercial campaign discovery state."""

import json
import logging
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ad_ops.domains.ai_runtime.context import PromptSection
from ad_ops.domains.ai_runtime.decision import (
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RiskLevel,
)
from ad_ops.domains.ai_runtime.provider import AIProvider, ProviderConfig, ProviderRequest

EMPTY_REQUIREMENTS = {
    "advertising": False,
    "business_type": None,
    "channel": None,
    "date": None,
    "time": None,
    "placement_type": None,
    "creative": None,
}

logger = logging.getLogger(__name__)


class AdvertisementState(StrEnum):
    """Customer-facing creative readiness, owned by application state."""

    UNKNOWN = "UNKNOWN"
    NOT_READY = "NOT_READY"
    READY_NOT_SUBMITTED = "READY_NOT_SUBMITTED"
    SUBMITTED = "SUBMITTED"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"


class PendingCustomerIntent(StrEnum):
    TARIFF = "GET_ADVERTISEMENT_TARIFF"
    AVAILABILITY = "GET_ADVERTISEMENT_AVAILABILITY"
    TERMS = "GET_ADVERTISEMENT_TERMS"


def advertisement_readiness(message: str) -> AdvertisementState | None:
    """Recognize only explicit customer statements; ambiguity stays UNKNOWN."""

    text = _normalized(message)
    no_creative = (
        r"(?:بنر|کریتیو|طرح|پست تبلیغاتی|محتوا).{0,20}(?:ندار|آماده نیست)"
        r"|(?:ندارم|نداریم|آماده نیست).{0,20}(?:بنر|کریتیو|طرح|پست تبلیغاتی|محتوا)"
    )
    ready = (
        r"(?:بنر|کریتیو|طرح|پست تبلیغاتی|محتوا).{0,20}(?:آماده(?:ست| است)?|دارم|داریم)"
        r"|(?:آماده(?:ست| است)?|دارم|داریم).{0,20}(?:بنر|کریتیو|طرح|پست تبلیغاتی|محتوا)"
    )
    if re.search(no_creative, text):
        return AdvertisementState.NOT_READY
    if re.search(ready, text):
        return AdvertisementState.READY_NOT_SUBMITTED
    return None


def pending_customer_intent(message: str) -> PendingCustomerIntent | None:
    """Classify read-only advertising questions without making commercial decisions."""

    text = _normalized(message)
    if re.search(r"(?:جای خالی|ظرفیت|در دسترس|امشب|امروز|فردا|ساعت)", text):
        return PendingCustomerIntent.AVAILABILITY
    if re.search(r"(?:تعرفه|قیمت|هزینه|پین|رپورتاژ)", text):
        return PendingCustomerIntent.TARIFF
    if re.search(r"(?:شرایط|قوانین|نحوه|چطور منتشر|مدت)", text):
        return PendingCustomerIntent.TERMS
    return None


def initial_conversation_state() -> dict[str, object]:
    """The durable, non-commercial memory projection for one conversation."""
    return {
        "customer_profile": {
            "business_category": None,
            "business_description": None,
            "products": [],
        },
        "campaign": dict(EMPTY_REQUIREMENTS),
        "commercial": {
            "asked_for_tariff": False,
            "tariff_answered": False,
            "asked_for_metrics": False,
            "asked_for_discount": False,
            "asked_for_quotation": False,
        },
        "conversation": {"current_intent": None, "stage": "SOCIAL_OPENING"},
    }


def initial_sales_state_values() -> dict[str, Any]:
    """Return explicit Python values; ORM defaults are not set until flush."""
    return {
        "phase": "social_opening",
        "customer_has_business_intent": False,
        "sales_stage": "SOCIAL_OPENING",
        "requirements": dict(EMPTY_REQUIREMENTS),
        "state": initial_conversation_state(),
        "version": 1,
    }


@dataclass(frozen=True, slots=True)
class SalesStateUpdate:
    is_campaign_enquiry: bool
    requirements: dict[str, Any]


class CustomerProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    business_category: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,63}$")
    business_description: str | None = Field(default=None, min_length=2, max_length=160)
    products: list[str] = Field(default_factory=list, max_length=20)


class CampaignPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    channel: str | None = Field(default=None, min_length=2, max_length=100)
    requested_date: str | None = Field(default=None, min_length=2, max_length=80)
    requested_time: str | None = Field(default=None, min_length=2, max_length=20)
    placement_type: str | None = Field(default=None, min_length=2, max_length=80)
    creative_status: str | None = Field(default=None, min_length=2, max_length=40)


class CommercialPatch(BaseModel):
    """Only customer requests are extractable; answered flags stay application-owned."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    asked_for_tariff: bool = False
    asked_for_metrics: bool = False
    asked_for_discount: bool = False
    asked_for_quotation: bool = False


class ConversationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    current_intent: str | None = Field(default=None, pattern=r"^[A-Z_]{2,64}$")
    stage: str | None = Field(default=None, pattern=r"^[A-Z_]{2,64}$")


class StateExtractionPatch(BaseModel):
    """Untrusted semantic extraction result; never contains commercial outcomes."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    customer_profile: CustomerProfilePatch = Field(default_factory=CustomerProfilePatch)
    campaign: CampaignPatch = Field(default_factory=CampaignPatch)
    commercial: CommercialPatch = Field(default_factory=CommercialPatch)
    conversation: ConversationPatch = Field(default_factory=ConversationPatch)


class SemanticStateExtractor:
    """Small, schema-constrained extraction call independent from customer reply writing."""

    def __init__(self, provider: AIProvider, config: ProviderConfig) -> None:
        self._provider = provider
        self._config = config

    async def extract(self, messages: tuple[str, ...]) -> StateExtractionPatch | None:
        if not messages:
            return StateExtractionPatch()
        request = ProviderRequest(
            prompt_version="conversation-state-v1",
            instructions=(
                "Extract only durable customer-stated advertising conversation facts. "
                "Return JSON matching the schema. Normalize a confident business category to a "
                "lowercase snake_case label (for example digital_products). Keep the customer's "
                "business description concise and list explicitly named products. Do not infer or "
                "invent facts. Commercial answered/payment/approval/availability/reservation/"
                "publication outcomes are forbidden. Later explicit corrections override "
                "earlier facts."
            ),
            sections=(
                PromptSection(
                    name="customer_message_history",
                    content_json=json.dumps(messages, ensure_ascii=False, separators=(",", ":")),
                ),
            ),
            output_json_schema=StateExtractionPatch.model_json_schema(),
            config=self._config,
        )
        try:
            completion = await self._provider.complete(request)
            return StateExtractionPatch.model_validate_json(completion.output_json)
        except (Exception, ValidationError) as exc:
            # Extraction is advisory. The caller persists deterministic facts and
            # writes no raw customer/model output to logs on failure.
            logger.warning(
                "Conversation state extraction fell back to deterministic facts",
                extra={"fields": {"error_type": type(exc).__name__}},
            )
            return None


def _normalized(message: str) -> str:
    return " ".join(message.replace("ي", "ی").replace("ك", "ک").lower().split())


def extract_sales_update(message: str) -> SalesStateUpdate:
    """Recognize only explicit, low-risk campaign signals and supplied fields."""
    text = _normalized(message)
    campaign = bool(
        re.search(
            r"(?:تبلیغ|رپورتاژ|آگهی|کمپین|رزرو(?:\s+تبلیغ)?|advertis(?:e|ing|ement)|ad\s*(?:placement|campaign)?|place\s+(?:an\s+)?ad)",
            text,
        )
    )
    values: dict[str, Any] = {"advertising": campaign}
    business = re.search(
        r"(?:حوزه|زمینه|کسب[ -]?و[ -]?کار|business|industry)\s*[:：-]?\s*([^،.\n]{2,80})",
        text,
    )
    channel = re.search(r"(?:کانال|channel)(?![‌-]?(?:ها|های))\s*[:：-]\s*([^،.\n]{2,80})", text)
    if business:
        values["business_type"] = business.group(1).strip()
    else:
        stated_business = re.search(
            r"(?:من\s+(?:یک|یه)\s+)([^،.\n]{2,60}?)(?:\s+دارم|\s+هستم)", text
        )
        if stated_business:
            values["business_type"] = stated_business.group(1).strip()
    if channel:
        values["channel"] = channel.group(1).strip()
    if re.search(
        r"(?:امروز|فردا|پس ?فردا|شنبه|یکشنبه|دوشنبه|سه شنبه|چهارشنبه|پنجشنبه|جمعه|"
        r"today|tomorrow|\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        text,
    ):
        values["date"] = next(
            (word for word in ("امروز", "فردا", "پس فردا", "today", "tomorrow") if word in text),
            "specified",
        )
    time = re.search(r"(?:ساعت|at)?\s*([0-2]?\d\s*[:٫]\s*[0-5]\d)\b", text)
    if time:
        values["time"] = time.group(1).replace("٫", ":").replace(" ", "")
    if re.search(r"(?:استوری|پست|بنر|تلگرام اد|story|post|banner)", text):
        values["placement_type"] = "specified"
    if re.search(
        r"(?:بنر|کریتیو|محتوا|متن تبلیغ|creative|banner|copy)\s*"
        r"(?:فرستادم|ارسال|attached|sent|دارم)",
        text,
    ):
        values["creative"] = "provided"
    return SalesStateUpdate(campaign, values)


def deterministic_conversation_state(messages: tuple[str, ...]) -> dict[str, object]:
    """Rebuild the safe portion of state from the current inbound transcript."""
    state = initial_conversation_state()
    campaign = state["campaign"]
    commercial = state["commercial"]
    conversation = state["conversation"]
    assert isinstance(campaign, dict)
    assert isinstance(commercial, dict)
    assert isinstance(conversation, dict)
    for message in messages:
        update = extract_sales_update(message)
        for key, value in update.requirements.items():
            if value is not None:
                campaign[key] = value
        normalized = _normalized(message)
        commercial["asked_for_tariff"] = bool(commercial["asked_for_tariff"]) or bool(
            re.search(r"(?:تعرفه|قیمت|هزینه|tariff|price)", normalized)
        )
        commercial["asked_for_metrics"] = bool(commercial["asked_for_metrics"]) or bool(
            re.search(r"(?:ممبر|بازدید|ویو|آمار|metrics?|views?)", normalized)
        )
        commercial["asked_for_discount"] = bool(commercial["asked_for_discount"]) or bool(
            re.search(r"(?:تخفیف|discount)", normalized)
        )
        commercial["asked_for_quotation"] = bool(commercial["asked_for_quotation"]) or bool(
            re.search(r"(?:پیش فاکتور|پیش‌فاکتور|quotation|quote)", normalized)
        )
        if update.is_campaign_enquiry:
            conversation["current_intent"] = "CAMPAIGN_ENQUIRY"
            conversation["stage"] = "DISCOVERY"
    return state


def merge_semantic_state(
    deterministic: dict[str, object], patch: StateExtractionPatch | None
) -> dict[str, object]:
    """Merge validated semantic facts without granting it commercial authority."""
    if patch is None:
        return deterministic
    result = json.loads(json.dumps(deterministic))
    profile = result["customer_profile"]
    campaign = result["campaign"]
    commercial = result["commercial"]
    conversation = result["conversation"]
    assert all(isinstance(item, dict) for item in (profile, campaign, commercial, conversation))
    if patch.customer_profile.business_category:
        profile["business_category"] = patch.customer_profile.business_category
    if patch.customer_profile.business_description:
        profile["business_description"] = patch.customer_profile.business_description.strip()
    profile["products"] = list(
        dict.fromkeys(
            product.strip() for product in patch.customer_profile.products if product.strip()
        )
    )
    for key, value in patch.campaign.model_dump().items():
        if value is not None:
            campaign[key] = value
    for key, value in patch.commercial.model_dump().items():
        if value:
            commercial[key] = True
    for key, value in patch.conversation.model_dump().items():
        if value is not None:
            conversation[key] = value
    # Keep legacy requirement readers coherent while they are migrated.
    campaign["business_type"] = profile["business_description"]
    campaign["channel"] = campaign.get("channel")
    campaign["date"] = campaign.get("requested_date") or campaign.get("date")
    campaign["time"] = campaign.get("requested_time") or campaign.get("time")
    campaign["creative"] = campaign.get("creative_status") or campaign.get("creative")
    return cast(dict[str, object], result)


def discovery_decision(requirements: dict[str, Any]) -> ConversationalDecision:
    return ConversationalDecision(
        intent=DecisionIntent.CAMPAIGN_REQUIREMENTS,
        confidence=1.0,
        extracted_requirements=requirements,
        missing_fields=["business_type", "date_or_time"],
        next_action=NextAction.ASK_FOR_REQUIREMENTS,
        requested_tool=None,
        requires_human=False,
        risk_level=RiskLevel.LOW,
        customer_message=(
            "حتماً، با کمال میل کمک می‌کنم. لطفاً بفرمایید کسب‌وکارتون در چه حوزه‌ایه و "
            "حدوداً چه روز یا ساعتی برای تبلیغ مدنظرتونه تا گزینه‌های مناسب رو بررسی کنیم."
        ),
    )
