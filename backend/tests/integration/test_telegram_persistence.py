# mypy: disable-error-code="no-untyped-def,no-any-return"
import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.catalog.persistence import MessagingAccountRecord
from ad_ops.domains.conversations.entities import (
    ConversationMode,
    EventKind,
    MessageChanged,
    NormalizedUpdate,
    RawEventMetadata,
)
from ad_ops.domains.conversations.persistence import (
    ConversationAssignmentRecord,
    ConversationRecord,
    InternalNoteRecord,
    MessageRecord,
    MessageRevisionRecord,
    OutboundAttemptRecord,
    PendingAiResponseRecord,
    ProcessingBatchMessageRecord,
    ProcessingBatchRecord,
    ResponseDeliveryFailureRecord,
    SqlAlchemyConversationUnitOfWorkFactory,
)
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
    RoleRecord,
    UserRecord,
)
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.infrastructure.database import Base, load_model_metadata
from ad_ops.infrastructure.telegram import TelegramBusinessAdapter
from ad_ops.shared.errors import ApplicationError

pytestmark = pytest.mark.integration
FIXTURES = Path(__file__).parents[1] / "fixtures" / "telegram"


async def ingest_fixture(factory, account_id, filename: str, now: datetime):
    body = (FIXTURES / filename).read_bytes()
    update = TelegramBusinessAdapter().normalize(body)
    metadata = RawEventMetadata(hashlib.sha256(body).hexdigest(), len(body), now)
    async with factory() as uow:
        result = await uow.ingest(account_id, update, metadata)
        await uow.commit()
        return result


async def ingest_synthetic_message(factory, account_id, *, update_id, message_id, now):
    update = NormalizedUpdate(
        update_id,
        EventKind.MESSAGE_NEW,
        MessageChanged(
            "bc_123",
            998877,
            "private",
            message_id,
            now,
            f"message-{message_id}",
            "TEXT",
            False,
            445566,
            False,
            "Customer",
        ),
    )
    async with factory() as uow:
        result = await uow.ingest(
            account_id,
            update,
            RawEventMetadata(
                hashlib.sha256(f"{update_id}:{message_id}".encode()).hexdigest(), 100, now
            ),
        )
        await uow.commit()
        return result


@pytest_asyncio.fixture
async def postgres_messaging() -> AsyncIterator[
    tuple[SqlAlchemyConversationUnitOfWorkFactory, uuid.UUID, uuid.UUID, uuid.UUID]
]:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    schema = f"messaging_test_{uuid.uuid4().hex}"
    admin = create_async_engine(url)
    async with admin.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        load_model_metadata()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            organization = OrganizationRecord(
                slug=f"org-{uuid.uuid4().hex[:10]}", name="Synthetic", timezone="Asia/Tehran"
            )
            session.add(organization)
            await session.flush()
            account = MessagingAccountRecord(
                organization_id=organization.id,
                name="Telegram sandbox",
                webhook_secret_digest="a" * 64,
                bot_token_secret_ref="env:TEST_TELEGRAM_TOKEN",
            )
            session.add(account)
            user = UserRecord(
                email=f"agent-{uuid.uuid4().hex[:8]}@example.test",
                display_name="Synthetic Agent",
                password_hash="not-a-production-password",
            )
            role = RoleRecord(
                code=f"TEST_{uuid.uuid4().hex[:8]}",
                name="Test role",
                description="Integration test role",
                is_system=False,
            )
            permission = PermissionRecord(
                code="conversation.manage", description="Manage conversations"
            )
            read_permission = PermissionRecord(
                code="conversation.read", description="Read conversations"
            )
            session.add_all([user, role, permission, read_permission])
            await session.flush()
            session.add_all(
                [
                    RolePermissionRecord(role_id=role.id, permission_id=permission.id),
                    RolePermissionRecord(role_id=role.id, permission_id=read_permission.id),
                    RoleAssignmentRecord(
                        organization_id=organization.id,
                        user_id=user.id,
                        role_id=role.id,
                        assigned_by_user_id=user.id,
                    ),
                ]
            )
            await session.commit()
            ids = account.id, organization.id, user.id
        yield SqlAlchemyConversationUnitOfWorkFactory(session_factory), *ids
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


