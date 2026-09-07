from datetime import datetime

from ad_ops.domains.orders.entities import (
    ApprovalState,
    DiscountState,
    OrderState,
    QuotationState,
    ReceiptState,
    ReviewDecision,
)
from ad_ops.shared.errors import ApplicationError


def require_live_quotation(state: QuotationState, expires_at: datetime, now: datetime) -> None:
    if state is not QuotationState.ISSUED:
        raise ApplicationError("QUOTATION_NOT_ISSUED", "The quotation is not available.", 409)
    if expires_at <= now:
        raise ApplicationError("QUOTATION_EXPIRED", "The quotation has expired.", 409)


def decide_discount(current: DiscountState, decision: ReviewDecision) -> DiscountState:
    if current is not DiscountState.PENDING:
        raise ApplicationError("DISCOUNT_ALREADY_DECIDED", "The discount was already decided.", 409)
    return DiscountState(decision.value)


def decide_receipt(current: ReceiptState, decision: ReviewDecision) -> ReceiptState:
    if current is not ReceiptState.AWAITING_REVIEW:
        raise ApplicationError("RECEIPT_ALREADY_DECIDED", "The receipt was already reviewed.", 409)
    return ReceiptState(decision.value)


def decide_channel(current: ApprovalState, decision: ReviewDecision) -> ApprovalState:
    if current is not ApprovalState.PENDING:
        raise ApplicationError("APPROVAL_ALREADY_DECIDED", "The channel was already decided.", 409)
    return ApprovalState(decision.value)


def derive_order_state(states: tuple[ApprovalState, ...]) -> OrderState:
    if any(state is ApprovalState.REJECTED for state in states):
        return OrderState.REJECTED
    if states and all(state is ApprovalState.APPROVED for state in states):
        return OrderState.APPROVED
    if any(state is ApprovalState.APPROVED for state in states):
        return OrderState.PARTIALLY_APPROVED
    return OrderState.PAID_PENDING_APPROVAL
