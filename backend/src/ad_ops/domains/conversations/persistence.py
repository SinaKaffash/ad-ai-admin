# mypy: disable-error-code="no-untyped-def,no-untyped-call,no-any-return,assignment"
import logging
import uuid
from datetime import UTC, datetime
from typing import Self

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    exists,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from ad_ops.domains.ai_runtime.aggregation import aggregation_deadline, next_ready_at
from ad_ops.domains.ai_runtime.entities import (
    BatchWork,
    DelayContext,
    DispatchWork,
    IntentCategory,
    ScheduledResponse,
)
from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.persistence import MessagingAccountRecord
from ad_ops.domains.conversations.entities import (
    AiDraftView,
    AiSendDecision,
    AssignmentView,
    ConnectionChanged,
    ConversationDetail,
    ConversationMode,
    ConversationPage,
    ConversationSummary,
    CustomerView,
    IngestResult,
    MessageChanged,
    MessagesDeleted,
    MessageView,
    NormalizedUpdate,
    NoteView,
    OutboundContext,
    PreparedReply,
    RawEventMetadata,
    SalesStateView,
    TransitionResult,
)
from ad_ops.domains.conversations.service import (
    reply_eligibility_failure,
    validate_mode_transition,
)
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
    UserRecord,
)
from ad_ops.infrastructure.database import Base, SessionFactory
from ad_ops.shared.errors import ApplicationError, permission_denied

logger = logging.getLogger(__name__)


