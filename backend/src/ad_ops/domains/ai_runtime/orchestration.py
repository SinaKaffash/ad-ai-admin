"""Small, non-authoritative lead router for customer reply generation.

The lead never sends text, mutates commercial state, or receives raw credentials.
It chooses which already-authorized facts a customer writer may use.  Most turns
are classified locally; the optional routing model is reserved for ambiguity.
"""

import json
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ad_ops.domains.ai_runtime.context import PromptSection
from ad_ops.domains.ai_runtime.decision import CustomerTurnKind, classify_customer_turn
from ad_ops.domains.ai_runtime.knowledge import PublishedFact
from ad_ops.domains.ai_runtime.ports import PromptRegistry
from ad_ops.domains.ai_runtime.provider import AIProvider, ProviderConfig, ProviderRequest


class LeadAction(StrEnum):
    WRITE_REPLY = "write_reply"
    ESCALATE = "escalate"


class LeadRoute(StrEnum):
    DETERMINISTIC = "deterministic"
    MODEL_REQUIRED = "model_required"


class OrchestrationPlan(BaseModel):
    """A bounded plan passed to the customer-facing writer as untrusted data."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    route: LeadRoute
    action: LeadAction
    turn_kind: CustomerTurnKind
    approved_fact_ids: tuple[str, ...] = Field(default=(), max_length=8)
    requires_human: bool = False
    reason: str = Field(min_length=1, max_length=160)
    token_budget: int = Field(default=320, ge=64, le=1024)


class LeadRoutingDecision(BaseModel):
    """Tiny schema used only for ambiguous turns; it cannot request a mutation."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    requires_human: bool
    reason: str = Field(min_length=1, max_length=160)


@dataclass(frozen=True, slots=True)
class LeadOrchestrator:
    """Hybrid routing policy; ambiguous turns are explicitly marked for a small model."""

    def plan(self, message: str, facts: tuple[PublishedFact, ...]) -> OrchestrationPlan:
        kind = classify_customer_turn(message)
        fact_ids = tuple(fact.id for fact in facts[:8])
        if any(word in message.lower() for word in ("اپراتور", "کارشناس", "انسان")):
            return OrchestrationPlan(
                route=LeadRoute.DETERMINISTIC,
                action=LeadAction.ESCALATE,
                turn_kind=kind,
                requires_human=True,
                reason="customer_requested_human",
            )
        if fact_ids:
            return OrchestrationPlan(
                route=LeadRoute.DETERMINISTIC,
                action=LeadAction.WRITE_REPLY,
                turn_kind=kind,
                approved_fact_ids=fact_ids,
                reason="authoritative_facts_retrieved",
            )
        if kind is CustomerTurnKind.CONVERSATIONAL:
            return OrchestrationPlan(
                route=LeadRoute.DETERMINISTIC,
                action=LeadAction.WRITE_REPLY,
                turn_kind=kind,
                reason="low_risk_conversation",
                token_budget=192,
            )
        # A question without a matching database fact is never answered as a fact.
        # Generation supplies an application-owned clarification, so it must not
        # consume a model call or strand the customer in a review queue.
        return OrchestrationPlan(
            route=LeadRoute.DETERMINISTIC,
            action=LeadAction.WRITE_REPLY,
            turn_kind=kind,
            requires_human=False,
            reason="authoritative_answer_missing",
            token_budget=192,
        )


    async def refine_ambiguous(
        self,
        plan: OrchestrationPlan,
        *,
        organization_id: UUID,
        message: str,
        provider: AIProvider | None,
        prompts: PromptRegistry | None,
        config: ProviderConfig | None,
    ) -> OrchestrationPlan:
        """Use the low-cost tier only where deterministic policy marked ambiguity."""
        if (
            plan.route is not LeadRoute.MODEL_REQUIRED
            or provider is None
            or prompts is None
            or config is None
        ):
            return plan
        try:
            prompt = await prompts.active(organization_id, "conversation.orchestration")
            completion = await provider.complete(
                ProviderRequest(
                    prompt_version=str(prompt.version),
                    instructions=prompt.instructions,
                    sections=(
                        PromptSection(
                            name="customer_message",
                            content_json=json.dumps(message, ensure_ascii=False),
                        ),
                        PromptSection(name="lead_plan", content_json=plan.model_dump_json()),
                    ),
                    output_json_schema=LeadRoutingDecision.model_json_schema(),
                    config=config,
                )
            )
            decision = LeadRoutingDecision.model_validate_json(completion.output_json)
        except Exception:
            # Routing failures use the deterministic clarification path.
            return plan.model_copy(
                update={"requires_human": False, "reason": "lead_model_unavailable"}
            )
        return plan.model_copy(
            update={"requires_human": decision.requires_human, "reason": decision.reason}
        )


def human_handoff_reason(message: str) -> str | None:
    """Match explicit requests and disputes without escalating ordinary policy questions."""
    normalized = " ".join(message.replace("ي", "ی").replace("ك", "ک").lower().split())
    human_markers = ("اپراتور", "کارشناس", "با انسان", "با آدم", "مسئول فروش")
    dispute_markers = ("شکایت", "اعتراض", "اختلاف", "کلاهبرداری")
    sensitive_markers = ("پرداخت", "پول", "واریز", "رسید", "حقوقی", "قانونی", "امنیت")
    legal_security_markers = (
        "مشکل امنیتی",
        "نقض امنیت",
        "افشای اطلاعات",
        "مسئله حقوقی",
        "شکایت حقوقی",
    )
    if any(word in normalized for word in human_markers):
        return "CUSTOMER_REQUESTED_HUMAN"
    if any(word in normalized for word in dispute_markers) and any(
        word in normalized for word in sensitive_markers
    ):
        return "CUSTOMER_DISPUTE"
    if any(word in normalized for word in legal_security_markers):
        return "CUSTOMER_DISPUTE"
    return None
