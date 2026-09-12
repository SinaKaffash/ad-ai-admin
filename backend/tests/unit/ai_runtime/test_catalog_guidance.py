from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ad_ops.domains.ai_runtime.decision import FAIL_CLOSED_DECISION
from ad_ops.domains.ai_runtime.knowledge import (
    PublishedFact,
    _has_availability_request,
    _requested_day,
    bind_published_answer,
    catalog_channel_enquiry_fact,
    catalog_channel_profile_clarification_fact,
    catalog_channel_summary_fact,
    catalog_plan_summaries_fact,
    catalog_plan_summary_fact,
    catalog_tariff_fact,
    channel_profile_fields,
    resolve_channel_match,
    resolve_last_channel_match,
)
from ad_ops.domains.catalog.importer import parse_catalog_workbook
from ad_ops.domains.catalog.persistence import ChannelRecord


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


def test_live_slot_and_order_facts_are_rendered_without_model_authorship() -> None:
    slot = PublishedFact(
        "slots:channel:2026-09-12:one",
        uuid4(),
        "ظرفیت روز",
        "برای خبرفوری در این بازه، ساعت‌های 18:00 قابل انتخاب است. کدام ساعت برای شما مناسب‌تر است؟",
        "slot_availability",
    )
    order = PublishedFact(
        "order:one:v2",
        None,
        "وضعیت سفارش",
        "وضعیت سفارش شما: رسید دریافت شده و برای بررسی مالی ثبت است.",
        "order_status",
    )

    slot_decision, slot_evidence = bind_published_answer(FAIL_CLOSED_DECISION, (slot,))
    order_decision, order_evidence = bind_published_answer(FAIL_CLOSED_DECISION, (order,))

    assert slot_decision.intent.value == "slot_availability"
    assert slot_evidence[0].kind.value == "slot_availability"
    assert order_decision.intent.value == "order_status"
    assert order_evidence[0].kind.value == "order_status"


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


def test_workbook_channel_name_resolves_when_customer_uses_spacing_variant() -> None:
    workbook = Path(__file__).resolve().parents[4] / "datasets" / "telegram_channels_catalog.xlsx"
    parsed = parse_catalog_workbook(workbook.read_bytes())
    candidates = tuple((uuid4(), channel.name, channel.username) for channel in parsed.channels)
    expected = next(channel_id for channel_id, name, _ in candidates if name == "خبرفوری")

    matched = resolve_channel_match("تعرفه کانال خبر فوری را بفرمایید", candidates)

    assert matched == frozenset((expected,))


def test_channel_name_typo_does_not_select_between_similarly_named_channels() -> None:
    matched = resolve_channel_match(
        "تعرفه کانال اخبار",
        (
            (uuid4(), "اخبار فوری", "akhbarfori"),
            (uuid4(), "اخبار ایران", "akhbariran"),
        ),
    )

    assert not matched


def test_explicitly_named_distinct_channels_are_resolved_together() -> None:
    first_id = uuid4()
    second_id = uuid4()

    matched = resolve_channel_match(
        "تعرفه تبلیغ در کانال خبرفوری و زومیت را بفرمایید",
        ((first_id, "خبرفوری", "khabarfori"), (second_id, "زومیت", "zoomit")),
    )

    assert matched == frozenset((first_id, second_id))


def test_follow_up_uses_the_most_recent_customer_channel_not_an_older_one() -> None:
    first_id = uuid4()
    second_id = uuid4()

    matched = resolve_last_channel_match(
        "می‌خواهم در کانال خبرفوری تبلیغ کنم\n"
        "تعرفه کانال زومیت را هم بفرمایید\n"
        "چقدر ممبر دارد؟",
        ((first_id, "خبرفوری", "khabarfori"), (second_id, "زومیت", "zoomit")),
    )

    assert matched == frozenset((second_id,))


def test_member_question_is_recognized_as_a_catalog_profile_question() -> None:
    assert channel_profile_fields("خوب میتونم بدونم چقدر ممبر داره؟") == ("subscribers",)


