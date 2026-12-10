from ad_ops.domains.ai_runtime.sales_state import (
    EMPTY_REQUIREMENTS,
    AdvertisementState,
    StateExtractionPatch,
    advertisement_readiness,
    deterministic_conversation_state,
    discovery_decision,
    extract_sales_update,
    initial_sales_state_values,
    merge_semantic_state,
    pending_customer_intent,
)


def test_explicit_persian_advertising_enquiry_starts_discovery() -> None:
    update = extract_sales_update("می‌خواهم در کانال‌های شما تبلیغ بگذارم")

    assert update.is_campaign_enquiry is True
    assert update.requirements == {"advertising": True}
    decision = discovery_decision({**EMPTY_REQUIREMENTS, **update.requirements})
    assert decision.intent.value == "campaign_requirements"
    assert decision.next_action.value == "ask_for_requirements"
    assert "کسب‌وکارتون" in decision.customer_message
    assert "روز یا ساعتی" in decision.customer_message


def test_explicit_english_advertising_enquiry_is_recognized() -> None:
    update = extract_sales_update("I want to place advertisements on your channels")

    assert update.is_campaign_enquiry is True
    assert update.requirements["advertising"] is True


def test_plainly_stated_campaign_fields_are_extracted_without_guessing() -> None:
    update = extract_sales_update(
        "برای تبلیغ، حوزه: پزشکی، کانال: اخبار مشهد، فردا ساعت 20:00 و بنر فرستادم"
    )

    assert update.is_campaign_enquiry is True
    assert update.requirements["business_type"] == "پزشکی"
    assert update.requirements["channel"] == "اخبار مشهد"
    assert update.requirements["date"] == "فردا"
    assert update.requirements["time"] == "20:00"
    assert update.requirements["placement_type"] == "specified"
    assert update.requirements["creative"] == "provided"


def test_customer_stated_business_is_captured_for_recommendations() -> None:
    update = extract_sales_update("من یک گاوداری دارم و می‌خواهم در کانال شما تبلیغ کنم")

    assert update.is_campaign_enquiry is True
    assert update.requirements["business_type"] == "گاوداری"


def test_small_talk_does_not_create_business_intent() -> None:
    update = extract_sales_update("خوشحالم شما هم خوب هستید")

    assert update.is_campaign_enquiry is False
    assert update.requirements == {"advertising": False}


def test_initial_state_values_are_available_before_database_flush() -> None:
    values = initial_sales_state_values()

    assert values["phase"] == "social_opening"
    assert values["customer_has_business_intent"] is False
    assert values["sales_stage"] == "SOCIAL_OPENING"
    assert values["version"] == 1
    assert values["requirements"] == EMPTY_REQUIREMENTS


def test_semantic_business_profile_is_merged_into_durable_state() -> None:
    state = merge_semantic_state(
        deterministic_conversation_state(
            ("I have a business selling digital products like mobile phones and laptops",)
        ),
        StateExtractionPatch.model_validate(
            {
                "customer_profile": {
                    "business_category": "digital_products",
                    "business_description": "selling digital products",
                    "products": ["mobile phones", "laptops", "mobile phones"],
                }
            }
        ),
    )

    assert state["customer_profile"] == {
        "business_category": "digital_products",
        "business_description": "selling digital products",
        "products": ["mobile phones", "laptops"],
    }


def test_transcript_rebuild_retracts_removed_business_facts() -> None:
    original = merge_semantic_state(
        deterministic_conversation_state(("I sell phones",)),
        StateExtractionPatch.model_validate(
            {"customer_profile": {"business_category": "digital_products", "products": ["phones"]}}
        ),
    )
    rebuilt = merge_semantic_state(deterministic_conversation_state(("I sell furniture",)), None)

    assert original["customer_profile"]["products"] == ["phones"]  # type: ignore[index]
    assert rebuilt["customer_profile"]["products"] == []  # type: ignore[index]


def test_semantic_patch_cannot_set_commercial_answered_flags() -> None:
    state = merge_semantic_state(
        deterministic_conversation_state(("تعرفه چنده؟",)),
        StateExtractionPatch.model_validate({"commercial": {"asked_for_tariff": True}}),
    )

    assert state["commercial"]["asked_for_tariff"] is True  # type: ignore[index]
    assert state["commercial"]["tariff_answered"] is False  # type: ignore[index]


def test_explicit_advertisement_readiness_and_pending_intent_are_deterministic() -> None:
    assert (
        advertisement_readiness("هنوز بنر ندارم، فقط قیمت رو می‌خوام")
        is AdvertisementState.NOT_READY
    )
    assert advertisement_readiness("بنر تبلیغم آماده‌ست") is AdvertisementState.READY_NOT_SUBMITTED
    assert advertisement_readiness("تعرفه تبلیغات چنده؟") is None
    assert pending_customer_intent("تعرفه تبلیغات در اخبار مشهد چقدره؟").value == (
        "GET_ADVERTISEMENT_TARIFF"
    )
    assert pending_customer_intent("فردا ساعت ۸ جای خالی دارید؟").value == (
        "GET_ADVERTISEMENT_AVAILABILITY"
    )
