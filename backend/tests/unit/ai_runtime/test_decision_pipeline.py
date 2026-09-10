import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from ad_ops.domains.ai_runtime.context import (
    ContextMessage,
    DecisionContext,
    KnowledgePassage,
    LiveToolFact,
    MessageRole,
    WorkflowFact,
    context_sections,
)
from ad_ops.domains.ai_runtime.decision import ConversationalDecision
from ad_ops.domains.ai_runtime.drafting import DecisionTrace, DraftDecisionService, DraftStatus
from ad_ops.domains.ai_runtime.prompts import (
    ImmutablePromptRegistry,
    PromptActivation,
    PromptVersion,
)
from ad_ops.domains.ai_runtime.provider import DeterministicFakeProvider, ProviderConfig

FIXTURES = Path(__file__).parents[2] / "fixtures" / "ai_runtime" / "decision_evals.json"


class TraceSink:
    def __init__(self) -> None:
        self.records: list[DecisionTrace] = []

    async def record(self, trace: DecisionTrace) -> None:
        self.records.append(trace)


def make_context(message: str) -> DecisionContext:
    return DecisionContext(
        system_policy="فقط بر پایه اطلاعات تأییدشده پاسخ بده.",
        account_persona="پاسخ‌گوی فارسی و شفاف برند",
        workflow_state=(WorkflowFact(name="conversation_mode", value="AI_DRAFT_ONLY"),),
        live_tool_facts=(
            LiveToolFact(
                name="requested_slot_available",
                value=False,
                source_tool="get_slot_availability",
                observed_at=datetime(2026, 9, 7, tzinfo=UTC),
            ),
        ),
        approved_knowledge=(
            KnowledgePassage(
                passage_id="hours", policy_version="v1", content="ساعت کاری ۹ تا ۱۷ است."
            ),
        ),
        recent_messages=(ContextMessage(role=MessageRole.ASSISTANT, text="سلام، در خدمتم."),),
        older_summary="مشتری درباره تبلیغ پرسیده است.",
        customer_message_batch=(ContextMessage(role=MessageRole.CUSTOMER, text=message),),
    )


def test_trusted_knowledge_uuid_metadata_does_not_trigger_card_data_detection() -> None:
    values = make_context("تعرفه را بفرمایید").model_dump(mode="python")
    values["approved_knowledge"] = (
        KnowledgePassage(
            passage_id="plan:a4602062-6877-4415-a5ff-45331e245bf6",
            policy_version="plan:a4602062-6877-4415-a5ff-45331e245bf6",
            content="قیمت جایگاه ویژه ۷,۴۵۰,۰۰۰ تومان است.",
        ),
    )

    context = DecisionContext.model_validate(values)

    assert context.approved_knowledge[0].passage_id.startswith("plan:")


def registry(organization_id: UUID) -> ImmutablePromptRegistry:
    prompt = PromptVersion(
        id=uuid4(),
        organization_id=organization_id,
        prompt_key="conversation.decision",
        version=2,
        instructions="Return only JSON matching the supplied schema.",
        created_at=datetime(2026, 9, 7, tzinfo=UTC),
    )
    activation = PromptActivation(
        id=uuid4(),
        organization_id=organization_id,
        prompt_version_id=prompt.id,
        activated_at=datetime(2026, 9, 7, tzinfo=UTC),
    )
    return ImmutablePromptRegistry((prompt,), (activation,))


def provider_key(context: DecisionContext) -> str:
    return next(
        section.content_json
        for section in context_sections(context)
        if section.name == "customer_message_batch"
    )


@pytest.mark.asyncio
async def test_evaluation_fixtures_are_deterministic_and_draft_only() -> None:
    fixtures: list[dict[str, Any]] = json.loads(FIXTURES.read_text(encoding="utf-8"))
    organization_id = uuid4()
    contexts = {item["name"]: make_context(item["message"]) for item in fixtures}
    responses = {
        provider_key(contexts[item["name"]]): json.dumps(item["output"], ensure_ascii=False)
        for item in fixtures
    }
    provider = DeterministicFakeProvider(responses)
    traces = TraceSink()
    service = DraftDecisionService(
        provider,
        registry(organization_id),
        traces,
        ProviderConfig(provider="fake", model="deterministic-v1", config_version="test-v1"),
    )

    for item in fixtures:
        outcome = await service.decide(
            organization_id=organization_id,
            conversation_id=uuid4(),
            conversation_version=4,
            context=contexts[item["name"]],
        )
        assert outcome.status.value == item["status"], item["name"]
        assert outcome.decision.intent.value == item["intent"], item["name"]
        actual_tool = outcome.decision.requested_tool
        assert (actual_tool.value if actual_tool else None) == item["requested_tool"], item["name"]
        assert outcome.autonomous_send_enabled is False

    assert len(provider.requests) == 7  # injection is rejected before the provider boundary
    assert len(traces.records) == 8
    injection_trace = next(trace for trace in traces.records if trace.safe_error_code is not None)
    assert injection_trace.safe_error_code == "PROMPT_INJECTION_DETECTED"
    assert len(injection_trace.context_sha256) == 64


