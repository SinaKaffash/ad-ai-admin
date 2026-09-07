from datetime import UTC, datetime, timedelta

import pytest

from ad_ops.domains.inventory.entities import HoldState, SlotState
from ad_ops.domains.inventory.rules import (
    effective_hold_state,
    require_open_slot,
    require_reservable_hold,
    validate_interval,
)
from ad_ops.shared.errors import ApplicationError


def test_active_hold_expires_at_boundary() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert effective_hold_state(HoldState.ACTIVE, now, now) is HoldState.EXPIRED
    assert (
        effective_hold_state(HoldState.ACTIVE, now + timedelta(seconds=1), now) is HoldState.ACTIVE
    )
    assert effective_hold_state(HoldState.RELEASED, now, now) is HoldState.RELEASED


@pytest.mark.parametrize(
    ("state", "code"),
    [
        (HoldState.RELEASED, "HOLD_RELEASED"),
        (HoldState.EXPIRED, "HOLD_EXPIRED"),
        (HoldState.CONVERTED, "HOLD_ALREADY_CONVERTED"),
    ],
)
def test_invalid_reservation_transitions_have_stable_codes(state: HoldState, code: str) -> None:
    with pytest.raises(ApplicationError) as captured:
        require_reservable_hold(state)
    assert captured.value.code == code


def test_retired_slot_and_invalid_interval_are_rejected() -> None:
    with pytest.raises(ApplicationError) as retired:
        require_open_slot(SlotState.RETIRED)
    assert retired.value.code == "SLOT_RETIRED"
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ApplicationError) as interval:
        validate_interval(now, now)
    assert interval.value.code == "INVALID_SLOT_INTERVAL"
