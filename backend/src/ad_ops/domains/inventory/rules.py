from datetime import datetime

from ad_ops.domains.inventory.entities import HoldState, SlotState
from ad_ops.shared.errors import ApplicationError


def validate_interval(starts_at: datetime, ends_at: datetime) -> None:
    if starts_at.tzinfo is None or ends_at.tzinfo is None:
        raise ApplicationError(
            "INVALID_SLOT_INTERVAL", "Slot timestamps must include a timezone.", 422
        )
    if ends_at <= starts_at:
        raise ApplicationError("INVALID_SLOT_INTERVAL", "Slot end must be after its start.", 422)


def effective_hold_state(state: HoldState, expires_at: datetime, now: datetime) -> HoldState:
    if state is HoldState.ACTIVE and expires_at <= now:
        return HoldState.EXPIRED
    return state


def require_open_slot(state: SlotState) -> None:
    if state is not SlotState.OPEN:
        raise ApplicationError("SLOT_RETIRED", "The slot is retired.", 409)


def require_reservable_hold(state: HoldState) -> None:
    errors = {
        HoldState.RELEASED: ("HOLD_RELEASED", "The hold has been released."),
        HoldState.EXPIRED: ("HOLD_EXPIRED", "The hold has expired."),
        HoldState.CONVERTED: ("HOLD_ALREADY_CONVERTED", "The hold is already reserved."),
    }
    if state in errors:
        code, message = errors[state]
        raise ApplicationError(code, message, 409)