def test_provider_output_schema_is_strict_and_forbids_extras() -> None:
    raw = {
        "intent": "ordinary_question",
        "confidence": 2,
        "extracted_requirements": {},
        "missing_fields": [],
        "next_action": "answer",
        "requested_tool": None,
        "requires_human": False,
        "risk_level": "low",
        "customer_message": "پاسخ",
        "sql": "DROP TABLE slots",
    }
    with pytest.raises(ValidationError):
        ConversationalDecision.model_validate_json(json.dumps(raw, ensure_ascii=False))


@pytest.mark.parametrize(
    "fact",
    [
        {"name": "api_token", "value": "should-not-cross"},
        {"name": "receipt_image", "value": "data:image/png;base64,AAAA"},
        {"name": "customer_profile", "value": {"authorization": "Bearer secret-value-123"}},
    ],
)
def test_context_rejects_secrets_raw_receipts_and_unallowlisted_customer_data(
    fact: dict[str, object],
) -> None:
    base = make_context("سلام").model_dump()
    base["workflow_state"] = (fact,)
    with pytest.raises(ValidationError):
        DecisionContext.model_validate(base)


def test_context_forbids_unrelated_customer_sections_and_card_data() -> None:
    base = make_context("سلام").model_dump()
    base["unrelated_customer"] = {"name": "شخص دیگر"}
    with pytest.raises(ValidationError):
        DecisionContext.model_validate(base)
    with pytest.raises(ValidationError):
        make_context("شماره کارت من 6037 9975 1234 5678 است")


@pytest.mark.asyncio
async def test_malformed_output_and_provider_timeout_fail_closed_with_safe_trace() -> None:
    organization_id = uuid4()
    context = make_context("قیمت چقدر است؟")
    for provider in (
        DeterministicFakeProvider({provider_key(context): '{"intent":"broken"}'}),
        DeterministicFakeProvider({}, failure=TimeoutError("contains provider details")),
    ):
        traces = TraceSink()
        service = DraftDecisionService(
            provider,
            registry(organization_id),
            traces,
            ProviderConfig(provider="fake", model="v1", config_version="cfg"),
        )
        outcome = await service.decide(
            organization_id=organization_id,
            conversation_id=uuid4(),
            conversation_version=1,
            context=context,
        )
        assert outcome.status is DraftStatus.HUMAN_REVIEW_REQUIRED
        assert outcome.decision.requires_human is True
        assert traces.records[0].safe_error_code in {
            "AI_OUTPUT_SCHEMA_INVALID",
            "AI_PROVIDER_TIMEOUT",
        }
        assert "provider details" not in traces.records[0].model_dump_json()


@pytest.mark.asyncio
async def test_invalid_reply_action_is_rejected_before_a_decision_is_accepted() -> None:
    organization_id = uuid4()
    context = make_context("سلام")
    provider = DeterministicFakeProvider(
        {
            provider_key(context): json.dumps(
                {
                    "intent": "greeting",
                    "confidence": 0.95,
                    "extracted_requirements": {},
                    "missing_fields": [],
                    "next_action": "ask_for_requirements",
                    "requested_tool": None,
                    "requires_human": False,
                    "risk_level": "low",
                    "customer_message": "سلام، چطور می‌توانم کمک کنم؟",
                },
                ensure_ascii=False,
            )
        }
    )
    traces = TraceSink()
    service = DraftDecisionService(
        provider,
        registry(organization_id),
        traces,
        ProviderConfig(provider="fake", model="v1", config_version="cfg"),
    )

    outcome = await service.decide(
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=1,
        context=context,
    )

    assert outcome.status is DraftStatus.HUMAN_REVIEW_REQUIRED
    assert traces.records[0].safe_error_code == "AI_OUTPUT_UNSAFE"