@pytest.mark.asyncio
async def test_fixtures_create_revisions_tombstone_and_deduplicate(postgres_messaging) -> None:
    factory, account_id, _, _ = postgres_messaging
    now = datetime(2026, 1, 2, tzinfo=UTC)

    await ingest_fixture(factory, account_id, "business_connection.json", now)
    first = await ingest_fixture(
        factory, account_id, "new_message.json", now + timedelta(seconds=1)
    )
    duplicate = await ingest_fixture(
        factory, account_id, "new_message.json", now + timedelta(seconds=2)
    )
    await ingest_fixture(factory, account_id, "edited_message.json", now + timedelta(seconds=3))
    await ingest_fixture(factory, account_id, "deleted_messages.json", now + timedelta(seconds=4))

    assert first.duplicate is False
    assert duplicate.event_id == first.event_id
    assert duplicate.duplicate is True
    async with factory() as uow:
        message = await uow.session.scalar(
            select(MessageRecord).where(MessageRecord.external_message_id == 44)
        )
        assert message is not None
        assert message.direction == "INBOUND"
        assert message.current_revision == 2
        assert message.deleted_at == now + timedelta(seconds=4)
        revision_count = await uow.session.scalar(
            select(func.count())
            .select_from(MessageRevisionRecord)
            .where(MessageRevisionRecord.message_id == message.id)
        )
        assert revision_count == 2
        tombstone = await uow.session.scalar(
            select(MessageRecord).where(MessageRecord.external_message_id == 45)
        )
        assert tombstone is not None
        assert tombstone.current_revision == 0
        assert tombstone.deleted_at is not None


@pytest.mark.asyncio
async def test_reused_update_id_with_different_payload_is_rejected(postgres_messaging) -> None:
    factory, account_id, _, _ = postgres_messaging
    now = datetime(2026, 1, 2, tzinfo=UTC)
    await ingest_synthetic_message(factory, account_id, update_id=3001, message_id=61, now=now)

    with pytest.raises(ApplicationError) as conflict:
        await ingest_synthetic_message(
            factory,
            account_id,
            update_id=3001,
            message_id=62,
            now=now + timedelta(seconds=1),
        )

    assert conflict.value.code == "TELEGRAM_WEBHOOK_REPLAY_CONFLICT"