def test_member_question_without_a_channel_fails_closed_to_a_channel_clarification() -> None:
    fact = catalog_channel_profile_clarification_fact()
    decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, (fact,))

    assert "نام یا شناسه کانال" in decision.customer_message
    assert not decision.requires_human
    assert evidence[0].customer_safe_text == decision.customer_message


def test_channel_member_answer_is_deterministic_and_source_backed() -> None:
    channel_id = uuid4()
    channel = ChannelRecord(
        id=channel_id,
        organization_id=uuid4(),
        account_id=uuid4(),
        name="خبرفوری",
        subscribers=1_234_567,
        average_views=321_000,
        public_url="https://t.me/khabarfori",
        telegram_username="khabarfori",
        category="اخبار",
    )
    fact = catalog_channel_summary_fact((channel,), ("subscribers",))

    decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, (fact,))

    assert "خبرفوری" in decision.customer_message
    assert "1,234,567" in decision.customer_message
    assert "بازدید" not in decision.customer_message
    assert decision.customer_message == fact.text
    assert evidence[0].source_versions == (f"channel:{channel_id}",)


def test_named_channel_tariff_guidance_does_not_ask_for_the_channel_again() -> None:
    fact = catalog_tariff_fact("خبرفوری")

    assert "خبرفوری" in fact.text
    assert "نام کانال" not in fact.text


def test_named_advertising_enquiry_is_warm_and_asks_only_for_timing() -> None:
    channel = ChannelRecord(
        id=uuid4(),
        organization_id=uuid4(),
        account_id=uuid4(),
        name="خبرفردا",
    )

    fact = catalog_channel_enquiry_fact((channel,))
    decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, (fact,))

    assert decision.customer_message == (
        "حتماً. برای تبلیغ در کانال «خبرفردا»، لطفاً تاریخ و ساعت مدنظرتون رو بفرمایید "
        "تا ظرفیت همان بازه رو بررسی کنم."
    )
    assert "ممنونم" not in decision.customer_message
    assert "نام کانال" not in decision.customer_message
    assert evidence[0].source_versions == (f"channel:{channel.id}",)


def test_channel_name_containing_farda_never_triggers_tomorrow_availability() -> None:
    message = "من میخواستم در کانال خبرفردا تبلیغ کنم"

    assert not _has_availability_request(message)
    assert _requested_day(message, datetime(2026, 9, 12, tzinfo=UTC)) is None


def test_explicit_tomorrow_request_is_still_recognized() -> None:
    message = "برای خبرفردا فردا ساعت ۱۸ ظرفیت دارید؟"

    assert _has_availability_request(message)
    assert _requested_day(message, datetime(2026, 9, 12, tzinfo=UTC)) is not None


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
    assert "زمان مدنظرتون" in decision.customer_message
    assert "ممنونم" not in decision.customer_message
    assert evidence[0].kind.value == "eligible_plans"
    assert evidence[0].source_versions == (
        "plan:11111111-1111-1111-1111-111111111111",
        "plan:22222222-2222-2222-2222-222222222222",
    )


def test_multiple_named_channel_tariffs_include_every_plan_with_plan_evidence() -> None:
    first_id = uuid4()
    second_id = uuid4()
    fact = catalog_plan_summaries_fact(
        (
            (first_id, "خبرفوری", (("• پست: ۱۲,۰۰۰,۰۰۰ تومان", "plan:first"),)),
            (second_id, "زومیت", (("• بنر: ۵,۰۰۰,۰۰۰ تومان", "plan:second"),)),
        )
    )

    decision, evidence = bind_published_answer(FAIL_CLOSED_DECISION, (fact,))

    assert "خبرفوری" in decision.customer_message
    assert "زومیت" in decision.customer_message
    assert "پست" in decision.customer_message
    assert "بنر" in decision.customer_message
    assert evidence[0].source_versions == ("plan:first", "plan:second")