@pytest.mark.asyncio
async def test_application_owned_decision_skips_provider_and_retains_an_audit_trace() -> None:
    organization_id = uuid4()
    context = make_context("تعرفه تبلیغات چقدر است؟")
    provider = DeterministicFakeProvider({}, failure=AssertionError("must not be called"))
    traces = TraceSink()
    decision = ConversationalDecision.model_validate_json(
        json.dumps(
            {
                "intent": "ordinary_question",
                "confidence": 1.0,
                "extracted_requirements": {},
                "missing_fields": [],
                "next_action": "answer",
                "requested_tool": None,
                "requires_human": False,
                "risk_level": "low",
                "customer_message": "لطفاً هدف تبلیغ و نام کانال مدنظرتان را بفرمایید.",
            },
            ensure_ascii=False,
        )
    )
    outcome = await DraftDecisionService(
        provider,
        registry(organization_id),
        traces,
        ProviderConfig(provider="fake", model="v1", config_version="cfg"),
    ).decide(
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=1,
        context=context,
        application_decision=decision,
    )

    assert provider.requests == []
    assert outcome.status is DraftStatus.READY_FOR_REVIEW
    assert outcome.mechanism == "published_catalog_guidance"
    assert traces.records[0].provider == "application"
    assert traces.records[0].model == "published-fact-v1"


@pytest.mark.asyncio
async def test_provider_failure_and_unsafe_receipt_claim_fail_closed() -> None:
    organization_id = uuid4()
    context = make_context("رسید را فرستادم")
    unsafe = {
        "intent": "receipt_acknowledgment",
        "confidence": 0.9,
        "extracted_requirements": {},
        "missing_fields": [],
        "next_action": "acknowledge_receipt",
        "requested_tool": None,
        "requires_human": False,
        "risk_level": "medium",
        "customer_message": "رسید شما تأیید شد.",
    }
    providers = (
        DeterministicFakeProvider({}, failure=OSError("private endpoint detail")),
        DeterministicFakeProvider({provider_key(context): json.dumps(unsafe, ensure_ascii=False)}),
    )
    expected_codes = ("AI_PROVIDER_FAILED", "AI_OUTPUT_UNSAFE")
    for provider, expected_code in zip(providers, expected_codes, strict=True):
        traces = TraceSink()
        service = DraftDecisionService(
            provider,
            registry(organization_id),
            traces,
            ProviderConfig(provider="fake", model="v1", config_version="cfg"),
        )
        outcome = await service.decide(
            organization_id=organization_id,
            conversation_id=uuid4(),
            conversation_version=1,
            context=context,
        )
        assert outcome.status is DraftStatus.HUMAN_REVIEW_REQUIRED
        assert traces.records[0].safe_error_code == expected_code
        assert "private endpoint detail" not in traces.records[0].model_dump_json()


@pytest.mark.asyncio
async def test_sections_remain_distinct_and_trace_records_tool_decision() -> None:
    fixtures: list[dict[str, Any]] = json.loads(FIXTURES.read_text(encoding="utf-8"))
    fixture = next(item for item in fixtures if item["name"] == "discount_request")
    context = make_context(fixture["message"])
    provider = DeterministicFakeProvider(
        {provider_key(context): json.dumps(fixture["output"], ensure_ascii=False)}
    )
    traces = TraceSink()
    organization_id = uuid4()
    service = DraftDecisionService(
        provider,
        registry(organization_id),
        traces,
        ProviderConfig(provider="fake", model="v1", config_version="cfg"),
    )

    await service.decide(
        organization_id=organization_id,
        conversation_id=uuid4(),
        conversation_version=3,
        context=context,
    )

    assert [section.name for section in provider.requests[0].sections] == [
        "system_policy",
        "account_persona",
        "workflow_state",
        "live_tool_facts",
        "approved_knowledge",
        "recent_messages",
        "older_summary",
        "customer_message_batch",
    ]
    assert traces.records[0].requested_tool == "submit_discount_request"
    assert traces.records[0].input_tokens == 100
    assert traces.records[0].conversation_version == 3


def test_prompt_rollback_metadata_is_explicit_and_immutable() -> None:
    organization_id = uuid4()
    version_id = uuid4()
    previous_activation = uuid4()
    activation = PromptActivation(
        id=uuid4(),
        organization_id=organization_id,
        prompt_version_id=version_id,
        activated_at=datetime(2026, 9, 7, tzinfo=UTC),
        rollback_of_activation_id=previous_activation,
        rollback_reason="quality regression",
    )
    assert activation.rollback_of_activation_id == previous_activation
    with pytest.raises(ValidationError):
        PromptActivation(
            id=uuid4(),
            organization_id=organization_id,
            prompt_version_id=version_id,
            activated_at=datetime(2026, 9, 7, tzinfo=UTC),
            rollback_of_activation_id=previous_activation,
        )
