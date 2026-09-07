from ad_ops.domains.publishing.entities import (
    PlatformErrorKind,
    PlatformPublishError,
    PublicationCommand,
    PublishResult,
    ReconciliationResult,
)


def classify_platform_error(
    *, status_code: int | None, delivery_outcome_unknown: bool
) -> PlatformErrorKind:
    """Classify sanitized adapter failures without exposing platform response bodies."""

    if delivery_outcome_unknown:
        return PlatformErrorKind.AMBIGUOUS
    if status_code == 429 or status_code is not None and status_code >= 500:
        return PlatformErrorKind.TRANSIENT
    return PlatformErrorKind.PERMANENT


class SandboxPublishingAdapter:
    """Non-network adapter used while production publication is disabled.

    Stable IDs model a platform idempotency key and make contract tests deterministic.
    """

    def __init__(self) -> None:
        self._published: dict[str, str] = {}

    async def publish(self, command: PublicationCommand) -> PublishResult:
        external_id = self._published.setdefault(
            command.idempotency_key, f"sandbox:{command.job_id}"
        )
        return PublishResult(external_id)

    async def reconcile(self, command: PublicationCommand) -> ReconciliationResult:
        external_id = self._published.get(command.idempotency_key)
        return ReconciliationResult(external_id is not None, external_id)


class UnavailableProductionPublishingAdapter:
    """Fail closed until a separately reviewed production adapter is supplied."""

    async def publish(self, command: PublicationCommand) -> PublishResult:
        raise PlatformPublishError(
            PlatformErrorKind.PERMANENT,
            "PRODUCTION_ADAPTER_UNAVAILABLE",
            "Production publication is not configured.",
        )

    async def reconcile(self, command: PublicationCommand) -> ReconciliationResult:
        return ReconciliationResult(False)
