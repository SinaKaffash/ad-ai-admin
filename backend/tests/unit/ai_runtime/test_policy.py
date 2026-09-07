from datetime import UTC, datetime, time

import pytest

from ad_ops.domains.ai_runtime.aggregation import aggregation_deadline, next_ready_at
from ad_ops.domains.ai_runtime.entities import DelayContext, IntentCategory, WorkingHours
from ad_ops.domains.ai_runtime.policy import IntentDelayPolicy, retry_at


def test_burst_quiet_window_moves_but_never_past_45_second_deadline() -> None:
    first = datetime(2026, 9, 7, 8, tzinfo=UTC)
    deadline = aggregation_deadline(first, 45)

    assert next_ready_at(first, 12, deadline) == datetime(2026, 9, 7, 8, 0, 12, tzinfo=UTC)
    assert next_ready_at(datetime(2026, 9, 7, 8, 0, 10, tzinfo=UTC), 12, deadline) == datetime(
        2026, 9, 7, 8, 0, 22, tzinfo=UTC
    )
    assert next_ready_at(datetime(2026, 9, 7, 8, 0, 44, tzinfo=UTC), 12, deadline) == deadline


def test_out_of_hours_rolls_to_next_opening_in_asia_tehran() -> None:
    policy = IntentDelayPolicy()
    schedule = WorkingHours(frozenset({6, 7}), time(9), time(17))
    # Friday 18:30 in Tehran; next opening is Saturday 09:00 (+03:30).
    now = datetime(2026, 9, 4, 15, tzinfo=UTC)

    result = policy.not_before(
        now=now,
        context=DelayContext(IntentCategory.GENERAL, "Asia/Tehran", schedule, 1, 0),
    )

    assert result == datetime(2026, 9, 5, 5, 30, tzinfo=UTC)


def test_policy_uses_real_zone_rules_across_dst_boundary() -> None:
    policy = IntentDelayPolicy()
    schedule = WorkingHours(frozenset({7}), time(9), time(17))
    # Europe/Berlin has changed to UTC+2 by this Sunday.
    now = datetime(2026, 3, 28, 20, tzinfo=UTC)

    result = policy.not_before(
        now=now,
        context=DelayContext(IntentCategory.GENERAL, "Europe/Berlin", schedule, 1, 0),
    )

    assert result == datetime(2026, 3, 29, 7, tzinfo=UTC)


@pytest.mark.parametrize(
    ("attempt", "seconds"),
    [(1, 5), (2, 10), (3, 20), (8, 60)],
)
def test_exponential_backoff_is_bounded(attempt: int, seconds: int) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert retry_at(now, attempt, base_seconds=5, cap_seconds=60).timestamp() == (
        now.timestamp() + seconds
    )