class BusinessConnectionRecord(Base):
    __tablename__ = "telegram_business_connections"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("account_id", "external_connection_id"),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("state IN ('ACTIVE', 'PENDING', 'REVOKED')", name="ck_tg_connection_state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    external_connection_id: Mapped[str] = mapped_column(String(256), nullable=False)
    business_user_id: Mapped[int | None] = mapped_column(BigInteger)
    user_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    can_reply: Mapped[bool] = mapped_column(nullable=False, default=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CustomerRecord(Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("id", "account_id", "organization_id"),
        UniqueConstraint("account_id", "external_user_id"),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    external_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConversationRecord(Base):
    __tablename__ = "messaging_conversations"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("account_id", "connection_id", "external_chat_id"),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["connection_id", "organization_id"],
            ["telegram_business_connections.id", "telegram_business_connections.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("state IN ('ACTIVE', 'CLOSED')", name="ck_conversations_state"),
        CheckConstraint(
            "mode IN ('AI_ACTIVE', 'AI_DRAFT_ONLY', 'HUMAN_ACTIVE', 'PAUSED', 'CLOSED')",
            name="ck_conversations_mode",
        ),
        ForeignKeyConstraint(
            ["customer_id", "account_id", "organization_id"],
            ["customers.id", "customers.account_id", "customers.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    external_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_type: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="AI_DRAFT_ONLY")
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    latest_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def _initial_conversation_mode(account: MessagingAccountRecord) -> str:
    """Use autonomous mode only after the account owner has explicitly enabled a rollout."""

    if account.autonomous_messaging_enabled and account.autonomous_rollout_percentage > 0:
        return ConversationMode.AI_ACTIVE.value
    return ConversationMode.AI_DRAFT_ONLY.value


class ConversationAssignmentRecord(Base):
    __tablename__ = "conversation_assignments"
    __table_args__ = (
        Index(
            "uq_conversation_assignment_active",
            "conversation_id",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConversationReadRecord(Base):
    __tablename__ = "conversation_reads"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InternalNoteRecord(Base):
    __tablename__ = "conversation_internal_notes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    author_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    allow_in_model_context: Mapped[bool] = mapped_column(nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PendingAiResponseRecord(Base):
    __tablename__ = "pending_ai_responses"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_pending_response_id_org"),
        CheckConstraint(
            "state IN ('AWAITING_POLICY', 'DRAFT_ONLY', 'HUMAN_REVIEW', 'PENDING', "
            "'SENDING', 'SENT', 'CANCELLED', 'STALE', 'FAILED')",
            name="ck_pending_ai_response_state",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_message_id", "conversation_id", "organization_id"],
            ["messages.id", "messages.conversation_id", "messages.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["batch_id", "organization_id"],
            [
                "conversation_processing_batches.id",
                "conversation_processing_batches.organization_id",
            ],
            ondelete="RESTRICT",
        ),
        Index("ix_pending_ai_responses_due", "state", "not_before"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    generated_for_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_message_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    not_before: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), unique=True)
    intent_category: Mapped[str] = mapped_column(String(32), nullable=False, default="GENERAL")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sending_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_reason: Mapped[str | None] = mapped_column(String(80))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    autonomy_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "ai_autonomy_decisions.id",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
    )


class MessageRecord(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint(
            "id", "conversation_id", "organization_id", name="uq_message_conversation_organization"
        ),
        UniqueConstraint(
            "platform",
            "account_id",
            "conversation_id",
            "external_message_id",
            name="uq_external_message",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "direction IN ('INBOUND', 'OUTBOUND', 'UNKNOWN')", name="ck_messages_direction"
        ),
        CheckConstraint("platform = 'TELEGRAM_BUSINESS'", name="ck_messages_platform"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    external_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="TELEGRAM_BUSINESS")
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    external_sender_id: Mapped[int | None] = mapped_column(BigInteger)
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MessageRevisionRecord(Base):
    __tablename__ = "message_revisions"
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="RESTRICT"), primary_key=True
    )
    revision_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    text: Mapped[str | None] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    media_file_id: Mapped[str | None] = mapped_column(String(512))
    external_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WebhookEventRecord(Base):
    __tablename__ = "telegram_webhook_events"
    __table_args__ = (
        UniqueConstraint("account_id", "update_id", name="uq_tg_account_update"),
        Index("ix_tg_events_received", "organization_id", "received_at"),
        CheckConstraint("status IN ('PROCESSED', 'DUPLICATE')", name="ck_tg_events_status"),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    update_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    external_connection_id: Mapped[str | None] = mapped_column(String(256))
    external_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    external_message_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False, default=list)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_size: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OutboundAttemptRecord(Base):
    __tablename__ = "outbound_message_attempts"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint(
            "state IN ('PENDING', 'SENT', 'FAILED', 'UNKNOWN', 'ESCALATED')",
            name="ck_outbound_attempt_state",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    external_message_id: Mapped[int | None] = mapped_column(BigInteger)
    failure_code: Mapped[str | None] = mapped_column(String(80))
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProcessingBatchRecord(Base):
    __tablename__ = "conversation_processing_batches"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        CheckConstraint(
            "state IN ('OPEN', 'PROCESSING', 'COMPLETED', 'CANCELLED')",
            name="ck_processing_batch_state",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        Index(
            "uq_processing_batch_open_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("state = 'OPEN'"),
        ),
        Index("ix_processing_batches_due", "state", "ready_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    first_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ready_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    conversation_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProcessingBatchMessageRecord(Base):
    __tablename__ = "conversation_processing_batch_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["batch_id"], ["conversation_processing_batches.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="RESTRICT"),
        UniqueConstraint("batch_id", "message_id"),
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    message_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ResponseDeliveryFailureRecord(Base):
    __tablename__ = "response_delivery_failures"
    __table_args__ = (
        ForeignKeyConstraint(
            ["response_id", "organization_id"],
            ["pending_ai_responses.id", "pending_ai_responses.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_response_failures_response", "response_id", "failed_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    response_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    error_code: Mapped[str] = mapped_column(String(80), nullable=False)
    terminal: Mapped[bool] = mapped_column(nullable=False)
    failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SqlAlchemyConversationUnitOfWork:
    def __init__(
        self,
        session_factory: SessionFactory,
        quiet_window_seconds: int = 12,
        max_aggregation_seconds: int = 45,
        response_max_attempts: int = 3,
    ) -> None:
        self._factory = session_factory
        self._quiet_window = quiet_window_seconds
        self._max_aggregation = max_aggregation_seconds
        self._response_max_attempts = response_max_attempts
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._factory()
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._session is not None:
            if self._session.in_transaction():
                await self._session.rollback()
            await self._session.close()
            self._session = None

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("Unit of work has not been entered")
        return self._session

    async def commit(self) -> None:
        await self.session.commit()

    async def webhook_secret_digest(self, account_id: uuid.UUID) -> str | None:
        return await self.session.scalar(
            select(MessagingAccountRecord.webhook_secret_digest).where(
                MessagingAccountRecord.id == account_id,
                MessagingAccountRecord.state == "ACTIVE",
            )
        )

    async def ingest(
        self, account_id: uuid.UUID, update: NormalizedUpdate, metadata: RawEventMetadata
    ) -> IngestResult:
        account = await self.session.scalar(
            select(MessagingAccountRecord).where(
                MessagingAccountRecord.id == account_id,
                MessagingAccountRecord.state == "ACTIVE",
            )
        )
        if account is None:
            raise ApplicationError("MESSAGING_ACCOUNT_DISABLED", "The account is disabled.", 409)
        event_id = uuid.uuid4()
        external_connection_id = update.event.external_connection_id
        external_chat_id: int | None = None
        external_message_ids: list[int] = []
        if isinstance(update.event, MessageChanged):
            external_chat_id = update.event.external_chat_id
            external_message_ids = [update.event.external_message_id]
        elif isinstance(update.event, MessagesDeleted):
            external_chat_id = update.event.external_chat_id
            external_message_ids = list(update.event.external_message_ids)
        inserted = await self.session.scalar(
            insert(WebhookEventRecord)
            .values(
                id=event_id,
                organization_id=account.organization_id,
                account_id=account.id,
                update_id=update.update_id,
                event_type=update.kind.value,
                external_connection_id=external_connection_id,
                external_chat_id=external_chat_id,
                external_message_ids=external_message_ids,
                payload_sha256=metadata.payload_sha256,
                payload_size=metadata.payload_size,
                status="PROCESSED",
                received_at=metadata.received_at,
            )
            .on_conflict_do_nothing(index_elements=["account_id", "update_id"])
            .returning(WebhookEventRecord.id)
        )
        if inserted is None:
            existing = await self.session.scalar(
                select(WebhookEventRecord).where(
                    WebhookEventRecord.account_id == account_id,
                    WebhookEventRecord.update_id == update.update_id,
                )
            )
            assert existing is not None
            if existing.payload_sha256 != metadata.payload_sha256:
                raise ApplicationError(
                    "TELEGRAM_WEBHOOK_REPLAY_CONFLICT",
                    "The webhook update identifier conflicts with a prior payload.",
                    409,
                )
            return IngestResult(existing.id, True, update.kind)
        event = update.event
        external_connection_id = event.external_connection_id
        await self.session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtext(str(account.id)), func.hashtext(external_connection_id)
                )
            )
        )
        if isinstance(event, ConnectionChanged):
            await self._connection(account, event, metadata.received_at)
        elif isinstance(event, MessageChanged):
            await self._message(account, event, metadata.received_at)
        elif isinstance(event, MessagesDeleted):
            await self._deletions(account, event, metadata.received_at)
        return IngestResult(inserted, False, update.kind)

    async def _connection(self, account, event: ConnectionChanged, now: datetime) -> None:
        row = await self.session.scalar(
            select(BusinessConnectionRecord)
            .where(
                BusinessConnectionRecord.account_id == account.id,
                BusinessConnectionRecord.external_connection_id == event.external_connection_id,
            )
            .with_for_update()
        )
        if row is None:
            row = BusinessConnectionRecord(
                organization_id=account.organization_id,
                account_id=account.id,
                external_connection_id=event.external_connection_id,
                last_event_at=now,
                updated_at=now,
            )
            self.session.add(row)
        row.business_user_id = event.business_user_id
        row.user_chat_id = event.user_chat_id
        row.can_reply = event.can_reply
        row.state = "ACTIVE" if event.is_enabled else "REVOKED"
        row.connected_at = event.connected_at
        row.last_event_at = now
        row.updated_at = now
        await self.session.flush()
        conversations = select(ConversationRecord.id).where(
            ConversationRecord.connection_id == row.id
        )
        unresolved = (
            await self.session.scalars(
                select(MessageRecord).where(
                    MessageRecord.conversation_id.in_(conversations),
                    MessageRecord.direction == "UNKNOWN",
                )
            )
        ).all()
        for message in unresolved:
            if message.external_sender_id is None:
                continue
            message.direction = (
                "OUTBOUND" if message.external_sender_id == event.business_user_id else "INBOUND"
            )
            if message.direction == "INBOUND":
                conversation = await self.session.get(ConversationRecord, message.conversation_id)
                assert conversation is not None
                customer = await self.session.scalar(
                    select(CustomerRecord).where(
                        CustomerRecord.account_id == account.id,
                        CustomerRecord.external_user_id == message.external_sender_id,
                    )
                )
                if customer is None:
                    customer = CustomerRecord(
                        organization_id=account.organization_id,
                        account_id=account.id,
                        external_user_id=message.external_sender_id,
                        created_at=now,
                        updated_at=now,
                    )
                    self.session.add(customer)
                    await self.session.flush()
                conversation.customer_id = customer.id
                conversation.latest_inbound_at = max(
                    filter(None, (conversation.latest_inbound_at, message.created_at))
                )

    async def _get_connection(self, account, external_id: str, now: datetime):
        row = await self.session.scalar(
            select(BusinessConnectionRecord)
            .where(
                BusinessConnectionRecord.account_id == account.id,
                BusinessConnectionRecord.external_connection_id == external_id,
            )
            .with_for_update()
        )
        if row is None:
            row = BusinessConnectionRecord(
                organization_id=account.organization_id,
                account_id=account.id,
                external_connection_id=external_id,
                state="PENDING",
                can_reply=False,
                last_event_at=now,
                updated_at=now,
            )
            self.session.add(row)
            await self.session.flush()
            # Keep the conversational state durable from the first event.  The
            # import remains local because ai_runtime persistence already owns
            # response records that reference this conversation module.
            from ad_ops.domains.ai_runtime.persistence import ConversationSalesStateRecord
            from ad_ops.domains.ai_runtime.sales_state import initial_sales_state_values

            self.session.add(
                ConversationSalesStateRecord(
                    organization_id=account.organization_id,
                    conversation_id=row.id,
                    created_at=now,
                    updated_at=now,
                    **initial_sales_state_values(),
                )
            )
        row.last_event_at = now
        row.updated_at = now
        return row

    async def _get_customer(self, account, event: MessageChanged, now: datetime):
        if event.external_sender_id is None:
            return None
        row = await self.session.scalar(
            select(CustomerRecord)
            .where(
                CustomerRecord.account_id == account.id,
                CustomerRecord.external_user_id == event.external_sender_id,
            )
            .with_for_update()
        )
        if row is None:
            row = CustomerRecord(
                organization_id=account.organization_id,
                account_id=account.id,
                external_user_id=event.external_sender_id,
                display_name=event.sender_display_name,
                created_at=now,
                updated_at=now,
            )
            self.session.add(row)
            await self.session.flush()
        elif event.sender_display_name:
            row.display_name = event.sender_display_name
            row.updated_at = now
        return row

    async def _get_conversation(self, account, connection, chat_id, chat_type, now, customer=None):
        row = await self.session.scalar(
            select(ConversationRecord)
            .where(
                ConversationRecord.account_id == account.id,
                ConversationRecord.connection_id == connection.id,
                ConversationRecord.external_chat_id == chat_id,
            )
            .with_for_update()
        )
        if row is None:
            row = ConversationRecord(
                organization_id=account.organization_id,
                account_id=account.id,
                connection_id=connection.id,
                customer_id=customer.id if customer is not None else None,
                external_chat_id=chat_id,
                chat_type=chat_type,
                state="ACTIVE",
                mode=_initial_conversation_mode(account),
                version=1,
                updated_at=now,
            )
            self.session.add(row)
            await self.session.flush()
        elif customer is not None:
            row.customer_id = customer.id
        row.updated_at = now
        return row

    async def _message(self, account, event: MessageChanged, now: datetime) -> None:
        connection = await self._get_connection(account, event.external_connection_id, now)
        is_inbound = (
            not event.sent_by_business_bot
            and event.external_sender_id is not None
            and connection.business_user_id is not None
            and event.external_sender_id != connection.business_user_id
        )
        customer = await self._get_customer(account, event, now) if is_inbound else None
        conversation = await self._get_conversation(
            account, connection, event.external_chat_id, event.chat_type, now, customer
        )
        row = await self.session.scalar(
            select(MessageRecord)
            .where(
                MessageRecord.account_id == account.id,
                MessageRecord.conversation_id == conversation.id,
                MessageRecord.external_message_id == event.external_message_id,
            )
            .with_for_update()
        )
        if row is None:
            if event.sent_by_business_bot:
                direction = "OUTBOUND"
            elif connection.business_user_id is None or event.external_sender_id is None:
                direction = "UNKNOWN"
            elif event.external_sender_id == connection.business_user_id:
                direction = "OUTBOUND"
            else:
                direction = "INBOUND"
            row = MessageRecord(
                organization_id=account.organization_id,
                account_id=account.id,
                conversation_id=conversation.id,
                external_message_id=event.external_message_id,
                direction=direction,
                external_sender_id=event.external_sender_id,
                current_revision=0,
                created_at=event.occurred_at,
            )
            self.session.add(row)
            await self.session.flush()
        elif row.direction == "UNKNOWN":
            if event.sent_by_business_bot or (
                event.external_sender_id is not None
                and event.external_sender_id == connection.business_user_id
            ):
                row.direction = "OUTBOUND"
            elif connection.business_user_id is not None and event.external_sender_id is not None:
                row.direction = "INBOUND"
            row.external_sender_id = event.external_sender_id
        row.current_revision += 1
        self.session.add(
            MessageRevisionRecord(
                message_id=row.id,
                revision_number=row.current_revision,
                text=event.text,
                content_type=event.content_type,
                media_file_id=event.media_file_id,
                external_date=event.occurred_at,
                recorded_at=now,
            )
        )
        if row.direction == "INBOUND":
            conversation.latest_inbound_at = max(
                filter(None, (conversation.latest_inbound_at, event.occurred_at))
            )
        conversation.version += 1
        # Do not create work that cannot be processed.  A human-controlled,
        # paused, or closed conversation must still retain inbound history,
        # but it is outside the AI response pipeline.  Previously these rows
        # were queued and later cancelled by the scheduler, which made a
        # deliberate human takeover indistinguishable from a stuck AI reply.
        if row.direction == "INBOUND" and conversation.mode in {
            ConversationMode.AI_ACTIVE.value,
            ConversationMode.AI_DRAFT_ONLY.value,
        }:
            await self._aggregate_inbound(conversation, row, now)
        elif row.direction == "INBOUND":
            # This log deliberately excludes customer text and external IDs.
            # Operators need an explicit explanation for the absence of an
            # LLM trace after a valid webhook, especially after a delivery
            # failure has transferred the conversation to human control.
            logger.info(
                "Inbound message not scheduled for AI processing",
                extra={
                    "fields": {
                        "conversation_id": str(conversation.id),
                        "conversation_mode": conversation.mode,
                        "llm_requested": False,
                        "resolution": (
                            "Release the conversation to AI_ACTIVE or AI_DRAFT_ONLY "
                            "through the authorized inbox workflow."
                        ),
                    }
                },
            )

    async def _aggregate_inbound(self, conversation, message, now: datetime) -> None:
        """Extend one durable open batch, capped from its first received event."""
        batch = await self.session.scalar(
            select(ProcessingBatchRecord)
            .where(
                ProcessingBatchRecord.conversation_id == conversation.id,
                ProcessingBatchRecord.state == "OPEN",
            )
            .with_for_update()
        )
        if batch is None:
            deadline = aggregation_deadline(now, self._max_aggregation)
            batch = ProcessingBatchRecord(
                organization_id=conversation.organization_id,
                conversation_id=conversation.id,
                state="OPEN",
                first_received_at=now,
                last_received_at=now,
                ready_at=next_ready_at(now, self._quiet_window, deadline),
                deadline_at=deadline,
                conversation_version=conversation.version,
                created_at=now,
            )
            self.session.add(batch)
            await self.session.flush()
        else:
            batch.last_received_at = now
            batch.ready_at = next_ready_at(now, self._quiet_window, batch.deadline_at)
            batch.conversation_version = conversation.version
        await self.session.execute(
            insert(ProcessingBatchMessageRecord)
            .values(
                batch_id=batch.id,
                message_id=message.id,
                message_revision=message.current_revision,
                added_at=now,
            )
            .on_conflict_do_update(
                index_elements=["batch_id", "message_id"],
                set_={"message_revision": message.current_revision, "added_at": now},
            )
        )
        # Any draft based on an older revision is obsolete immediately; dispatch also
        # repeats this check under row locks immediately before the external call.
        obsolete = (
            await self.session.scalars(
                select(PendingAiResponseRecord)
                .where(
                    PendingAiResponseRecord.source_message_id == message.id,
                    PendingAiResponseRecord.source_message_revision < message.current_revision,
                    PendingAiResponseRecord.state.in_(("PENDING", "SENDING")),
                )
                .with_for_update()
            )
        ).all()
        for response in obsolete:
            response.state = "STALE"
            response.cancelled_at = now
            response.cancellation_reason = "AI_RESPONSE_STALE"

    async def _deletions(self, account, event: MessagesDeleted, now: datetime) -> None:
        connection = await self._get_connection(account, event.external_connection_id, now)
        conversation = await self._get_conversation(
            account, connection, event.external_chat_id, event.chat_type, now
        )
        for external_id in event.external_message_ids:
            row = await self.session.scalar(
                select(MessageRecord)
                .where(
                    MessageRecord.account_id == account.id,
                    MessageRecord.conversation_id == conversation.id,
                    MessageRecord.external_message_id == external_id,
                )
                .with_for_update()
            )
            if row is None:
                row = MessageRecord(
                    organization_id=account.organization_id,
                    account_id=account.id,
                    conversation_id=conversation.id,
                    external_message_id=external_id,
                    direction="UNKNOWN",
                    external_sender_id=None,
                    current_revision=0,
                    created_at=now,
                )
                self.session.add(row)
            if row.deleted_at is None:
                row.deleted_at = now
        conversation.version += 1

    async def prepare_reply(
        self,
        organization_id,
        user_id,
        conversation_id,
        text,
        idempotency_key,
        request_hash,
        correlation_id,
    ) -> PreparedReply:
        if not await self._has_permission(organization_id, user_id):
            raise permission_denied()
        await self.session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtext(str(organization_id)), func.hashtext(idempotency_key)
                )
            )
        )
        existing = await self.session.scalar(
            select(OutboundAttemptRecord)
            .where(
                OutboundAttemptRecord.organization_id == organization_id,
                OutboundAttemptRecord.idempotency_key == idempotency_key,
            )
            .with_for_update()
        )
        if existing is not None:
            if existing.request_hash != request_hash:
                raise ApplicationError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "The idempotency key was used for another request.",
                    409,
                )
            if existing.state == "SENT":
                return PreparedReply(existing.id, None, existing.external_message_id)
            if existing.state == "ESCALATED":
                return PreparedReply(existing.id, None, failure_code=existing.failure_code)
            raise ApplicationError(
                "REPLY_ATTEMPT_NOT_RETRYABLE",
                "This reply attempt cannot be retried automatically.",
                409,
            )
        result = await self.session.execute(
            select(ConversationRecord, BusinessConnectionRecord, MessagingAccountRecord)
            .join(
                BusinessConnectionRecord,
                BusinessConnectionRecord.id == ConversationRecord.connection_id,
            )
            .join(
                MessagingAccountRecord, MessagingAccountRecord.id == ConversationRecord.account_id
            )
            .where(
                ConversationRecord.id == conversation_id,
                ConversationRecord.organization_id == organization_id,
            )
        )
        row = result.one_or_none()
        if row is None:
            raise ApplicationError("CONVERSATION_NOT_FOUND", "The conversation was not found.", 404)
        conversation, connection, account = row
        context = OutboundContext(
            organization_id,
            account.id,
            conversation.id,
            conversation.external_chat_id,
            conversation.chat_type,
            connection.external_connection_id,
            account.bot_token_secret_ref,
            conversation.latest_inbound_at,
            account.state == "ACTIVE",
            connection.state == "ACTIVE",
            connection.can_reply,
        )
        failure = (
            "CONVERSATION_NOT_HUMAN_CONTROLLED"
            if conversation.mode != ConversationMode.HUMAN_ACTIVE.value
            else reply_eligibility_failure(context, datetime.now(UTC))
        )
        attempt = OutboundAttemptRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            text=text,
            state="ESCALATED" if failure else "PENDING",
            failure_code=failure,
            correlation_id=correlation_id,
            created_at=datetime.now(UTC),
            completed_at=datetime.now(UTC) if failure else None,
        )
        self.session.add(attempt)
        await self.session.flush()
        self.session.add(
            AuditEventRecord(
                organization_id=organization_id,
                actor_user_id=user_id,
                event_type="CONVERSATION_REPLY_REQUESTED",
                outcome="FAILURE" if failure else "SUCCESS",
                target_type="conversation",
                target_id=conversation.id,
                correlation_id=correlation_id,
                details={"failure_code": failure} if failure else {},
            )
        )
        if failure:
            return PreparedReply(attempt.id, None, failure_code=failure)
        return PreparedReply(attempt.id, context)

    async def mark_sent(self, attempt_id: uuid.UUID, external_message_id: int) -> None:
        attempt = await self._attempt(attempt_id)
        if attempt.state == "SENT":
            return
        if attempt.state != "PENDING":
            raise ApplicationError("INVALID_REPLY_TRANSITION", "The reply state is invalid.", 409)
        attempt.state = "SENT"
        attempt.external_message_id = external_message_id
        attempt.completed_at = datetime.now(UTC)
        conversation = await self.session.get(ConversationRecord, attempt.conversation_id)
        assert conversation is not None
        conversation.version += 1
        conversation.updated_at = attempt.completed_at
        message = MessageRecord(
            organization_id=attempt.organization_id,
            account_id=conversation.account_id,
            conversation_id=conversation.id,
            external_message_id=external_message_id,
            direction="OUTBOUND",
            external_sender_id=None,
            current_revision=1,
            created_at=attempt.completed_at,
        )
        self.session.add(message)
        await self.session.flush()
        self.session.add(
            MessageRevisionRecord(
                message_id=message.id,
                revision_number=1,
                text=attempt.text,
                content_type="TEXT",
                external_date=attempt.completed_at,
                recorded_at=attempt.completed_at,
            )
        )

    async def mark_failed(self, attempt_id: uuid.UUID, code: str, *, ambiguous: bool) -> None:
        attempt = await self._attempt(attempt_id)
        if attempt.state != "PENDING":
            return
        attempt.state = "UNKNOWN" if ambiguous else "FAILED"
        attempt.failure_code = code
        attempt.completed_at = datetime.now(UTC)

    async def list_conversations(
        self,
        organization_id,
        user_id,
        *,
        assignment,
        mode,
        limit,
        cursor,
    ) -> ConversationPage:
        await self._require_permission(organization_id, user_id, Permission.CONVERSATION_READ)
        active_assignment = select(ConversationAssignmentRecord).where(
            ConversationAssignmentRecord.conversation_id == ConversationRecord.id,
            ConversationAssignmentRecord.released_at.is_(None),
        )
        query = select(ConversationRecord).where(
            ConversationRecord.organization_id == organization_id
        )
        if assignment == "mine":
            query = query.where(
                exists(active_assignment.where(ConversationAssignmentRecord.user_id == user_id))
            )
        elif assignment == "unassigned":
            query = query.where(~exists(active_assignment))
        elif assignment != "all":
            raise ApplicationError(
                "INVALID_ASSIGNMENT_FILTER", "The assignment filter is invalid.", 422
            )
        if mode is not None:
            query = query.where(ConversationRecord.mode == mode.value)
        if cursor is not None:
            cursor_row = await self.session.scalar(
                select(ConversationRecord).where(
                    ConversationRecord.id == cursor,
                    ConversationRecord.organization_id == organization_id,
                )
            )
            if cursor_row is None:
                raise ApplicationError("INVALID_CURSOR", "The pagination cursor is invalid.", 422)
            query = query.where(
                (ConversationRecord.updated_at < cursor_row.updated_at)
                | (
                    (ConversationRecord.updated_at == cursor_row.updated_at)
                    & (ConversationRecord.id < cursor_row.id)
                )
            )
        rows = (
            await self.session.scalars(
                query.order_by(
                    ConversationRecord.updated_at.desc(), ConversationRecord.id.desc()
                ).limit(limit + 1)
            )
        ).all()
        page_rows = rows[:limit]
        items = tuple([await self._summary(row, user_id) for row in page_rows])
        next_cursor = page_rows[-1].id if len(rows) > limit else None
        self._audit(
            organization_id,
            user_id,
            "CONVERSATION_INBOX_VIEWED",
            None,
            None,
            {"assignment": assignment, "result_count": len(items)},
        )
        return ConversationPage(items, next_cursor)

    async def conversation_detail(
        self,
        organization_id,
        user_id,
        conversation_id,
        *,
        limit,
        cursor,
        correlation_id,
    ) -> ConversationDetail:
        await self._require_permission(organization_id, user_id, Permission.CONVERSATION_READ)
        conversation = await self._conversation(organization_id, conversation_id)
        query = select(MessageRecord).where(MessageRecord.conversation_id == conversation.id)
        if cursor is not None:
            cursor_row = await self.session.scalar(
                select(MessageRecord).where(
                    MessageRecord.id == cursor,
                    MessageRecord.conversation_id == conversation.id,
                    MessageRecord.organization_id == organization_id,
                )
            )
            if cursor_row is None:
                raise ApplicationError("INVALID_CURSOR", "The pagination cursor is invalid.", 422)
            query = query.where(
                (MessageRecord.created_at < cursor_row.created_at)
                | (
                    (MessageRecord.created_at == cursor_row.created_at)
                    & (MessageRecord.id < cursor_row.id)
                )
            )
        rows = (
            await self.session.scalars(
                query.order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc()).limit(
                    limit + 1
                )
            )
        ).all()
        page_rows = rows[:limit]
        messages = tuple([await self._message_view(row) for row in page_rows])
        notes = (
            await self.session.scalars(
                select(InternalNoteRecord)
                .where(InternalNoteRecord.conversation_id == conversation.id)
                .order_by(InternalNoteRecord.created_at.desc())
            )
        ).all()
        # Import lazily: ai_runtime persistence depends on this module for the
        # response records, while the inbox only needs these immutable trace
        # identifiers when an authorized user opens a conversation.
        from ad_ops.domains.ai_runtime.persistence import (
            AutonomyDecisionRecord,
            ConversationSalesStateRecord,
            DecisionTraceRecord,
        )
        sales_state = await self.session.scalar(
            select(ConversationSalesStateRecord).where(
                ConversationSalesStateRecord.organization_id == organization_id,
                ConversationSalesStateRecord.conversation_id == conversation.id,
            )
        )

        ai_drafts = (
            await self.session.execute(
                select(
                    PendingAiResponseRecord,
                    DecisionTraceRecord.provider,
                    DecisionTraceRecord.model,
                    DecisionTraceRecord.response_category,
                    DecisionTraceRecord.safe_error_code,
                    AutonomyDecisionRecord.reason_codes,
                    AutonomyDecisionRecord.evidence_references,
                )
                .outerjoin(
                    AutonomyDecisionRecord,
                    AutonomyDecisionRecord.response_id == PendingAiResponseRecord.id,
                )
                .outerjoin(
                    DecisionTraceRecord,
                    DecisionTraceRecord.id == AutonomyDecisionRecord.decision_run_id,
                )
                .where(
                    PendingAiResponseRecord.conversation_id == conversation.id,
                    PendingAiResponseRecord.autonomy_decision_id.is_not(None),
                )
                .order_by(PendingAiResponseRecord.created_at.desc())
                .limit(20)
            )
        ).all()
        self._audit(
            organization_id,
            user_id,
            "SENSITIVE_CONVERSATION_VIEWED",
            "conversation",
            conversation.id,
            {},
            correlation_id,
        )
        return ConversationDetail(
            await self._summary(conversation, user_id),
            messages,
            tuple(self._note_view(note) for note in notes),
            tuple(
                AiDraftView(
                    item.id,
                    item.text,
                    item.state,
                    item.created_at,
                    provider,
                    model,
                    response_category,
                    safe_error_code,
                    item.intent_category,
                    tuple(reason_codes or ()),
                    tuple(evidence_references or ()),
                )
                for (
                    item,
                    provider,
                    model,
                    response_category,
                    safe_error_code,
                    reason_codes,
                    evidence_references,
                ) in ai_drafts
            ),
            SalesStateView(
                phase=sales_state.phase if sales_state else "social_opening",
                customer_has_business_intent=(
                    sales_state.customer_has_business_intent if sales_state else False
                ),
                sales_stage=sales_state.sales_stage if sales_state else "SOCIAL_OPENING",
                intent=sales_state.intent if sales_state else None,
                requirements=(sales_state.requirements if sales_state else {}),
                state=(sales_state.state if sales_state else {}),
                version=sales_state.version if sales_state else 1,
            ),
            page_rows[-1].id if len(rows) > limit else None,
        )

    async def customer(self, organization_id, user_id, customer_id, correlation_id) -> CustomerView:
        await self._require_permission(organization_id, user_id, Permission.CONVERSATION_READ)
        row = await self.session.scalar(
            select(CustomerRecord).where(
                CustomerRecord.id == customer_id,
                CustomerRecord.organization_id == organization_id,
            )
        )
        if row is None:
            raise ApplicationError("CUSTOMER_NOT_FOUND", "The customer was not found.", 404)
        self._audit(
            organization_id,
            user_id,
            "SENSITIVE_CUSTOMER_VIEWED",
            "customer",
            row.id,
            {},
            correlation_id,
        )
        return self._customer_view(row)

    async def assign(
        self,
        organization_id,
        actor_user_id,
        conversation_id,
        assignee_user_id,
        correlation_id,
    ) -> ConversationSummary:
        await self._require_permission(
            organization_id, actor_user_id, Permission.CONVERSATION_MANAGE
        )
        conversation = await self._conversation(organization_id, conversation_id, lock=True)
        if assignee_user_id is not None:
            membership = await self.session.scalar(
                select(
                    exists().where(
                        RoleAssignmentRecord.organization_id == organization_id,
                        RoleAssignmentRecord.user_id == assignee_user_id,
                        RoleAssignmentRecord.revoked_at.is_(None),
                    )
                )
            )
            active_user = await self.session.scalar(
                select(UserRecord.id).where(
                    UserRecord.id == assignee_user_id, UserRecord.disabled_at.is_(None)
                )
            )
            if not membership or active_user is None:
                raise ApplicationError(
                    "ASSIGNEE_NOT_AVAILABLE",
                    "The assignee is not available in this organization.",
                    422,
                )
        now = datetime.now(UTC)
        active = await self.session.scalar(
            select(ConversationAssignmentRecord)
            .where(
                ConversationAssignmentRecord.conversation_id == conversation.id,
                ConversationAssignmentRecord.released_at.is_(None),
            )
            .with_for_update()
        )
        if active is not None and active.user_id == assignee_user_id:
            return await self._summary(conversation, actor_user_id)
        if active is not None:
            active.released_at = now
        if assignee_user_id is not None:
            self.session.add(
                ConversationAssignmentRecord(
                    organization_id=organization_id,
                    conversation_id=conversation.id,
                    user_id=assignee_user_id,
                    assigned_by_user_id=actor_user_id,
                    assigned_at=now,
                )
            )
        conversation.updated_at = now
        self._audit(
            organization_id,
            actor_user_id,
            "CONVERSATION_ASSIGNED" if assignee_user_id else "CONVERSATION_UNASSIGNED",
            "conversation",
            conversation.id,
            {"assignee_user_id": str(assignee_user_id) if assignee_user_id else None},
            correlation_id,
        )
        await self.session.flush()
        return await self._summary(conversation, actor_user_id)

    async def mark_read(self, organization_id, user_id, conversation_id) -> None:
        await self._require_permission(organization_id, user_id, Permission.CONVERSATION_READ)
        await self._conversation(organization_id, conversation_id)
        await self.session.execute(
            insert(ConversationReadRecord)
            .values(
                organization_id=organization_id,
                conversation_id=conversation_id,
                user_id=user_id,
                read_at=datetime.now(UTC),
            )
            .on_conflict_do_update(
                index_elements=["organization_id", "conversation_id", "user_id"],
                set_={"read_at": datetime.now(UTC)},
            )
        )

    async def add_note(
        self,
        organization_id,
        user_id,
        conversation_id,
        body,
        allow_in_model_context,
        correlation_id,
    ) -> NoteView:
        await self._require_permission(organization_id, user_id, Permission.CONVERSATION_MANAGE)
        conversation = await self._conversation(organization_id, conversation_id, lock=True)
        now = datetime.now(UTC)
        row = InternalNoteRecord(
            organization_id=organization_id,
            conversation_id=conversation.id,
            author_user_id=user_id,
            body=body,
            allow_in_model_context=allow_in_model_context,
            created_at=now,
        )
        self.session.add(row)
        conversation.updated_at = now
        self._audit(
            organization_id,
            user_id,
            "CONVERSATION_INTERNAL_NOTE_ADDED",
            "conversation",
            conversation.id,
            {"allow_in_model_context": allow_in_model_context},
            correlation_id,
        )
        await self.session.flush()
        return self._note_view(row)

    async def transition_mode(
        self,
        organization_id,
        user_id,
        conversation_id,
        target,
        correlation_id,
        event_type,
        assign_to_actor,
    ) -> TransitionResult:
        await self._require_permission(organization_id, user_id, Permission.CONVERSATION_MANAGE)
        conversation = await self._conversation(organization_id, conversation_id, lock=True)
        current = ConversationMode(conversation.mode)
        if event_type == "CONVERSATION_MODE_CHANGED" and target is ConversationMode.HUMAN_ACTIVE:
            raise ApplicationError(
                "CONVERSATION_TAKEOVER_REQUIRED",
                "Human control must be acquired through takeover.",
                409,
            )
        if (
            event_type == "CONVERSATION_MODE_CHANGED"
            and current is ConversationMode.HUMAN_ACTIVE
            and target in {ConversationMode.AI_ACTIVE, ConversationMode.AI_DRAFT_ONLY}
        ):
            raise ApplicationError(
                "CONVERSATION_RELEASE_REQUIRED",
                "Human control must be released through the release action.",
                409,
            )
        if event_type == "CONVERSATION_RELEASED" and current is not ConversationMode.HUMAN_ACTIVE:
            raise ApplicationError(
                "CONVERSATION_NOT_HUMAN_CONTROLLED",
                "Only a human-controlled conversation can be released.",
                409,
            )
        validate_mode_transition(current, target)
        now = datetime.now(UTC)
        cancelled = 0
        requeued = 0
        if current != target:
            conversation.mode = target.value
            conversation.state = "CLOSED" if target is ConversationMode.CLOSED else "ACTIVE"
            conversation.version += 1
            conversation.updated_at = now
            if target is not ConversationMode.AI_ACTIVE:
                pending = (
                    await self.session.scalars(
                        select(PendingAiResponseRecord)
                        .where(
                            PendingAiResponseRecord.conversation_id == conversation.id,
                            PendingAiResponseRecord.state.in_(
                                ("AWAITING_POLICY", "PENDING", "SENDING")
                            ),
                        )
                        .with_for_update()
                    )
                ).all()
                for response in pending:
                    response.state = "CANCELLED"
                    response.cancelled_at = now
                    response.cancellation_reason = "CONVERSATION_MODE_CHANGED"
                cancelled = len(pending)
                open_batches = (
                    await self.session.scalars(
                        select(ProcessingBatchRecord)
                        .where(
                            ProcessingBatchRecord.conversation_id == conversation.id,
                            ProcessingBatchRecord.state == "OPEN",
                        )
                        .with_for_update()
                    )
                ).all()
                for batch in open_batches:
                    batch.state = "CANCELLED"
                    batch.completed_at = now
            elif await self._requeue_cancelled_inbound_after_ai_reactivation(conversation, now):
                # A deliberate return to AI_ACTIVE must not silently lose the
                # customer's latest turn merely because an operator briefly
                # entered draft-only or human control.  The response is
                # regenerated against the new conversation version; we never
                # revive the stale text or bypass the normal send policy.
                requeued = 1
        if assign_to_actor:
            active = await self.session.scalar(
                select(ConversationAssignmentRecord)
                .where(
                    ConversationAssignmentRecord.conversation_id == conversation.id,
                    ConversationAssignmentRecord.released_at.is_(None),
                )
                .with_for_update()
            )
            if active is None or active.user_id != user_id:
                if active is not None:
                    active.released_at = now
                self.session.add(
                    ConversationAssignmentRecord(
                        organization_id=organization_id,
                        conversation_id=conversation.id,
                        user_id=user_id,
                        assigned_by_user_id=user_id,
                        assigned_at=now,
                    )
                )
        elif event_type == "CONVERSATION_RELEASED":
            active = await self.session.scalar(
                select(ConversationAssignmentRecord)
                .where(
                    ConversationAssignmentRecord.conversation_id == conversation.id,
                    ConversationAssignmentRecord.released_at.is_(None),
                )
                .with_for_update()
            )
            if active is not None:
                active.released_at = now
        self._audit(
            organization_id,
            user_id,
            event_type,
            "conversation",
            conversation.id,
            {
                "from": current.value,
                "to": target.value,
                "cancelled": cancelled,
                "requeued_cancelled_inbound": requeued,
            },
            correlation_id,
        )
        await self.session.flush()
        return TransitionResult(conversation.id, target, conversation.version, cancelled)

    async def _requeue_cancelled_inbound_after_ai_reactivation(
        self, conversation: ConversationRecord, now: datetime
    ) -> bool:
        """Rebuild the latest unhandled inbound turn on an explicit AI release.

        Mode changes invalidate response text by design.  This recovery path
        also covers messages received while the thread was human-controlled:
        those messages were persisted but deliberately were not queued. A later
        outbound message means a person has handled the customer turn, so it
        must not be reintroduced to the AI queue.
        """

        response = await self.session.scalar(
            select(PendingAiResponseRecord)
            .where(
                PendingAiResponseRecord.conversation_id == conversation.id,
                PendingAiResponseRecord.state == "CANCELLED",
                PendingAiResponseRecord.cancellation_reason == "CONVERSATION_MODE_CHANGED",
            )
            .order_by(PendingAiResponseRecord.cancelled_at.desc())
            .with_for_update()
            .limit(1)
        )
        if response is not None:
            message = await self.session.scalar(
                select(MessageRecord)
                .where(
                    MessageRecord.id == response.source_message_id,
                    MessageRecord.conversation_id == conversation.id,
                    MessageRecord.direction == "INBOUND",
                    MessageRecord.deleted_at.is_(None),
                    MessageRecord.current_revision == response.source_message_revision,
                )
                .with_for_update()
            )
        else:
            message = await self.session.scalar(
                select(MessageRecord)
                .where(
                    MessageRecord.conversation_id == conversation.id,
                    MessageRecord.direction == "INBOUND",
                    MessageRecord.deleted_at.is_(None),
                )
                .order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc())
                .with_for_update()
                .limit(1)
            )
        if message is None:
            return False
        handled_by_human = await self.session.scalar(
            select(
                exists().where(
                    MessageRecord.conversation_id == conversation.id,
                    MessageRecord.direction == "OUTBOUND",
                    MessageRecord.created_at > message.created_at,
                )
            )
        )
        if handled_by_human:
            return False
        await self._aggregate_inbound(conversation, message, now)
        return True

    async def authorize_ai_send(self, response_id) -> AiSendDecision:
        now = datetime.now(UTC)
        response = await self.session.scalar(
            select(PendingAiResponseRecord)
            .where(PendingAiResponseRecord.id == response_id)
            .with_for_update()
        )
        if response is None:
            raise ApplicationError(
                "AI_RESPONSE_NOT_FOUND", "The pending response was not found.", 404
            )
        if response.state != "PENDING":
            return AiSendDecision(
                response.id,
                False,
                "AI_RESPONSE_STALE" if response.state == "STALE" else "AI_RESPONSE_NOT_PENDING",
            )
        conversation = await self._conversation(
            response.organization_id, response.conversation_id, lock=True
        )
        source = await self.session.scalar(
            select(MessageRecord)
            .where(MessageRecord.id == response.source_message_id)
            .with_for_update()
        )
        failure = None
        if conversation.mode not in {
            ConversationMode.AI_ACTIVE.value,
            ConversationMode.AI_DRAFT_ONLY.value,
        }:
            failure = "AI_CONTROL_LOST"
        elif conversation.version != response.generated_for_version:
            failure = "AI_RESPONSE_STALE"
        elif source is None or source.deleted_at is not None:
            failure = "AI_SOURCE_MESSAGE_UNAVAILABLE"
        elif source.current_revision != response.source_message_revision:
            failure = "AI_SOURCE_REVISION_CHANGED"
        elif response.not_before > now:
            return AiSendDecision(response.id, False, "AI_RESPONSE_NOT_DUE")
        if failure is not None:
            response.state = "STALE"
            response.cancelled_at = now
            return AiSendDecision(response.id, False, failure)
        response.state = "SENDING"
        response.sending_started_at = now
        return AiSendDecision(response.id, True, None)

    async def due_batches(self, now: datetime, limit: int) -> tuple[BatchWork, ...]:
        rows = (
            await self.session.scalars(
                select(ProcessingBatchRecord)
                .where(
                    ProcessingBatchRecord.state == "OPEN",
                    ProcessingBatchRecord.ready_at <= now,
                )
                .order_by(ProcessingBatchRecord.ready_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        return tuple(BatchWork(row.id, row.organization_id, row.conversation_id) for row in rows)

    async def batch_delay_context(self, batch_id: uuid.UUID) -> DelayContext:
        from ad_ops.domains.organizations.persistence import OrganizationRecord

        row = await self.session.execute(
            select(ProcessingBatchRecord, OrganizationRecord.timezone)
            .join(
                OrganizationRecord, OrganizationRecord.id == ProcessingBatchRecord.organization_id
            )
            .where(ProcessingBatchRecord.id == batch_id)
        )
        result = row.one()
        batch, timezone = result
        count = await self.session.scalar(
            select(func.count())
            .select_from(ProcessingBatchMessageRecord)
            .where(ProcessingBatchMessageRecord.batch_id == batch.id)
        )
        return DelayContext(IntentCategory.GENERAL, timezone, None, int(count or 0), 0)

    async def schedule_placeholder(
        self, batch_id: uuid.UUID, now: datetime, not_before: datetime
    ) -> ScheduledResponse | None:
        batch = await self.session.scalar(
            select(ProcessingBatchRecord)
            .where(ProcessingBatchRecord.id == batch_id)
            .with_for_update()
        )
        if batch is None or batch.state != "OPEN" or batch.ready_at > now:
            return None
        conversation = await self.session.scalar(
            select(ConversationRecord)
            .where(ConversationRecord.id == batch.conversation_id)
            .with_for_update()
        )
        latest = await self.session.execute(
            select(MessageRecord, ProcessingBatchMessageRecord.message_revision)
            .join(
                ProcessingBatchMessageRecord,
                ProcessingBatchMessageRecord.message_id == MessageRecord.id,
            )
            .where(ProcessingBatchMessageRecord.batch_id == batch.id)
            .order_by(ProcessingBatchMessageRecord.added_at.desc())
            .limit(1)
        )
        item = latest.one_or_none()
        if conversation is None or item is None:
            batch.state = "CANCELLED"
            batch.completed_at = now
            return None
        message, revision = item
        if conversation.mode not in {
            ConversationMode.AI_ACTIVE.value,
            ConversationMode.AI_DRAFT_ONLY.value,
        }:
            batch.state = "CANCELLED"
            batch.completed_at = now
            return None
        response = PendingAiResponseRecord(
            organization_id=batch.organization_id,
            conversation_id=batch.conversation_id,
            generated_for_version=conversation.version,
            source_message_id=message.id,
            source_message_revision=revision,
            text="پیام شما دریافت شد؛ به‌زودی پاسخ می‌دهیم.",
            not_before=not_before,
            state="AWAITING_POLICY",
            created_at=now,
            batch_id=batch.id,
            intent_category=IntentCategory.GENERAL.value,
            attempt_count=0,
            max_attempts=self._response_max_attempts,
            next_attempt_at=not_before,
        )
        self.session.add(response)
        batch.state = "COMPLETED"
        batch.completed_at = now
        await self.session.flush()
        return ScheduledResponse(response.id, response.not_before)

    async def due_responses(self, now: datetime, limit: int) -> tuple[uuid.UUID, ...]:
        rows = await self.session.scalars(
            select(PendingAiResponseRecord.id)
            .where(
                PendingAiResponseRecord.state == "PENDING",
                PendingAiResponseRecord.not_before <= now,
                PendingAiResponseRecord.next_attempt_at <= now,
            )
            .order_by(PendingAiResponseRecord.next_attempt_at)
            .limit(limit)
        )
        return tuple(rows.all())

    async def authorize_dispatch(
        self, response_id: uuid.UUID, now: datetime
    ) -> DispatchWork | None:
        from ad_ops.domains.ai_runtime.persistence import AutonomyDecisionRecord
        from ad_ops.domains.organizations.persistence import OrganizationRecord

        response = await self.session.scalar(
            select(PendingAiResponseRecord)
            .where(PendingAiResponseRecord.id == response_id)
            .with_for_update()
        )
        if response is None or response.state != "PENDING":
            return None
        result = await self.session.execute(
            select(
                ConversationRecord,
                MessageRecord,
                BusinessConnectionRecord,
                MessagingAccountRecord,
                OrganizationRecord,
                AutonomyDecisionRecord,
            )
            .select_from(ConversationRecord)
            .join(
                MessageRecord,
                (MessageRecord.id == response.source_message_id)
                & (MessageRecord.conversation_id == ConversationRecord.id)
                & (MessageRecord.organization_id == response.organization_id),
            )
            .join(
                BusinessConnectionRecord,
                BusinessConnectionRecord.id == ConversationRecord.connection_id,
            )
            .join(
                MessagingAccountRecord, MessagingAccountRecord.id == ConversationRecord.account_id
            )
            .join(OrganizationRecord, OrganizationRecord.id == ConversationRecord.organization_id)
            .outerjoin(
                AutonomyDecisionRecord,
                (AutonomyDecisionRecord.id == response.autonomy_decision_id)
                & (AutonomyDecisionRecord.response_id == response.id)
                & (AutonomyDecisionRecord.organization_id == response.organization_id),
            )
            .where(
                ConversationRecord.id == response.conversation_id,
                ConversationRecord.organization_id == response.organization_id,
            )
            # The autonomy decision is optional for a handoff acknowledgement.
            # PostgreSQL cannot lock the nullable side of this outer join, so
            # explicitly lock every required dispatch dependency instead.
            # The response row was locked above in this same transaction.
            .with_for_update(
                of=(
                    ConversationRecord,
                    MessageRecord,
                    BusinessConnectionRecord,
                    MessagingAccountRecord,
                    OrganizationRecord,
                )
            )
        )
        joined = result.one_or_none()
        reason = None
        if joined is None:
            reason = "AI_SOURCE_MESSAGE_UNAVAILABLE"
        else:
            conversation, source, connection, account, organization, autonomy = joined
            handoff_ack = response.intent_category == "HANDOFF_ACK"
            if response.cancelled_at is not None:
                reason = "AI_RESPONSE_CANCELLED"
            elif response.not_before > now or (
                response.next_attempt_at and response.next_attempt_at > now
            ):
                return None
            elif handoff_ack and conversation.mode != ConversationMode.HUMAN_ACTIVE.value:
                reason = "HANDOFF_CONTROL_LOST"
            elif not handoff_ack and conversation.mode != ConversationMode.AI_ACTIVE.value:
                reason = "AI_CONTROL_LOST"
            elif not handoff_ack and not organization.autonomous_messaging_enabled:
                reason = "ORGANIZATION_AUTONOMY_DISABLED"
            elif not handoff_ack and not account.autonomous_messaging_enabled:
                reason = "ACCOUNT_AUTONOMY_DISABLED"
            elif not handoff_ack and (autonomy is None or autonomy.disposition != "auto_send"):
                reason = "AUTONOMY_POLICY_NOT_ALLOWED"
            elif not handoff_ack and conversation.version != response.generated_for_version:
                reason = "AI_RESPONSE_STALE"
            elif source.deleted_at is not None:
                reason = "AI_SOURCE_MESSAGE_UNAVAILABLE"
            elif source.current_revision != response.source_message_revision:
                reason = "AI_SOURCE_REVISION_CHANGED"
            elif not handoff_ack and not await self._published_sources_current(
                response.organization_id, account.id, autonomy.evidence_references, now
            ):
                reason = "AI_PUBLISHED_SOURCE_CHANGED"
                await self._aggregate_inbound(conversation, source, now)
            else:
                context = OutboundContext(
                    response.organization_id,
                    account.id,
                    conversation.id,
                    conversation.external_chat_id,
                    conversation.chat_type,
                    connection.external_connection_id,
                    account.bot_token_secret_ref,
                    conversation.latest_inbound_at,
                    account.state == "ACTIVE",
                    connection.state == "ACTIVE",
                    connection.can_reply,
                )
                reason = reply_eligibility_failure(context, now)
        if reason is not None:
            response.state = "STALE"
            response.cancelled_at = now
            response.cancellation_reason = reason
            self.session.add(
                AuditEventRecord(
                    organization_id=response.organization_id,
                    actor_user_id=None,
                    event_type="AI_AUTONOMOUS_DISPATCH_BLOCKED",
                    outcome="DENIED",
                    target_type="pending_ai_response",
                    target_id=response.id,
                    details={"reason_code": reason},
                    occurred_at=now,
                )
            )
            return None
        response.state = "SENDING"
        response.attempt_count += 1
        response.sending_started_at = now
        assert account.bot_token_secret_ref is not None
        return DispatchWork(
            response.id,
            response.organization_id,
            response.conversation_id,
            response.text,
            account.bot_token_secret_ref,
            connection.external_connection_id,
            conversation.external_chat_id,
            response.attempt_count,
        )

    async def _published_sources_current(self, organization_id, account_id, references, now):
        from ad_ops.domains.ai_runtime.knowledge import source_versions_current

        return await source_versions_current(
            self.session, organization_id, account_id, references, now
        )

    async def complete_dispatch(
        self, response_id: uuid.UUID, external_message_id: int, now: datetime
    ) -> None:
        response = await self.session.scalar(
            select(PendingAiResponseRecord)
            .where(PendingAiResponseRecord.id == response_id)
            .with_for_update()
        )
        if response is None or response.state == "SENT":
            return
        if response.state != "SENDING":
            raise ApplicationError(
                "INVALID_RESPONSE_TRANSITION", "The response state is invalid.", 409
            )
        response.state = "SENT"
        response.sent_at = now
        self.session.add(
            AuditEventRecord(
                organization_id=response.organization_id,
                actor_user_id=None,
                event_type=(
                    "CONVERSATION_HANDOFF_ACK_SENT"
                    if response.intent_category == "HANDOFF_ACK"
                    else "AI_AUTONOMOUS_MESSAGE_SENT"
                ),
                outcome="SUCCESS",
                target_type="pending_ai_response",
                target_id=response.id,
                details={"autonomy_decision_id": str(response.autonomy_decision_id)},
                occurred_at=now,
            )
        )
        conversation = await self.session.scalar(
            select(ConversationRecord)
            .where(ConversationRecord.id == response.conversation_id)
            .with_for_update()
        )
        assert conversation is not None
        conversation.version += 1
        conversation.updated_at = now
        message = MessageRecord(
            organization_id=response.organization_id,
            account_id=conversation.account_id,
            conversation_id=conversation.id,
            external_message_id=external_message_id,
            direction="OUTBOUND",
            external_sender_id=None,
            current_revision=1,
            created_at=now,
        )
        self.session.add(message)
        await self.session.flush()
        self.session.add(
            MessageRevisionRecord(
                message_id=message.id,
                revision_number=1,
                text=response.text,
                content_type="TEXT",
                external_date=now,
                recorded_at=now,
            )
        )

    async def fail_dispatch(
        self, response_id: uuid.UUID, code: str, now: datetime, *, retry_at: datetime | None
    ) -> str:
        response = await self.session.scalar(
            select(PendingAiResponseRecord)
            .where(PendingAiResponseRecord.id == response_id)
            .with_for_update()
        )
        if response is None or response.state != "SENDING":
            return response.state if response is not None else "MISSING"
        terminal = retry_at is None or response.attempt_count >= response.max_attempts
        response.state = "FAILED" if terminal else "PENDING"
        response.last_error_code = code
        response.next_attempt_at = None if terminal else retry_at
        self.session.add(
            ResponseDeliveryFailureRecord(
                organization_id=response.organization_id,
                response_id=response.id,
                attempt_number=response.attempt_count,
                error_code=code,
                terminal=terminal,
                failed_at=now,
            )
        )
        if terminal:
            self.session.add(
                AuditEventRecord(
                    organization_id=response.organization_id,
                    actor_user_id=None,
                    event_type="AI_RESPONSE_DELIVERY_EXHAUSTED",
                    outcome="FAILURE",
                    target_type="conversation",
                    target_id=response.conversation_id,
                    details={"error_code": code, "response_id": str(response.id)},
                )
            )
        return response.state

    async def recover_stuck_dispatches(
        self, now: datetime, stale_before: datetime, limit: int
    ) -> tuple[uuid.UUID, ...]:
        responses = (
            await self.session.scalars(
                select(PendingAiResponseRecord)
                .where(
                    PendingAiResponseRecord.state == "SENDING",
                    PendingAiResponseRecord.sending_started_at <= stale_before,
                )
                .order_by(PendingAiResponseRecord.sending_started_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        recovered: list[uuid.UUID] = []
        for response in responses:
            response.state = "FAILED"
            response.last_error_code = "DELIVERY_WORKER_LOST"
            response.next_attempt_at = None
            self.session.add(
                ResponseDeliveryFailureRecord(
                    organization_id=response.organization_id,
                    response_id=response.id,
                    attempt_number=response.attempt_count,
                    error_code="DELIVERY_WORKER_LOST",
                    terminal=True,
                    failed_at=now,
                )
            )
            self.session.add(
                AuditEventRecord(
                    organization_id=response.organization_id,
                    actor_user_id=None,
                    event_type="AI_RESPONSE_DELIVERY_EXHAUSTED",
                    outcome="FAILURE",
                    target_type="conversation",
                    target_id=response.conversation_id,
                    details={
                        "error_code": "DELIVERY_WORKER_LOST",
                        "response_id": str(response.id),
                    },
                    occurred_at=now,
                )
            )
            recovered.append(response.id)
        attempts = (
            await self.session.scalars(
                select(OutboundAttemptRecord)
                .where(
                    OutboundAttemptRecord.state == "PENDING",
                    OutboundAttemptRecord.created_at <= stale_before,
                )
                .order_by(OutboundAttemptRecord.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for attempt in attempts:
            attempt.state = "UNKNOWN"
            attempt.failure_code = "DELIVERY_WORKER_LOST"
            attempt.completed_at = now
            self.session.add(
                AuditEventRecord(
                    organization_id=attempt.organization_id,
                    actor_user_id=None,
                    event_type="CONVERSATION_REPLY_OUTCOME_UNKNOWN",
                    outcome="FAILURE",
                    target_type="outbound_message_attempt",
                    target_id=attempt.id,
                    correlation_id=attempt.correlation_id,
                    details={"error_code": "DELIVERY_WORKER_LOST"},
                    occurred_at=now,
                )
            )
        return tuple(recovered)

    async def recover_confirmed_unavailable_deliveries(
        self,
        now: datetime,
        *,
        failed_before: datetime,
        failed_after: datetime,
        max_attempts: int,
        limit: int,
    ) -> tuple[uuid.UUID, ...]:
        """Requeue bounded Telegram failures that never opened a connection."""
        terminal_failure = (
            select(ResponseDeliveryFailureRecord.id)
            .where(
                ResponseDeliveryFailureRecord.response_id == PendingAiResponseRecord.id,
                ResponseDeliveryFailureRecord.error_code == "TELEGRAM_API_UNAVAILABLE",
                ResponseDeliveryFailureRecord.terminal.is_(True),
                ResponseDeliveryFailureRecord.failed_at <= failed_before,
                ResponseDeliveryFailureRecord.failed_at >= failed_after,
            )
            .exists()
        )
        responses = (
            await self.session.scalars(
                select(PendingAiResponseRecord)
                .where(
                    PendingAiResponseRecord.state == "FAILED",
                    PendingAiResponseRecord.last_error_code == "TELEGRAM_API_UNAVAILABLE",
                    PendingAiResponseRecord.attempt_count < max_attempts,
                    terminal_failure,
                )
                .order_by(PendingAiResponseRecord.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        recovered: list[uuid.UUID] = []
        for response in responses:
            response.state = "PENDING"
            response.max_attempts = max_attempts
            response.next_attempt_at = now
            response.last_error_code = None
            self.session.add(
                AuditEventRecord(
                    organization_id=response.organization_id,
                    actor_user_id=None,
                    event_type="AI_RESPONSE_DELIVERY_RECOVERED",
                    outcome="SUCCESS",
                    target_type="pending_ai_response",
                    target_id=response.id,
                    details={"previous_error_code": "TELEGRAM_API_UNAVAILABLE"},
                    occurred_at=now,
                )
            )
            recovered.append(response.id)
        return tuple(recovered)

    async def model_context_notes(self, organization_id, conversation_id) -> tuple[str, ...]:
        rows = await self.session.scalars(
            select(InternalNoteRecord.body).where(
                InternalNoteRecord.organization_id == organization_id,
                InternalNoteRecord.conversation_id == conversation_id,
                InternalNoteRecord.allow_in_model_context.is_(True),
            )
        )
        return tuple(rows.all())

    async def _conversation(self, organization_id, conversation_id, lock=False):
        query = select(ConversationRecord).where(
            ConversationRecord.id == conversation_id,
            ConversationRecord.organization_id == organization_id,
        )
        if lock:
            query = query.with_for_update()
        row = await self.session.scalar(query)
        if row is None:
            raise ApplicationError("CONVERSATION_NOT_FOUND", "The conversation was not found.", 404)
        return row

    async def _summary(self, conversation, user_id) -> ConversationSummary:
        customer = (
            await self.session.get(CustomerRecord, conversation.customer_id)
            if conversation.customer_id
            else None
        )
        assignment_row = (
            await self.session.execute(
                select(ConversationAssignmentRecord, UserRecord)
                .join(UserRecord, UserRecord.id == ConversationAssignmentRecord.user_id)
                .where(
                    ConversationAssignmentRecord.conversation_id == conversation.id,
                    ConversationAssignmentRecord.released_at.is_(None),
                )
            )
        ).one_or_none()
        receipt = await self.session.scalar(
            select(ConversationReadRecord.read_at).where(
                ConversationReadRecord.organization_id == conversation.organization_id,
                ConversationReadRecord.conversation_id == conversation.id,
                ConversationReadRecord.user_id == user_id,
            )
        )
        latest_inbound_change = await self.session.scalar(
            select(func.max(MessageRevisionRecord.recorded_at))
            .join(MessageRecord, MessageRecord.id == MessageRevisionRecord.message_id)
            .where(
                MessageRecord.conversation_id == conversation.id,
                MessageRecord.direction == "INBOUND",
            )
        )
        latest_message = await self.session.scalar(
            select(MessageRecord)
            .where(MessageRecord.conversation_id == conversation.id)
            .order_by(MessageRecord.created_at.desc(), MessageRecord.id.desc())
            .limit(1)
        )
        preview = None
        if latest_message is not None and latest_message.deleted_at is None:
            preview = await self.session.scalar(
                select(MessageRevisionRecord.text).where(
                    MessageRevisionRecord.message_id == latest_message.id,
                    MessageRevisionRecord.revision_number == latest_message.current_revision,
                )
            )
            if preview is not None:
                preview = preview[:160]
        assignment_view = None
        if assignment_row is not None:
            assignment, user = assignment_row
            assignment_view = AssignmentView(assignment.user_id, user.display_name)
        return ConversationSummary(
            conversation.id,
            self._customer_view(customer) if customer else None,
            ConversationMode(conversation.mode),
            conversation.version,
            assignment_view,
            latest_inbound_change is not None
            and (receipt is None or latest_inbound_change > receipt),
            preview,
            conversation.updated_at,
        )

    async def _message_view(self, row) -> MessageView:
        revision = await self.session.scalar(
            select(MessageRevisionRecord).where(
                MessageRevisionRecord.message_id == row.id,
                MessageRevisionRecord.revision_number == row.current_revision,
            )
        )
        return MessageView(
            row.id,
            row.direction,
            row.current_revision,
            revision.text if revision else None,
            revision.content_type if revision else "DELETED",
            revision.external_date if revision else row.created_at,
            row.deleted_at,
        )

    def _customer_view(self, row) -> CustomerView:
        return CustomerView(row.id, row.display_name, row.external_user_id)

    def _note_view(self, row) -> NoteView:
        return NoteView(
            row.id, row.author_user_id, row.body, row.allow_in_model_context, row.created_at
        )

    async def _require_permission(self, organization_id, user_id, permission) -> None:
        if not await self._has_permission(organization_id, user_id, permission):
            raise permission_denied()

    def _audit(
        self,
        organization_id,
        user_id,
        event_type,
        target_type,
        target_id,
        details,
        correlation_id=None,
    ) -> None:
        self.session.add(
            AuditEventRecord(
                organization_id=organization_id,
                actor_user_id=user_id,
                event_type=event_type,
                outcome="SUCCESS",
                target_type=target_type,
                target_id=target_id,
                correlation_id=correlation_id,
                details=details,
            )
        )

    async def _attempt(self, attempt_id):
        row = await self.session.scalar(
            select(OutboundAttemptRecord)
            .where(OutboundAttemptRecord.id == attempt_id)
            .with_for_update()
        )
        if row is None:
            raise ApplicationError(
                "REPLY_ATTEMPT_NOT_FOUND", "The reply attempt was not found.", 404
            )
        return row

    async def _has_permission(
        self, organization_id, user_id, permission=Permission.CONVERSATION_MANAGE
    ) -> bool:
        return bool(
            await self.session.scalar(
                select(
                    exists(
                        select(RoleAssignmentRecord.id)
                        .join(
                            RolePermissionRecord,
                            RolePermissionRecord.role_id == RoleAssignmentRecord.role_id,
                        )
                        .join(
                            PermissionRecord,
                            PermissionRecord.id == RolePermissionRecord.permission_id,
                        )
                        .where(
                            RoleAssignmentRecord.organization_id == organization_id,
                            RoleAssignmentRecord.user_id == user_id,
                            RoleAssignmentRecord.revoked_at.is_(None),
                            PermissionRecord.code == permission.value,
                        )
                    )
                )
            )
        )


class SqlAlchemyConversationUnitOfWorkFactory:
    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        quiet_window_seconds: int = 12,
        max_aggregation_seconds: int = 45,
        response_max_attempts: int = 3,
    ) -> None:
        self._session_factory = session_factory
        self._quiet_window_seconds = quiet_window_seconds
        self._max_aggregation_seconds = max_aggregation_seconds
        self._response_max_attempts = response_max_attempts

    def __call__(self) -> SqlAlchemyConversationUnitOfWork:
        return SqlAlchemyConversationUnitOfWork(
            self._session_factory,
            self._quiet_window_seconds,
            self._max_aggregation_seconds,
            self._response_max_attempts,
        )
