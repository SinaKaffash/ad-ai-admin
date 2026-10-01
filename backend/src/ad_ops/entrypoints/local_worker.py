"""Run durable background workflows locally without a message broker."""

import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime

from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.publishing.persistence import SqlAlchemyPublishingUnitOfWorkFactory
from ad_ops.domains.publishing.service import OutboxDispatcher, PublicationConsumer
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.entrypoints.worker.app import _with_engine
from ad_ops.infrastructure.config import get_settings
from ad_ops.infrastructure.logging import configure_logging
from ad_ops.infrastructure.publishing import (
    SandboxPublishingAdapter,
    UnavailableProductionPublishingAdapter,
)
from ad_ops.shared.errors import ApplicationError

logger = logging.getLogger(__name__)


async def _run_safely(name: str, operation: Callable[[], Awaitable[object]]) -> None:
    try:
        result = await operation()
        if result:
            try:
                count = len(result)  # type: ignore[arg-type]
            except TypeError:
                count = 1
            logger.info(
                "local worker operation completed",
                extra={"fields": {"operation": name, "result_count": count}},
            )
    except Exception as exc:
        fields = {"operation": name, "error_type": type(exc).__name__}
        if isinstance(exc, ProgrammingError):
            sqlstate = getattr(exc.orig, "sqlstate", None)
            if sqlstate:
                fields["database_error_code"] = sqlstate
            if sqlstate in {"42703", "42P01"}:
                fields["error_code"] = "DATABASE_SCHEMA_OUTDATED"
                fields["resolution"] = "Run Alembic migrations before restarting the worker."
        if isinstance(exc, ApplicationError):
            fields["error_code"] = exc.code
        if isinstance(exc, TypeError):
            # Type errors are application-programming failures and their standard
            # messages contain no customer payload. Keep this actionable in the
            # JSON formatter, which intentionally omits full tracebacks.
            fields["error_code"] = "WORKER_TYPE_ERROR"
            fields["error_message"] = str(exc)[:160]
        if isinstance(exc, ValueError):
            # Preserve actionable validation shape without logging the rejected
            # payload, which can contain customer or receipt information.
            fields["validation_message"] = str(exc)[:160]
        logger.exception(
            "local worker operation failed",
            extra={"fields": fields},
        )


async def run_cycle(*, include_maintenance: bool = False) -> None:
    settings = get_settings()
    await _run_safely("materialize", lambda: _with_engine("materialize"))
    await _run_safely("generate", lambda: _with_engine("generate"))

    async def dispatch_due_responses() -> object:
        response_ids = await _with_engine("due")
        for response_id in response_ids:
            result = await _with_engine("dispatch", str(response_id))
            logger.info(
                "AI reply dispatch completed",
                extra={
                    "fields": {
                        "response_id": str(response_id),
                        "state": result.state,
                        "error_code": result.failure_code,
                    }
                },
            )
        return response_ids

    await _run_safely("dispatch_responses", dispatch_due_responses)

    engine = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    factory = SqlAlchemyPublishingUnitOfWorkFactory(
        async_sessionmaker(engine, expire_on_commit=False)
    )
    adapter = (
        UnavailableProductionPublishingAdapter()
        if settings.production_publishing_enabled
        else SandboxPublishingAdapter()
    )
    consumer = PublicationConsumer(
        factory,
        adapter,
        retry_base_seconds=settings.publication_retry_base_seconds,
        retry_cap_seconds=settings.publication_retry_cap_seconds,
    )

    async def dispatch_publications() -> object:
        async def consume(job_id):  # type: ignore[no-untyped-def]
            await consumer.consume(job_id)

        return await OutboxDispatcher(factory, consume).dispatch_due()

    async def reconcile_publications() -> object:
        async with factory() as uow:
            job_ids = await uow.jobs_requiring_reconciliation(  # type: ignore[no-untyped-call]
                datetime.now(UTC), 100
            )
        for job_id in job_ids:
            await consumer.reconcile(job_id)
        return job_ids

    try:
        await _run_safely("dispatch_publications", dispatch_publications)
        if include_maintenance:
            await _run_safely("recover_responses", lambda: _with_engine("recover"))
            await _run_safely(
                "recover_confirmed_unavailable_responses",
                lambda: _with_engine("recover_unavailable"),
            )
            await _run_safely("reconcile_publications", reconcile_publications)
    finally:
        await engine.dispose()


async def serve() -> None:
    settings = get_settings()
    if settings.task_backend != "local":
        raise RuntimeError("local worker requires AD_OPS_TASK_BACKEND=local")
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(signal_name, stopped.set)

    logger.info(
        "local worker started",
        extra={
            "fields": {
                "ai_provider": settings.ai_provider,
                "ai_model": (
                    settings.ai_primary_model
                    if settings.ai_provider == "openai_compatible"
                    else settings.ai_model
                ),
                "primary_endpoint_configured": (settings.ai_provider == "openai_compatible"),
            }
        },
    )
    cycle = 0
    while not stopped.is_set():
        await run_cycle(include_maintenance=cycle % 15 == 0)
        cycle += 1
        with suppress(TimeoutError):
            await asyncio.wait_for(stopped.wait(), timeout=2.0)
    logger.info("local worker stopped")


def main() -> None:
    configure_asyncio_for_psycopg()
    settings = get_settings()
    configure_logging(settings.log_level)
    with suppress(KeyboardInterrupt):
        asyncio.run(serve())


if __name__ == "__main__":
    main()
