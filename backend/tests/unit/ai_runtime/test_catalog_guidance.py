from uuid import uuid4

from ad_ops.domains.ai_runtime.decision import FAIL_CLOSED_DECISION
from ad_ops.domains.ai_runtime.knowledge import (
    PublishedFact,
    bind_published_answer,
    catalog_plan_summary_fact,
    catalog_tariff_fact,
    resolve_channel_match,
)


def test_generic_tariff_guidance_is_deterministic_when_model_cannot_select_a_fact() -> None:
    fact = PublishedFact(
        "catalog:tariff-clarification",
        None,
        "راهنمای تعرفه",
        "حتماً. تعرفه هر کانال و جایگاه تبلیغاتی فرق دارد.",
        "catalog_clarification",
    )

    decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, (fact,))

    assert decision.customer_message == fact.text
    assert decision.confidence == 1.0
    assert not decision.requires_human
    assert decision.risk_level.value == "low"
    assert evidence[0].customer_safe_text == fact.text


def test_generic_tariff_requests_campaign_goal_without_catalog_inventory() -> None:
    fact = catalog_tariff_fact()

    decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, (fact,))

    assert fact.kind == "catalog_clarification"
    assert "هدف تبلیغ" in decision.customer_message
    assert "تومان" not in decision.customer_message
    assert "کانال داریم" not in decision.customer_message
    assert decision.intent.value == "ordinary_question"
    assert evidence[0].kind.value == "approved_faq"


def test_channel_name_typo_resolves_only_when_the_catalog_match_is_unambiguous() -> None:
    khabarfori_id = uuid4()

    matched = resolve_channel_match(
        "میخواستم در کانال اخبارفوری تبلیغ برم",
        ((khabarfori_id, "خبرفوری", "khabarfori"),),
    )

    assert matched == frozenset((khabarfori_id,))


def test_channel_name_typo_does_not_select_between_similarly_named_channels() -> None:
    matched = resolve_channel_match(
        "تعرفه کانال اخبار",
        (
            (uuid4(), "اخبار فوری", "akhbarfori"),
            (uuid4(), "اخبار ایران", "akhbariran"),
        ),
    )

    assert not matched


def test_named_channel_tariff_guidance_does_not_ask_for_the_channel_again() -> None:
    fact = catalog_tariff_fact("خبرفوری")

    assert "خبرفوری" in fact.text
    assert "نام کانال" not in fact.text


def test_named_channel_tariff_summary_is_deterministic_and_is_eligible_plan_evidence() -> None:
    channel_id = uuid4()
    fact = catalog_plan_summary_fact(
        channel_id,
        "خبرفوری",
        (
            ("• پست ویژه: ۱۲,۰۰۰,۰۰۰ تومان", "plan:11111111-1111-1111-1111-111111111111"),
            ("• استوری: ۵,۰۰۰,۰۰۰ تومان", "plan:22222222-2222-2222-2222-222222222222"),
        ),
    )

    decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, (fact,))

    assert decision.intent.value == "plan_explanation"
    assert decision.customer_message == fact.text
    assert "پست ویژه" in decision.customer_message
    assert evidence[0].kind.value == "eligible_plans"
    assert evidence[0].source_versions == (
        "plan:11111111-1111-1111-1111-111111111111",
        "plan:22222222-2222-2222-2222-222222222222",
    )
