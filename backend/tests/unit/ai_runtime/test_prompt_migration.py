from ad_ops.domains.ai_runtime.persistence import _prompt_lookup_keys


def test_split_prompt_keys_fall_back_to_the_legacy_tenant_prompt() -> None:
    assert _prompt_lookup_keys("conversation.customer_reply") == (
        "conversation.customer_reply",
        "conversation.decision",
    )
    assert _prompt_lookup_keys("conversation.orchestration") == (
        "conversation.orchestration",
        "conversation.decision",
    )


def test_unrelated_prompt_keys_do_not_cross_fallback_boundaries() -> None:
    assert _prompt_lookup_keys("catalog.preview") == ("catalog.preview",)
