from uuid import uuid4

import pytest

from ad_ops.domains.publishing.entities import DeliveryMode, PlatformErrorKind, PublicationCommand
from ad_ops.infrastructure.publishing import SandboxPublishingAdapter, classify_platform_error


@pytest.mark.asyncio
async def test_sandbox_adapter_honors_idempotency_key() -> None:
    adapter = SandboxPublishingAdapter()
    command = PublicationCommand(
        uuid4(), uuid4(), uuid4(), {"text": "test"}, "stable-key", DeliveryMode.SANDBOX, 1
    )

    first = await adapter.publish(command)
    second = await adapter.publish(command)
    reconciled = await adapter.reconcile(command)

    assert first == second
    assert reconciled.found
    assert reconciled.external_publication_id == first.external_publication_id


@pytest.mark.parametrize(
    ("status", "unknown", "expected"),
    [
        (429, False, PlatformErrorKind.TRANSIENT),
        (503, False, PlatformErrorKind.TRANSIENT),
        (400, False, PlatformErrorKind.PERMANENT),
        (None, True, PlatformErrorKind.AMBIGUOUS),
    ],
)
def test_platform_error_classification(
    status: int | None, unknown: bool, expected: PlatformErrorKind
) -> None:
    assert classify_platform_error(status_code=status, delivery_outcome_unknown=unknown) is expected
