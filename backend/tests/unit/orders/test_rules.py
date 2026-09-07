from datetime import UTC, datetime, timedelta

import pytest

from ad_ops.domains.orders.entities import (
    ApprovalState,
    DiscountState,
    OrderState,
    QuotationState,
    ReceiptState,
    ReviewDecision,
)
from ad_ops.domains.orders.rules import (
    decide_channel,
    decide_discount,
    decide_receipt,
    derive_order_state,
    require_live_quotation,
)
from ad_ops.shared.errors import ApplicationError


def test_discount_submission_remains_pending_until_separate_decision() -> None:
    assert DiscountState.PENDING is not DiscountState.APPROVED
    assert decide_discount(DiscountState.PENDING, ReviewDecision.APPROVED) is DiscountState.APPROVED


@pytest.mark.parametrize(
    ("function", "state"),
    [
        (decide_discount, DiscountState.APPROVED),
        (decide_receipt, ReceiptState.REJECTED),
        (decide_channel, ApprovalState.APPROVED),
    ],
)
def test_duplicate_decisions_are_rejected(function, state) -> None:
    with pytest.raises(ApplicationError) as caught:
        function(state, ReviewDecision.APPROVED)
    assert caught.value.code.endswith("ALREADY_DECIDED")


def test_stale_quotation_cannot_become_an_order() -> None:
    now = datetime(2026, 9, 7, tzinfo=UTC)
    with pytest.raises(ApplicationError) as caught:
        require_live_quotation(QuotationState.ISSUED, now - timedelta(seconds=1), now)
    assert caught.value.code == "QUOTATION_EXPIRED"


def test_multi_channel_approval_is_independent_and_partial() -> None:
    assert (
        derive_order_state((ApprovalState.APPROVED, ApprovalState.PENDING))
        is OrderState.PARTIALLY_APPROVED
    )
    assert (
        derive_order_state((ApprovalState.APPROVED, ApprovalState.APPROVED)) is OrderState.APPROVED
    )
    assert (
        derive_order_state((ApprovalState.APPROVED, ApprovalState.REJECTED)) is OrderState.REJECTED
    )
