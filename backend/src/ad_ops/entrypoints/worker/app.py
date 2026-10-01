# mypy: disable-error-code="misc,no-untyped-call"
import asyncio
from datetime import UTC, datetime
from uuid import UUID

from celery import Celery
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.ai_runtime.autonomy import AutonomousMessagingService
from ad_ops.domains.ai_runtime.drafting import DraftDecisionService
from ad_ops.domains.ai_runtime.entities import DispatchWork
from ad_ops.domains.ai_runtime.generation import DraftGenerationService
from ad_ops.domains.ai_runtime.knowledge import PublishedKnowledgeReader
from ad_ops.domains.ai_runtime.persistence import (
    SqlAlchemyAutonomyUnitOfWork,
    SqlAlchemyDecisionTraceStore,
    SqlAlchemyDraftInputRepository,
    SqlAlchemyPromptRegistry,
)
from ad_ops.domains.ai_runtime.policy import IntentDelayPolicy
from ad_ops.domains.ai_runtime.provider import ProviderConfig
from ad_ops.domains.ai_runtime.sales_state import SemanticStateExtractor
from ad_ops.domains.ai_runtime.service import ResponseEngine
from ad_ops.domains.conversations.persistence import SqlAlchemyConversationUnitOfWorkFactory
from ad_ops.domains.publishing.persistence import SqlAlchemyPublishingUnitOfWorkFactory
from ad_ops.domains.publishing.service import OutboxDispatcher, PublicationConsumer
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.ai_provider import build_ai_provider
from ad_ops.infrastructure.config import get_settings
from ad_ops.infrastructure.logging import configure_logging
from ad_ops.infrastructure.publishing import (
    SandboxPublishingAdapter,
    UnavailableProductionPublishingAdapter,
)
from ad_ops.infrastructure.secrets import EnvironmentSecretResolver
from ad_ops.infrastructure.telegram import TelegramBusinessAdapter, telegram_draft_id

settings = get_settings()
configure_logging(settings.log_level)

configure_asyncio_for_psycopg()

celery_app = Celery(
    "ad_ops",
    broker=settings.rabbitmq_url.get_secret_value(),
    backend=settings.redis_url.get_secret_value(),
)
celery_app.conf.update(
    accept_content=["json"],
    enable_utc=True,
    result_serializer="json",
    task_serializer="json",
    timezone="UTC",
    task_track_started=True,
    worker_hijack_root_logger=False,
    beat_schedule={
        "materialize-due-conversation-batches": {
            "task": "ad_ops.materialize_due_batches",
            "schedule": 2.0,
        },
        "enqueue-due-responses": {
            "task": "ad_ops.enqueue_due_responses",
            "schedule": 2.0,
        },
        "generate-awaiting-ai-drafts": {
            "task": "ad_ops.generate_awaiting_ai_drafts",
            "schedule": 2.0,
        },
        "recover-stuck-response-sends": {
            "task": "ad_ops.recover_stuck_response_sends",
            "schedule": 30.0,
        },
        "recover-confirmed-unavailable-response-sends": {
            "task": "ad_ops.recover_confirmed_unavailable_response_sends",
            "schedule": 30.0,
        },
        "dispatch-publication-outbox": {
            "task": "ad_ops.dispatch_publication_outbox",
            "schedule": 2.0,
        },
        "reconcile-publications": {
            "task": "ad_ops.reconcile_publications",
            "schedule": 30.0,
        },
    },
)


class _TelegramSender:
    def __init__(self) -> None:
        self._adapter = TelegramBusinessAdapter(
            api_base_url=settings.telegram_api_base_url,
            timeout_seconds=settings.telegram_http_timeout_seconds,
            trust_env=settings.telegram_http_trust_env,
            proxy_url=(
                settings.telegram_http_proxy_url.get_secret_value()
                if settings.telegram_http_proxy_url is not None
                else None
            ),
        )
        self._secrets = EnvironmentSecretResolver()

    async def send(self, work: DispatchWork) -> int:
        token = self._secrets.resolve(work.token_secret_ref)
        if not settings.telegram_streaming_enabled:
            return await self._adapter.send_text(
                token=token,
                business_connection_id=work.external_connection_id,
                chat_id=work.external_chat_id,
                text=work.text,
            )
        return await self._adapter.send_text_streamed(
            token=token,
            business_connection_id=work.external_connection_id,
            chat_id=work.external_chat_id,
            text=work.text,
            draft_id=telegram_draft_id(work.response_id),
            chunk_chars=settings.telegram_streaming_chunk_chars,
            interval_seconds=settings.telegram_streaming_interval_seconds,
            max_updates=settings.telegram_streaming_max_updates,
        )


