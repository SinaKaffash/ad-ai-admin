from datetime import UTC, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ad_ops.domains.ai_runtime.entities import DelayContext, IntentCategory
from ad_ops.shared.errors import ApplicationError


class DelayPolicy(Protocol):
    def not_before(self, *, now: datetime, context: DelayContext) -> datetime: ...


class IntentDelayPolicy:
    """Deterministic delay policy; no randomness and no blocking sleeps."""

    _BASE_SECONDS = {
        IntentCategory.GREETING: 2,
        IntentCategory.GENERAL: 5,
        IntentCategory.COMPLEX: 15,
    }

    def not_before(self, *, now: datetime, context: DelayContext) -> datetime:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        try:
            timezone = ZoneInfo(context.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ApplicationError(
                "ORGANIZATION_TIMEZONE_INVALID", "The organization timezone is invalid.", 500
            ) from exc
        delay = self._BASE_SECONDS[context.intent]
        delay += min(max(context.recent_message_count - 1, 0) * 2, 10)
        delay += min(max(context.complexity, 0) * 3, 30)
        candidate = now.astimezone(UTC) + timedelta(seconds=delay)
        schedule = context.working_hours
        if schedule is None:
            return candidate
        local = candidate.astimezone(timezone)
        for day_offset in range(8):
            day = local.date() + timedelta(days=day_offset)
            if day.isoweekday() not in schedule.weekdays:
                continue
            opening = datetime.combine(day, schedule.opens_at, timezone)
            closing = datetime.combine(day, schedule.closes_at, timezone)
            if day_offset == 0 and opening <= local < closing:
                return candidate
            if local < opening or day_offset > 0:
                return opening.astimezone(UTC)
        raise ApplicationError(
            "WORKING_HOURS_INVALID", "No reply window exists in the configured schedule.", 500
        )


def retry_at(
    now: datetime, attempt_number: int, *, base_seconds: int, cap_seconds: int
) -> datetime:
    """Bounded exponential backoff. attempt_number starts at one."""

    exponent = max(attempt_number - 1, 0)
    return now + timedelta(seconds=min(base_seconds * (2**exponent), cap_seconds))