@pytest.mark.asyncio
async def test_human_controlled_conversation_persists_inbound_without_queuing_ai_work(
    postgres_messaging,
) -> None:
    factory, account_id, _, _ = postgres_messaging
    now = datetime(2026, 1, 2, tzinfo=UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_synthetic_message(factory, account_id, update_id=3051, message_id=71, now=now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        assert conversation is not None
        conversation.mode = ConversationMode.HUMAN_ACTIVE.value
        await uow.commit()

    await ingest_synthetic_message(
        factory, account_id, update_id=3052, message_id=72, now=now + timedelta(seconds=1)
    )

    async with factory() as uow:
        inbound_count = await uow.session.scalar(
            select(func.count())
            .select_from(MessageRecord)
            .where(MessageRecord.direction == "INBOUND")
        )
        batch_count = await uow.session.scalar(
            select(func.count()).select_from(ProcessingBatchRecord)
        )
    assert inbound_count == 2
    # The first message entered while AI control was active; the second did not
    # create background work after the explicit human takeover.
    assert batch_count == 1


@pytest.mark.asyncio
async def test_interrupted_send_is_failed_closed_without_disabling_future_ai_work(
    postgres_messaging,
) -> None:
    factory, account_id, organization_id, _ = postgres_messaging
    now = datetime(2026, 1, 2, 12, tzinfo=UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_fixture(factory, account_id, "new_message.json", now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        message = await uow.session.scalar(
            select(MessageRecord).where(MessageRecord.current_revision > 0)
        )
        assert conversation is not None and message is not None
        conversation.mode = "AI_ACTIVE"
        pending = PendingAiResponseRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            generated_for_version=conversation.version,
            source_message_id=message.id,
            source_message_revision=message.current_revision,
            text="پیام آزمایشی",
            not_before=now - timedelta(minutes=5),
            state="SENDING",
            created_at=now - timedelta(minutes=5),
            intent_category="GENERAL",
            attempt_count=1,
            max_attempts=3,
            next_attempt_at=now - timedelta(minutes=5),
            sending_started_at=now - timedelta(minutes=3),
        )
        manual_attempt = OutboundAttemptRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            idempotency_key="interrupted-manual-send",
            request_hash="a" * 64,
            text="manual test message",
            state="PENDING",
            correlation_id="test-correlation",
            created_at=now - timedelta(minutes=3),
        )
        uow.session.add_all((pending, manual_attempt))
        await uow.commit()
        pending_id = pending.id
        manual_attempt_id = manual_attempt.id
        conversation_id = conversation.id
    async with factory() as uow:
        recovered = await uow.recover_stuck_dispatches(now, now - timedelta(minutes=2), 100)
        await uow.commit()
    async with factory() as uow:
        pending = await uow.session.get(PendingAiResponseRecord, pending_id)
        manual_attempt = await uow.session.get(OutboundAttemptRecord, manual_attempt_id)
        conversation = await uow.session.get(ConversationRecord, conversation_id)
        failure_count = await uow.session.scalar(
            select(func.count()).select_from(ResponseDeliveryFailureRecord)
        )
        assert pending is not None and pending.state == "FAILED"
        assert pending.last_error_code == "DELIVERY_WORKER_LOST"
        assert manual_attempt is not None and manual_attempt.state == "UNKNOWN"
        assert manual_attempt.failure_code == "DELIVERY_WORKER_LOST"
        assert manual_attempt.completed_at == now
        assert conversation is not None and conversation.mode == "AI_ACTIVE"
    assert recovered == (pending_id,)
    assert failure_count == 1

    await ingest_synthetic_message(
        factory,
        account_id,
        update_id=3053,
        message_id=73,
        now=now + timedelta(minutes=1),
    )

    async with factory() as uow:
        next_batch = await uow.session.scalar(
            select(ProcessingBatchRecord)
            .where(
                ProcessingBatchRecord.conversation_id == conversation_id,
                ProcessingBatchRecord.state == "OPEN",
            )
            .order_by(ProcessingBatchRecord.created_at.desc())
        )
    assert next_batch is not None


@pytest.mark.asyncio
async def test_terminal_send_failure_keeps_ai_active_for_next_inbound(
    postgres_messaging,
) -> None:
    factory, account_id, organization_id, _ = postgres_messaging
    now = datetime(2026, 1, 2, 12, tzinfo=UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_fixture(factory, account_id, "new_message.json", now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        message = await uow.session.scalar(
            select(MessageRecord).where(MessageRecord.current_revision > 0)
        )
        assert conversation is not None and message is not None
        conversation.mode = ConversationMode.AI_ACTIVE.value
        pending = PendingAiResponseRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            generated_for_version=conversation.version,
            source_message_id=message.id,
            source_message_revision=message.current_revision,
            text="پیام آزمایشی",
            not_before=now - timedelta(seconds=1),
            state="SENDING",
            created_at=now - timedelta(seconds=1),
            intent_category="GENERAL",
            attempt_count=3,
            max_attempts=3,
            sending_started_at=now,
        )
        uow.session.add(pending)
        await uow.commit()
        pending_id = pending.id
        conversation_id = conversation.id

    async with factory() as uow:
        assert (
            await uow.fail_dispatch(
                pending_id,
                "TELEGRAM_API_UNAVAILABLE",
                now,
                retry_at=now + timedelta(seconds=5),
            )
            == "FAILED"
        )
        await uow.commit()

    await ingest_synthetic_message(
        factory,
        account_id,
        update_id=3054,
        message_id=74,
        now=now + timedelta(minutes=1),
    )

    async with factory() as uow:
        conversation = await uow.session.get(ConversationRecord, conversation_id)
        next_batch = await uow.session.scalar(
            select(ProcessingBatchRecord)
            .where(
                ProcessingBatchRecord.conversation_id == conversation_id,
                ProcessingBatchRecord.state == "OPEN",
            )
            .order_by(ProcessingBatchRecord.created_at.desc())
        )
        conversation_mode = conversation.mode if conversation is not None else None
    assert conversation_mode == ConversationMode.AI_ACTIVE.value
    assert next_batch is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ConversationMode.AI_ACTIVE, ConversationMode.AI_DRAFT_ONLY])
@pytest.mark.parametrize(
    "model_intent,model_text",
    [
        ("greeting", "سلام، خوش آمدید."),
        ("clarification", "حتماً، در خدمتم. بفرمایید چه سؤالی دارید تا دقیق راهنمایی‌تون کنم."),
        ("ordinary_question", "ساعت کاری ما ۹ تا ۱۷ است."),
    ],
)
async def test_ingestion_to_generated_reply_obeys_mode_and_sends_once(
    postgres_messaging, mode, model_intent, model_text
):
    from ad_ops.domains.ai_runtime.autonomy import AutonomousMessagingService
    from ad_ops.domains.ai_runtime.decision import INFORMATION_UNAVAILABLE
    from ad_ops.domains.ai_runtime.drafting import DraftDecisionService
    from ad_ops.domains.ai_runtime.generation import DraftGenerationService
    from ad_ops.domains.ai_runtime.persistence import (
        PromptActivationRecord,
        PromptVersionRecord,
        SqlAlchemyAutonomyUnitOfWork,
        SqlAlchemyDecisionTraceStore,
        SqlAlchemyDraftInputRepository,
        SqlAlchemyPromptRegistry,
    )
    from ad_ops.domains.ai_runtime.policy import IntentDelayPolicy
    from ad_ops.domains.ai_runtime.provider import ProviderCompletion, ProviderConfig, TokenUsage
    from ad_ops.domains.ai_runtime.service import ResponseEngine

    factory, account_id, organization_id, _ = postgres_messaging
    now = datetime.now(UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_synthetic_message(factory, account_id, update_id=9101, message_id=92, now=now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        conversation.mode = mode.value
        organization = await uow.session.get(OrganizationRecord, organization_id)
        organization.autonomous_messaging_enabled = True
        account = await uow.session.get(MessagingAccountRecord, account_id)
        account.autonomous_messaging_enabled = True
        account.autonomous_rollout_percentage = 100
        prompt_id = uuid.uuid4()
        uow.session.add(
            PromptVersionRecord(
                id=prompt_id,
                organization_id=organization_id,
                prompt_key="conversation.decision",
                version=1,
                instructions="Return safe JSON.",
                created_at=now,
            )
        )
        await uow.session.flush()
        uow.session.add(
            PromptActivationRecord(
                id=uuid.uuid4(),
                organization_id=organization_id,
                prompt_version_id=prompt_id,
                activated_at=now,
            )
        )
        await uow.commit()
    sender = AsyncMock()
    sender.send.return_value = 10001
    engine = ResponseEngine(
        factory, IntentDelayPolicy(), sender=sender, clock=lambda: now + timedelta(seconds=60)
    )
    response_ids = await engine.materialize_due_batches()
    provider = AsyncMock()
    provider.complete.return_value = ProviderCompletion(
        output_json=json.dumps(
            {
                "intent": model_intent,
                "confidence": 0.99,
                "extracted_requirements": {},
                "missing_fields": [],
                "next_action": "answer",
                "requested_tool": None,
                "requires_human": False,
                "risk_level": "low",
                "customer_message": model_text,
            }
        ),
        provider="ollama",
        model="qwen3.5:9b",
        config_version="test",
        usage=TokenUsage(input_tokens=10, output_tokens=10),
    )
    sessions = factory._session_factory
    generator = DraftGenerationService(
        SqlAlchemyDraftInputRepository(sessions),
        DraftDecisionService(
            provider,
            SqlAlchemyPromptRegistry(sessions),
            SqlAlchemyDecisionTraceStore(sessions),
            ProviderConfig(provider="ollama", model="qwen3.5:9b", config_version="test"),
        ),
        AutonomousMessagingService(lambda: SqlAlchemyAutonomyUnitOfWork(sessions)),
    )
    assert await generator.generate_awaiting() == response_ids
    assert await generator.generate_awaiting() == ()
    provider.complete.assert_awaited_once()
    # Advance past the persisted response delay.
    dispatcher = ResponseEngine(
        factory, IntentDelayPolicy(), sender=sender, clock=lambda: now + timedelta(seconds=120)
    )
    (response_id,) = response_ids
    result = await dispatcher.dispatch(response_id)
    if mode is ConversationMode.AI_ACTIVE:
        assert result.state == "SENT"
        sender.send.assert_awaited_once()
        assert sender.send.call_args.args[0].text == (
            INFORMATION_UNAVAILABLE if model_intent == "ordinary_question" else model_text
        )
    else:
        assert result.state == "SKIPPED"
        sender.send.assert_not_awaited()
    assert (await dispatcher.dispatch(response_id)).state == "SKIPPED"


@pytest.mark.asyncio
async def test_draft_context_contains_exactly_ten_prior_customer_messages(
    postgres_messaging,
) -> None:
    from ad_ops.domains.ai_runtime.generation import PendingDraft
    from ad_ops.domains.ai_runtime.persistence import SqlAlchemyDraftInputRepository
    from ad_ops.domains.ai_runtime.policy import IntentDelayPolicy
    from ad_ops.domains.ai_runtime.service import ResponseEngine

    factory, account_id, organization_id, _ = postgres_messaging
    now = datetime(2026, 1, 2, tzinfo=UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    for index in range(1, 13):
        await ingest_synthetic_message(
            factory,
            account_id,
            update_id=9200 + index,
            message_id=100 + index,
            now=now + timedelta(seconds=index),
        )

    engine = ResponseEngine(
        factory,
        IntentDelayPolicy(),
        clock=lambda: now + timedelta(seconds=90),
    )
    (response_id,) = await engine.materialize_due_batches()
    repository = SqlAlchemyDraftInputRepository(factory._session_factory)

    draft = await repository.load(PendingDraft(response_id, organization_id))

    assert draft is not None
    assert draft.customer_message == "message-112"
    assert draft.recent_messages == tuple(
        ("INBOUND", f"message-{message_id}") for message_id in range(102, 112)
    )
    assert all(text != draft.customer_message for _, text in draft.recent_messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", list(ConversationMode))
async def test_materialization_preserves_drafts_and_never_bypasses_send_policy(
    postgres_messaging, mode
) -> None:
    from ad_ops.domains.ai_runtime.policy import IntentDelayPolicy
    from ad_ops.domains.ai_runtime.service import ResponseEngine

    factory, account_id, _, _ = postgres_messaging
    now = datetime.now(UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_synthetic_message(factory, account_id, update_id=9001, message_id=91, now=now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        conversation.mode = mode.value
        await uow.commit()
    engine = ResponseEngine(factory, IntentDelayPolicy(), clock=lambda: now + timedelta(seconds=60))
    responses = await engine.materialize_due_batches()
    assert len(responses) == (
        1 if mode in {ConversationMode.AI_ACTIVE, ConversationMode.AI_DRAFT_ONLY} else 0
    )
    assert await engine.materialize_due_batches() == ()
    assert await engine.due_response_ids() == ()
    async with factory() as uow:
        if responses:
            response = await uow.session.get(PendingAiResponseRecord, responses[0])
            assert response.state == "AWAITING_POLICY"
            assert await uow.authorize_dispatch(response.id, now + timedelta(seconds=120)) is None
        else:
            batch = await uow.session.scalar(select(ProcessingBatchRecord))
            assert batch.state == "CANCELLED"


@pytest.mark.asyncio
async def test_burst_extends_one_durable_batch_but_stops_at_hard_deadline(
    postgres_messaging,
) -> None:
    original_factory, account_id, _, _ = postgres_messaging
    factory = SqlAlchemyConversationUnitOfWorkFactory(
        original_factory._session_factory,  # noqa: SLF001 - integration fixture wiring
        quiet_window_seconds=12,
        max_aggregation_seconds=45,
    )
    first = datetime(2026, 1, 2, tzinfo=UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", first)
    await ingest_synthetic_message(factory, account_id, update_id=2001, message_id=51, now=first)
    await ingest_synthetic_message(
        factory, account_id, update_id=2002, message_id=52, now=first + timedelta(seconds=10)
    )
    await ingest_synthetic_message(
        factory, account_id, update_id=2003, message_id=53, now=first + timedelta(seconds=44)
    )

    async with factory() as uow:
        batch = await uow.session.scalar(select(ProcessingBatchRecord))
        member_count = await uow.session.scalar(
            select(func.count()).select_from(ProcessingBatchMessageRecord)
        )
        assert batch is not None
        assert batch.ready_at == first + timedelta(seconds=45)
        assert batch.deadline_at == first + timedelta(seconds=45)
        assert member_count == 3
        assert await uow.due_batches(first + timedelta(seconds=44), 10) == ()
        # A restarted scheduler rediscovers the durable row from PostgreSQL.
        assert len(await uow.due_batches(first + timedelta(seconds=45), 10)) == 1


@pytest.mark.asyncio
async def test_takeover_atomically_cancels_pending_response(postgres_messaging) -> None:
    factory, account_id, organization_id, user_id = postgres_messaging
    now = datetime.now(UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_fixture(factory, account_id, "new_message.json", now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        message = await uow.session.scalar(
            select(MessageRecord).where(MessageRecord.current_revision > 0)
        )
        assert conversation is not None and message is not None
        original_version = conversation.version
        pending = PendingAiResponseRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            generated_for_version=conversation.version,
            source_message_id=message.id,
            source_message_revision=message.current_revision,
            text="draft",
            not_before=now,
            state="PENDING",
            created_at=now,
        )
        uow.session.add(pending)
        await uow.commit()
        pending_id, conversation_id = pending.id, conversation.id
    async with factory() as uow:
        result = await uow.transition_mode(
            organization_id,
            user_id,
            conversation_id,
            ConversationMode.HUMAN_ACTIVE,
            "corr",
            "CONVERSATION_TAKEN_OVER",
            True,
        )
        await uow.commit()
    assert result.version == original_version + 1
    assert result.cancelled_ai_responses == 1
    async with factory() as uow:
        decision = await uow.authorize_ai_send(pending_id)
        assignment = await uow.session.scalar(
            select(ConversationAssignmentRecord).where(
                ConversationAssignmentRecord.released_at.is_(None)
            )
        )
        batch = await uow.session.scalar(select(ProcessingBatchRecord))
        assert not decision.allowed
        assert decision.failure_code == "AI_RESPONSE_NOT_PENDING"
        assert assignment is not None and assignment.user_id == user_id
        assert batch is not None and batch.state == "CANCELLED"


@pytest.mark.asyncio
async def test_returning_to_ai_active_requeues_latest_mode_cancelled_inbound(
    postgres_messaging,
) -> None:
    factory, account_id, organization_id, user_id = postgres_messaging
    now = datetime.now(UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_fixture(factory, account_id, "new_message.json", now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        message = await uow.session.scalar(
            select(MessageRecord).where(MessageRecord.current_revision > 0)
        )
        assert conversation is not None and message is not None
        pending = PendingAiResponseRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            generated_for_version=conversation.version,
            source_message_id=message.id,
            source_message_revision=message.current_revision,
            text="draft",
            not_before=now,
            state="PENDING",
            created_at=now,
        )
        uow.session.add(pending)
        await uow.commit()
        conversation_id = conversation.id

    async with factory() as uow:
        await uow.transition_mode(
            organization_id,
            user_id,
            conversation_id,
            ConversationMode.AI_DRAFT_ONLY,
            "corr-draft",
            "CONVERSATION_MODE_CHANGED",
            False,
        )
        await uow.commit()

    async with factory() as uow:
        result = await uow.transition_mode(
            organization_id,
            user_id,
            conversation_id,
            ConversationMode.AI_ACTIVE,
            "corr-active",
            "CONVERSATION_MODE_CHANGED",
            False,
        )
        await uow.commit()

    async with factory() as uow:
        recovered = await uow.session.scalar(
            select(PendingAiResponseRecord).where(PendingAiResponseRecord.id == pending.id)
        )
        batch = await uow.session.scalar(
            select(ProcessingBatchRecord).where(ProcessingBatchRecord.state == "OPEN")
        )
        assert recovered is not None and recovered.state == "CANCELLED"
        assert batch is not None
        assert batch.conversation_id == conversation_id
        assert batch.conversation_version == result.version
        assert batch.ready_at >= now


@pytest.mark.asyncio
async def test_releasing_human_control_requeues_unhandled_inbound_message(
    postgres_messaging,
) -> None:
    """An explicit release recovers inbound work that was never queued for AI."""
    factory, account_id, organization_id, user_id = postgres_messaging
    now = datetime.now(UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_fixture(factory, account_id, "new_message.json", now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        assert conversation is not None
        conversation_id = conversation.id
        await uow.transition_mode(
            organization_id,
            user_id,
            conversation_id,
            ConversationMode.HUMAN_ACTIVE,
            "corr-takeover",
            "CONVERSATION_TAKEN_OVER",
            True,
        )
        await uow.commit()

    # This inbound event is retained while a human owns the thread, but it is
    # intentionally not scheduled until an authorized release occurs.
    await ingest_synthetic_message(
        factory,
        account_id,
        update_id=1002,
        message_id=45,
        now=now + timedelta(seconds=1),
    )

    async with factory() as uow:
        open_batch = await uow.session.scalar(
            select(ProcessingBatchRecord).where(ProcessingBatchRecord.state == "OPEN")
        )
        assert open_batch is None

    async with factory() as uow:
        result = await uow.transition_mode(
            organization_id,
            user_id,
            conversation_id,
            ConversationMode.AI_ACTIVE,
            "corr-release",
            "CONVERSATION_RELEASED",
            False,
        )
        await uow.commit()

    async with factory() as uow:
        batch = await uow.session.scalar(
            select(ProcessingBatchRecord).where(ProcessingBatchRecord.state == "OPEN")
        )
        assert batch is not None
        assert batch.conversation_id == conversation_id
        assert batch.conversation_version == result.version
        assert batch.ready_at >= now


@pytest.mark.asyncio
async def test_newer_message_revision_makes_pending_response_stale(postgres_messaging) -> None:
    factory, account_id, organization_id, _ = postgres_messaging
    now = datetime.now(UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_fixture(factory, account_id, "new_message.json", now)
    async with factory() as uow:
        conversation = await uow.session.scalar(select(ConversationRecord))
        message = await uow.session.scalar(select(MessageRecord))
        assert conversation is not None and message is not None
        pending = PendingAiResponseRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            generated_for_version=conversation.version,
            source_message_id=message.id,
            source_message_revision=message.current_revision,
            text="draft",
            not_before=now,
            state="PENDING",
            created_at=now,
        )
        uow.session.add(pending)
        await uow.commit()
        pending_id = pending.id
    await ingest_fixture(factory, account_id, "edited_message.json", now + timedelta(seconds=1))
    async with factory() as uow:
        decision = await uow.authorize_ai_send(pending_id)
        await uow.commit()
    assert not decision.allowed
    assert decision.failure_code == "AI_RESPONSE_STALE"


@pytest.mark.asyncio
async def test_internal_notes_require_explicit_model_context_opt_in(postgres_messaging) -> None:
    factory, account_id, organization_id, user_id = postgres_messaging
    now = datetime.now(UTC)
    await ingest_fixture(factory, account_id, "business_connection.json", now)
    await ingest_fixture(factory, account_id, "new_message.json", now)
    async with factory() as uow:
        conversation_id = await uow.session.scalar(select(ConversationRecord.id))
        assert conversation_id is not None
        await uow.add_note(organization_id, user_id, conversation_id, "private", False, "corr")
        await uow.add_note(organization_id, user_id, conversation_id, "approved", True, "corr")
        await uow.commit()
    async with factory() as uow:
        notes = await uow.model_context_notes(organization_id, conversation_id)
        all_notes = (await uow.session.scalars(select(InternalNoteRecord))).all()
    assert notes == ("approved",)
    assert len(all_notes) == 2


@pytest.mark.asyncio
async def test_inbox_authorization_is_backend_enforced(postgres_messaging) -> None:
    factory, _, organization_id, _ = postgres_messaging
    async with factory() as uow:
        with pytest.raises(ApplicationError) as caught:
            await uow.list_conversations(
                organization_id,
                uuid.uuid4(),
                assignment="all",
                mode=None,
                limit=10,
                cursor=None,
            )
    assert caught.value.code == "PERMISSION_DENIED"