async def _with_engine(operation: str, response_id: str | None = None):  # type: ignore[no-untyped-def]
    engine = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    factory = SqlAlchemyConversationUnitOfWorkFactory(
        sessions,
        quiet_window_seconds=settings.inbound_quiet_window_seconds,
        max_aggregation_seconds=settings.inbound_max_aggregation_seconds,
        response_max_attempts=settings.response_max_attempts,
    )
    service = ResponseEngine(
        factory,
        IntentDelayPolicy(),
        sender=_TelegramSender(),
        retry_base_seconds=settings.response_retry_base_seconds,
        retry_cap_seconds=settings.response_retry_cap_seconds,
    )
    try:
        if operation == "materialize":
            return await service.materialize_due_batches()
        if operation == "generate":
            if settings.ai_provider == "disabled":
                return ()
            # ``ai_openrouter_models`` contains provider-valid model IDs and is
            # always attempted in configured order before the Ollama fallback.
            # Never pass an Ollama tag such as qwen3.5:9b to OpenRouter.
            customer_provider = build_ai_provider(
                settings,
                openrouter_models=settings.customer_openrouter_model_priority,
            )
            customer_model = (
                settings.customer_openrouter_model_priority[0]
                if settings.ai_provider == "openrouter"
                else settings.ai_primary_model or ""
                if settings.ai_provider == "openai_compatible"
                else settings.customer_model
            )
            decisions = DraftDecisionService(
                customer_provider,
                SqlAlchemyPromptRegistry(sessions),
                SqlAlchemyDecisionTraceStore(sessions),
                ProviderConfig(
                    provider=settings.ai_provider,
                    model=customer_model,
                    config_version=f"{settings.ai_provider}-customer-v1",
                    max_output_tokens=settings.ai_customer_max_output_tokens,
                ),
                prompt_key="conversation.customer_reply",
            )
            generator = DraftGenerationService(
                SqlAlchemyDraftInputRepository(sessions),
                decisions,
                AutonomousMessagingService(lambda: SqlAlchemyAutonomyUnitOfWork(sessions)),
                knowledge=PublishedKnowledgeReader(sessions),
                routing_provider=build_ai_provider(
                    settings,
                    openrouter_models=settings.routing_openrouter_model_priority,
                ),
                routing_prompts=SqlAlchemyPromptRegistry(sessions),
                routing_config=ProviderConfig(
                    provider=settings.ai_provider,
                    model=(
                        settings.routing_openrouter_model_priority[0]
                        if settings.ai_provider == "openrouter"
                        else settings.ai_primary_model or ""
                        if settings.ai_provider == "openai_compatible"
                        else settings.ai_routing_model
                    ),
                    config_version=f"{settings.ai_provider}-routing-v1",
                    max_output_tokens=settings.ai_routing_max_output_tokens,
                ),
                state_extractor=SemanticStateExtractor(
                    customer_provider,
                    ProviderConfig(
                        provider=settings.ai_provider,
                        model=customer_model,
                        config_version=f"{settings.ai_provider}-state-extraction-v1",
                        temperature=0.0,
                        max_output_tokens=384,
                    ),
                ),
            )
            return await generator.generate_awaiting()
        if operation == "due":
            return await service.due_response_ids()
        if operation == "recover":
            return await service.recover_stuck_dispatches(
                timeout_seconds=settings.response_sending_timeout_seconds
            )
        if operation == "recover_unavailable":
            return await service.recover_confirmed_unavailable_deliveries(
                recovery_delay_seconds=settings.response_unavailable_recovery_delay_seconds,
                recovery_window_seconds=settings.response_unavailable_recovery_window_seconds,
                max_attempts=settings.response_unavailable_recovery_max_attempts,
            )
        assert response_id is not None
        return await service.dispatch(UUID(response_id))
    finally:
        await engine.dispose()


@celery_app.task(name="ad_ops.materialize_due_batches", ignore_result=True)
def materialize_due_batches() -> None:
    asyncio.run(_with_engine("materialize"))


@celery_app.task(name="ad_ops.generate_awaiting_ai_drafts", ignore_result=True)
def generate_awaiting_ai_drafts() -> None:
    asyncio.run(_with_engine("generate"))


@celery_app.task(name="ad_ops.enqueue_due_responses", ignore_result=True)
def enqueue_due_responses() -> None:
    for response_id in asyncio.run(_with_engine("due")):
        dispatch_response.delay(str(response_id))


@celery_app.task(name="ad_ops.dispatch_response", ignore_result=True)
def dispatch_response(response_id: str) -> None:
    # Duplicate task delivery is harmless: authorization atomically moves PENDING to
    # SENDING, and subsequent deliveries skip non-pending responses.
    asyncio.run(_with_engine("dispatch", response_id))


@celery_app.task(name="ad_ops.recover_stuck_response_sends", ignore_result=True)
def recover_stuck_response_sends() -> None:
    asyncio.run(_with_engine("recover"))


@celery_app.task(name="ad_ops.recover_confirmed_unavailable_response_sends", ignore_result=True)
def recover_confirmed_unavailable_response_sends() -> None:
    asyncio.run(_with_engine("recover_unavailable"))


async def _publishing_operation(operation: str, job_id: str | None = None):  # type: ignore[no-untyped-def]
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

    async def enqueue(value: UUID) -> None:
        publish_advertisement.delay(str(value))

    try:
        if operation == "dispatch":
            return await OutboxDispatcher(factory, enqueue).dispatch_due()
        if operation == "reconcile":
            async with factory() as uow:
                ids = await uow.jobs_requiring_reconciliation(datetime.now(UTC), 100)
            for value in ids:
                await consumer.reconcile(value)
            return len(ids)
        assert job_id is not None
        return await consumer.consume(UUID(job_id))
    finally:
        await engine.dispose()


@celery_app.task(name="ad_ops.dispatch_publication_outbox", ignore_result=True)
def dispatch_publication_outbox() -> None:
    asyncio.run(_publishing_operation("dispatch"))


@celery_app.task(name="ad_ops.publish_advertisement", ignore_result=True)
def publish_advertisement(job_id: str) -> None:
    asyncio.run(_publishing_operation("consume", job_id))


@celery_app.task(name="ad_ops.reconcile_publications", ignore_result=True)
def reconcile_publications() -> None:
    asyncio.run(_publishing_operation("reconcile"))
