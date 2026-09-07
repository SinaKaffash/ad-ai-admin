from datetime import UTC, datetime, timedelta

import pytest

from ad_ops.domains.catalog.entities import (
    DraftData,
    PlanVersionState,
    Rule,
    RuleOperator,
)
from ad_ops.domains.catalog.rules import (
    ensure_editable,
    is_effective,
    is_eligible,
    require_revision,
    validate_draft,
)
from ad_ops.shared.errors import ApplicationError


def draft(start: datetime, end: datetime | None) -> DraftData:
    return DraftData("Plan", None, 1000, "IRR", start, end, (), ())


def test_version_selection_uses_half_open_validity_period() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(days=1)
    assert is_effective(start, end, start)
    assert is_effective(start, end, end - timedelta(microseconds=1))
    assert not is_effective(start, end, end)


def test_plan_eligibility_fails_closed_for_missing_or_invalid_criteria() -> None:
    rules = (
        Rule("audience", RuleOperator.IN, ("business", "consumer")),
        Rule("minimum_budget", RuleOperator.GTE, ("1000",)),
    )
    assert is_eligible(rules, {"audience": "business", "minimum_budget": "1500"})
    assert not is_eligible(rules, {"audience": "business"})
    assert not is_eligible(rules, {"audience": "business", "minimum_budget": "unknown"})


def test_invalid_or_naive_intervals_are_rejected() -> None:
    start = datetime(2026, 1, 2, tzinfo=UTC)
    with pytest.raises(ApplicationError, match="Valid-to"):
        validate_draft(draft(start, start))
    with pytest.raises(ApplicationError, match="timezone"):
        validate_draft(draft(datetime(2026, 1, 1), None))


def test_published_version_is_immutable() -> None:
    ensure_editable(PlanVersionState.DRAFT)
    with pytest.raises(ApplicationError) as captured:
        ensure_editable(PlanVersionState.PUBLISHED)
    assert captured.value.code == "PUBLISHED_VERSION_IMMUTABLE"


def test_stale_revision_is_rejected() -> None:
    require_revision(3, 3)
    with pytest.raises(ApplicationError) as captured:
        require_revision(4, 3)
    assert captured.value.code == "REVISION_CONFLICT"
