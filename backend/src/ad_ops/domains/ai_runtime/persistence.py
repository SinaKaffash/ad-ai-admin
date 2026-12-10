"""PostgreSQL adapters for immutable prompts and safe decision traces."""

# mypy: disable-error-code="no-untyped-def,no-untyped-call,assignment"
import hashlib
import uuid
from datetime import UTC, datetime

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
    desc,
    exists,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from ad_ops.domains.ai_runtime.autonomy import (
    AutonomyCandidate,
    AutonomyDecision,
    AutonomyDisposition,
    AutonomyReviewContext,
)
from ad_ops.domains.ai_runtime.context import RECENT_MESSAGE_LIMIT
from ad_ops.domains.ai_runtime.creative_review import CreativeReviewOutcome
from ad_ops.domains.ai_runtime.drafting import DecisionTrace
from ad_ops.domains.ai_runtime.generation import DraftInput, PendingDraft
from ad_ops.domains.ai_runtime.prompts import PromptVersion
from ad_ops.domains.ai_runtime.sales_state import (
    EMPTY_REQUIREMENTS,
    AdvertisementState,
    StateExtractionPatch,
    advertisement_readiness,
    deterministic_conversation_state,
    extract_sales_update,
    initial_sales_state_values,
    merge_semantic_state,
    pending_customer_intent,
)
from ad_ops.domains.ai_runtime.tools import ToolExecutionContext
from ad_ops.domains.ai_runtime.workflow import (
    ResumeClaim,
    ResumeClaimStatus,
    WorkflowRecord,
    WorkflowResume,
    WorkflowStage,
    WorkflowStatus,
)
from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.persistence import MessagingAccountRecord
from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.domains.conversations.persistence import (
    ConversationRecord,
    CustomerRecord,
    MessageRecord,
    MessageRevisionRecord,
    PendingAiResponseRecord,
    ProcessingBatchMessageRecord,
    ProcessingBatchRecord,
)
from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
    UserRecord,
)
from ad_ops.domains.orders.persistence import NotificationOutboxRecord
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.infrastructure.database import Base, SessionFactory
from ad_ops.shared.errors import ApplicationError, permission_denied


def _pending_intent_name(state: dict[str, object]) -> str | None:
    pending = state.get("pending_customer_intent")
    if not isinstance(pending, dict):
        return None
    value = pending.get("intent")
    return value if isinstance(value, str) else None


class PromptVersionRecord(Base):
    __tablename__ = "ai_prompt_versions"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "prompt_key", "version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    prompt_key: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    instructions: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CreativeGateRecord(Base):
    """Durable per-customer/account creative eligibility state.

    The deferred message reference, rather than copied customer text, keeps the
    gate auditable and ensures an edited/deleted question cannot be answered.
    """

    __tablename__ = "customer_creative_gates"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "account_id", "customer_id", name="uq_creative_gate_customer"
        ),
        ForeignKeyConstraint(
            ["customer_id", "account_id", "organization_id"],
            ["customers.id", "customers.account_id", "customers.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["deferred_message_id", "organization_id"],
            ["messages.id", "messages.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["reviewed_message_id", "organization_id"],
            ["messages.id", "messages.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "state IN ('NEW', 'AWAITING_CREATIVE', 'EXEMPT', 'ELIGIBLE', "
            "'PENDING_MANUAL_REVIEW', 'REJECTED')",
            name="ck_creative_gate_state",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="NEW")
    deferred_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    deferred_revision: Mapped[int | None] = mapped_column(Integer)
    reviewed_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AdvertisementCandidateRecord(Base):
    """Auditable validation record for one customer-authored creative revision."""

    __tablename__ = "advertisement_candidates"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "source_message_id",
            "source_revision",
            name="uq_advertisement_candidate_source_revision",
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
        CheckConstraint(
            "state IN ('SUBMITTED', 'PENDING_MANUAL_REVIEW', 'VALIDATED', 'REJECTED')",
            name="ck_advertisement_candidate_state",
        ),
        Index(
            "ix_advertisement_candidate_conversation_state",
            "organization_id",
            "conversation_id",
            "state",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    content_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    validation_code: Mapped[str | None] = mapped_column(String(80))
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConversationSalesStateRecord(Base):
    __tablename__ = "conversation_sales_states"
    __table_args__ = (
        UniqueConstraint("conversation_id", "organization_id", name="uq_conversation_sales_state"),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("phase IN ('social_opening', 'discovery')", name="ck_sales_state_phase"),
        CheckConstraint(
            "sales_stage IN ('SOCIAL_OPENING', 'DISCOVERY')", name="ck_sales_state_stage"
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    phase: Mapped[str] = mapped_column(String(32), nullable=False, default="social_opening")
    customer_has_business_intent: Mapped[bool] = mapped_column(nullable=False, default=False)
    sales_stage: Mapped[str] = mapped_column(String(32), nullable=False, default="SOCIAL_OPENING")
    intent: Mapped[str | None] = mapped_column(String(64))
    requirements: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    state: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    last_message_revision: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PromptActivationRecord(Base):
    __tablename__ = "ai_prompt_activations"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        ForeignKeyConstraint(
            ["prompt_version_id", "organization_id"],
            ["ai_prompt_versions.id", "ai_prompt_versions.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["supersedes_activation_id", "organization_id"],
            ["ai_prompt_activations.id", "ai_prompt_activations.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["rollback_of_activation_id", "organization_id"],
            ["ai_prompt_activations.id", "ai_prompt_activations.organization_id"],
            ondelete="RESTRICT",
        ),
        Index(
            "ix_ai_prompt_activation_lookup",
            "organization_id",
            "activated_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    prompt_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    supersedes_activation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    rollback_of_activation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    rollback_reason: Mapped[str | None] = mapped_column(String(500))


class DecisionTraceRecord(Base):
    __tablename__ = "ai_decision_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["prompt_version_id", "organization_id"],
            ["ai_prompt_versions.id", "ai_prompt_versions.organization_id"],
            ondelete="RESTRICT",
        ),
        Index(
            "ix_ai_decision_runs_conversation", "organization_id", "conversation_id", "created_at"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    prompt_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(160), nullable=False)
    config_version: Mapped[str] = mapped_column(String(80), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_tool: Mapped[str | None] = mapped_column(String(80))
    next_action: Mapped[str | None] = mapped_column(String(80))
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    context_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    safe_error_code: Mapped[str | None] = mapped_column(String(80))
    safe_error_type: Mapped[str | None] = mapped_column(String(80))
    response_category: Mapped[str] = mapped_column(
        String(40), nullable=False, default="model_reply"
    )
    orchestration_plan: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AutonomyCustomerAllowlistRecord(Base):
    __tablename__ = "ai_autonomy_customer_allowlist"
    __table_args__ = (
        UniqueConstraint("organization_id", "account_id", "customer_id"),
        ForeignKeyConstraint(
            ["customer_id", "account_id", "organization_id"],
            ["customers.id", "customers.account_id", "customers.organization_id"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AutonomyDecisionRecord(Base):
    __tablename__ = "ai_autonomy_decisions"
    __table_args__ = (
        UniqueConstraint("response_id"),
        CheckConstraint(
            "disposition IN ('auto_send', 'draft_only', 'human_review')",
            name="ck_ai_autonomy_disposition",
        ),
        ForeignKeyConstraint(
            ["response_id", "organization_id"],
            ["pending_ai_responses.id", "pending_ai_responses.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["customer_id", "account_id", "organization_id"],
            ["customers.id", "customers.account_id", "customers.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_ai_autonomy_decisions_org_time", "organization_id", "decided_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    response_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    decision_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_decision_runs.id", ondelete="RESTRICT"), nullable=False
    )
    policy_version: Mapped[str] = mapped_column(String(40), nullable=False)
    intent: Mapped[str] = mapped_column(String(48), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence_millionths: Mapped[int] = mapped_column(Integer, nullable=False)
    disposition: Mapped[str] = mapped_column(String(24), nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    evidence_references: Mapped[list[dict[str, str]]] = mapped_column(JSONB, nullable=False)
    rollout_bucket: Mapped[int] = mapped_column(Integer, nullable=False)
    model_latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    model_cost_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConversationWorkflowRecord(Base):
    __tablename__ = "ai_conversation_workflows"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("thread_id"),
        CheckConstraint("workflow_version > 0", name="ck_ai_workflow_version"),
        CheckConstraint("conversation_version > 0", name="ck_ai_workflow_conversation_version"),
        CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED', 'COMPLETED', 'ESCALATED', 'CANCELLED')",
            name="ck_ai_workflow_status",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_ai_workflows_conversation", "organization_id", "conversation_id", "updated_at"),
        Index(
            "uq_ai_workflow_active_conversation",
            "organization_id",
            "conversation_id",
            unique=True,
            postgresql_where=text("status IN ('ACTIVE', 'PAUSED')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    workflow_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(80), nullable=False)
    stage: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    checkpoint_id: Mapped[str | None] = mapped_column(Text)
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WorkflowResumeEventRecord(Base):
    __tablename__ = "ai_workflow_resume_events"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        ForeignKeyConstraint(
            ["workflow_id", "organization_id"],
            ["ai_conversation_workflows.id", "ai_conversation_workflows.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("state IN ('CLAIMED', 'APPLIED')", name="ck_ai_resume_event_state"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SqlAlchemyPromptRegistry:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    async def active(self, organization_id: uuid.UUID, prompt_key: str) -> PromptVersion:
        keys = _prompt_lookup_keys(prompt_key)
        async with self._sessions() as session:
            statement = (
                select(PromptVersionRecord)
                .join(
                    PromptActivationRecord,
                    PromptActivationRecord.prompt_version_id == PromptVersionRecord.id,
                )
                .where(
                    PromptVersionRecord.organization_id == organization_id,
                    PromptVersionRecord.prompt_key.in_(keys),
                    PromptActivationRecord.organization_id == organization_id,
                )
                .order_by(
                    # The role-specific prompt is always preferred. The legacy
                    # key makes an in-place deployment safe for organizations
                    # seeded before the LLM-first split.
                    PromptVersionRecord.prompt_key != prompt_key,
                    desc(PromptActivationRecord.activated_at),
                    desc(PromptActivationRecord.id),
                )
                .limit(1)
            )
            record = (await session.execute(statement)).scalar_one_or_none()
        if record is None:
            raise LookupError("active prompt version not found")
        return PromptVersion(
            id=record.id,
            organization_id=record.organization_id,
            prompt_key=record.prompt_key,
            version=record.version,
            instructions=record.instructions,
            created_at=record.created_at,
        )


def _prompt_lookup_keys(prompt_key: str) -> tuple[str, ...]:
    """Allow existing tenants to migrate from the former unified prompt safely."""
    if prompt_key in {"conversation.customer_reply", "conversation.orchestration"}:
        return (prompt_key, "conversation.decision")
    return (prompt_key,)


class SqlAlchemyDecisionTraceStore:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    async def record(self, trace: DecisionTrace) -> None:
        async with self._sessions() as session, session.begin():
            session.add(
                DecisionTraceRecord(
                    id=trace.id,
                    organization_id=trace.organization_id,
                    conversation_id=trace.conversation_id,
                    conversation_version=trace.conversation_version,
                    prompt_version_id=trace.prompt_version_id,
                    provider=trace.provider,
                    model=trace.model,
                    config_version=trace.config_version,
                    latency_ms=trace.latency_ms,
                    input_tokens=trace.input_tokens,
                    output_tokens=trace.output_tokens,
                    requested_tool=trace.requested_tool,
                    next_action=trace.next_action,
                    outcome=trace.outcome.value,
                    context_sha256=trace.context_sha256,
                    decision_json=trace.decision.model_dump(mode="json"),
                    safe_error_code=trace.safe_error_code,
                    safe_error_type=trace.safe_error_type,
                    response_category=trace.response_category.value,
                    orchestration_plan=trace.orchestration_plan,
                    created_at=trace.created_at,
                )
            )


class SqlAlchemyDraftInputRepository:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    async def awaiting(self, limit: int) -> tuple[PendingDraft, ...]:
        async with self._sessions() as session:
            rows = (
                await session.execute(
                    select(
                        PendingAiResponseRecord.id,
                        PendingAiResponseRecord.organization_id,
                    )
                    .where(PendingAiResponseRecord.state == "AWAITING_POLICY")
                    .order_by(PendingAiResponseRecord.created_at)
                    .limit(limit)
                )
            ).all()
        return tuple(
            PendingDraft(response_id=row.id, organization_id=row.organization_id) for row in rows
        )

    async def handoff(self, draft: DraftInput, reason: str) -> bool:
        """Transfer control and enqueue one literal acknowledgement atomically."""
        now = datetime.now(UTC)
        async with self._sessions() as session:
            response = await session.scalar(
                select(PendingAiResponseRecord)
                .where(
                    PendingAiResponseRecord.id == draft.response_id,
                    PendingAiResponseRecord.organization_id == draft.organization_id,
                )
                .with_for_update()
            )
            conversation = await session.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.id == draft.conversation_id,
                    ConversationRecord.organization_id == draft.organization_id,
                )
                .with_for_update()
            )
            if (
                response is None
                or conversation is None
                or response.state != "AWAITING_POLICY"
                or conversation.version != draft.conversation_version
                or conversation.mode not in ("AI_ACTIVE", "AI_DRAFT_ONLY")
            ):
                return False
            conversation.mode = "HUMAN_ACTIVE"
            conversation.version += 1
            conversation.updated_at = now
            for pending in (
                await session.scalars(
                    select(PendingAiResponseRecord)
                    .where(
                        PendingAiResponseRecord.conversation_id == conversation.id,
                        PendingAiResponseRecord.id != response.id,
                        PendingAiResponseRecord.state.in_(
                            ("AWAITING_POLICY", "PENDING", "SENDING")
                        ),
                    )
                    .with_for_update()
                )
            ).all():
                pending.state = "CANCELLED"
                pending.cancelled_at = now
                pending.cancellation_reason = "CONVERSATION_HANDOFF"
            for batch in (
                await session.scalars(
                    select(ProcessingBatchRecord)
                    .where(
                        ProcessingBatchRecord.conversation_id == conversation.id,
                        ProcessingBatchRecord.state == "OPEN",
                    )
                    .with_for_update()
                )
            ).all():
                batch.state = "CANCELLED"
                batch.completed_at = now
            response.text = (
                "پیام‌تون دریافت شد. موضوع رو برای بررسی به همکاران ارجاع دادم و "
                "ادامه گفتگو رو از همین‌جا پیگیری می‌کنیم."
            )
            response.state = "PENDING"
            response.intent_category = "HANDOFF_ACK"
            response.generated_for_version = conversation.version
            response.not_before = now
            response.next_attempt_at = now
            session.add(
                AuditEventRecord(
                    organization_id=draft.organization_id,
                    actor_user_id=None,
                    event_type="CONVERSATION_AUTOMATIC_HANDOFF",
                    outcome="SUCCESS",
                    target_type="conversation",
                    target_id=conversation.id,
                    details={"reason_code": reason, "response_id": str(response.id)},
                    occurred_at=now,
                )
            )
            session.add(
                NotificationOutboxRecord(
                    organization_id=draft.organization_id,
                    topic="conversation.handoff",
                    aggregate_type="conversation",
                    aggregate_id=conversation.id,
                    payload={"aggregate_id": str(conversation.id), "reason_code": reason},
                    state="PENDING",
                    available_at=now,
                    idempotency_key=f"conversation:{conversation.id}:handoff:{response.id}",
                    created_at=now,
                )
            )
            await session.commit()
            return True

    async def load(self, item: PendingDraft) -> DraftInput | None:
        async with self._sessions() as session, session.begin():
            joined = (
                await session.execute(
                    select(PendingAiResponseRecord, ConversationRecord, MessagingAccountRecord)
                    .join(
                        ConversationRecord,
                        ConversationRecord.id == PendingAiResponseRecord.conversation_id,
                    )
                    .join(
                        MessagingAccountRecord,
                        MessagingAccountRecord.id == ConversationRecord.account_id,
                    )
                    .where(
                        PendingAiResponseRecord.id == item.response_id,
                        PendingAiResponseRecord.organization_id == item.organization_id,
                        PendingAiResponseRecord.state == "AWAITING_POLICY",
                        ConversationRecord.organization_id == item.organization_id,
                        MessagingAccountRecord.organization_id == item.organization_id,
                    )
                )
            ).one_or_none()
            if joined is None:
                return None
            response, conversation, account = joined
            source = (
                await session.execute(
                    select(
                        MessageRecord,
                        MessageRevisionRecord.text,
                        MessageRevisionRecord.content_type,
                    )
                    .join(
                        MessageRevisionRecord,
                        (MessageRevisionRecord.message_id == MessageRecord.id)
                        & (
                            MessageRevisionRecord.revision_number
                            == response.source_message_revision
                        ),
                    )
                    .where(
                        MessageRecord.id == response.source_message_id,
                        MessageRecord.organization_id == item.organization_id,
                        MessageRecord.account_id == conversation.account_id,
                        MessageRecord.conversation_id == conversation.id,
                        MessageRecord.platform == "TELEGRAM_BUSINESS",
                        MessageRecord.deleted_at.is_(None),
                    )
                )
            ).one_or_none()
            if source is None:
                return None
            source_message, source_text, source_content_type = source
            # Keep an absent media caption empty: creative policy must route it
            # to manual review rather than treating a synthetic marker as text.
            source_text = source_text or ""
            batch_parts: tuple[str, ...] = ()
            batch_message_ids: tuple[uuid.UUID, ...] = ()
            if response.batch_id is not None:
                batch_rows = (
                    await session.execute(
                        select(MessageRecord.id, MessageRevisionRecord.text)
                        .join(
                            ProcessingBatchMessageRecord,
                            ProcessingBatchMessageRecord.message_id == MessageRecord.id,
                        )
                        .join(
                            MessageRevisionRecord,
                            (MessageRevisionRecord.message_id == MessageRecord.id)
                            & (
                                MessageRevisionRecord.revision_number
                                == ProcessingBatchMessageRecord.message_revision
                            ),
                        )
                        .where(
                            ProcessingBatchMessageRecord.batch_id == response.batch_id,
                            MessageRecord.organization_id == item.organization_id,
                            MessageRecord.conversation_id == conversation.id,
                            MessageRecord.direction == "INBOUND",
                            MessageRecord.deleted_at.is_(None),
                        )
                        .order_by(MessageRecord.external_message_id)
                    )
                ).all()
                batch_message_ids = tuple(row.id for row in batch_rows)
                batch_parts = tuple(row.text for row in batch_rows if row.text)
            if batch_parts:
                source_text = "\n".join(batch_parts)
            sales_state = await session.scalar(
                select(ConversationSalesStateRecord)
                .where(
                    ConversationSalesStateRecord.organization_id == item.organization_id,
                    ConversationSalesStateRecord.conversation_id == conversation.id,
                )
                .with_for_update()
            )
            now = datetime.now(UTC)
            if sales_state is None:
                sales_state = ConversationSalesStateRecord(
                    organization_id=item.organization_id,
                    conversation_id=conversation.id,
                    created_at=now,
                    updated_at=now,
                    **initial_sales_state_values(),
                )
                session.add(sales_state)
            was_social_opening = sales_state.phase == "social_opening"
            update = extract_sales_update(source_text)
            is_new_message_revision = (
                sales_state.last_message_id != source_message.id
                or sales_state.last_message_revision != source_message.current_revision
            )
            merged: dict[str, object] = dict(EMPTY_REQUIREMENTS)
            merged.update(sales_state.requirements or {})
            merged.update(
                {key: value for key, value in update.requirements.items() if value is not None}
            )
            requirements_changed = merged != (sales_state.requirements or {})
            if is_new_message_revision or requirements_changed:
                if update.is_campaign_enquiry:
                    merged["advertising"] = True
                    sales_state.phase = "discovery"
                    sales_state.sales_stage = "DISCOVERY"
                    sales_state.intent = "CAMPAIGN_ENQUIRY"
                    sales_state.customer_has_business_intent = True
                sales_state.requirements = merged
                if is_new_message_revision:
                    sales_state.last_message_id = source_message.id
                    sales_state.last_message_revision = source_message.current_revision
                sales_state.version += 1
                sales_state.updated_at = now
                if update.is_campaign_enquiry and was_social_opening:
                    session.add(
                        AuditEventRecord(
                            organization_id=item.organization_id,
                            actor_user_id=None,
                            event_type="CONVERSATION_SALES_DISCOVERY_STARTED",
                            outcome="SUCCESS",
                            target_type="conversation",
                            target_id=conversation.id,
                            details={"source_message_id": str(source_message.id)},
                            occurred_at=now,
                        )
                    )
            state_payload: dict[str, object] = {
                "phase": sales_state.phase,
                "customer_has_business_intent": sales_state.customer_has_business_intent,
                "sales_stage": sales_state.sales_stage,
                "intent": sales_state.intent,
                "requirements": sales_state.requirements,
                "state": sales_state.state,
                "version": sales_state.version,
            }
            # Pending intent is application-owned context for a later creative
            # submission. It never contains a price, availability answer, or
            # model-authored business result.
            intent = pending_customer_intent(source_text)
            if intent is not None:
                durable_state = dict(sales_state.state or {})
                durable_state["pending_customer_intent"] = {
                    "intent": intent.value,
                    "source_message_id": str(source_message.id),
                    "source_revision": source_message.current_revision,
                }
                sales_state.state = durable_state
                sales_state.updated_at = now
                state_payload["state"] = durable_state
            readiness = advertisement_readiness(source_text)
            if readiness is not None:
                durable_state = dict(sales_state.state or {})
                durable_state["advertisement_state"] = readiness.value
                sales_state.state = durable_state
                sales_state.updated_at = now
                state_payload["state"] = durable_state
            gate = None
            if conversation.customer_id is not None:
                gate = await session.scalar(
                    select(CreativeGateRecord).where(
                        CreativeGateRecord.organization_id == item.organization_id,
                        CreativeGateRecord.account_id == conversation.account_id,
                        CreativeGateRecord.customer_id == conversation.customer_id,
                    )
                )
            deferred_question = None
            if gate is not None and gate.deferred_message_id is not None:
                deferred_question = await session.scalar(
                    select(MessageRevisionRecord.text).where(
                        MessageRevisionRecord.message_id == gate.deferred_message_id,
                        MessageRevisionRecord.revision_number == gate.deferred_revision,
                    )
                )
            rows = (
                await session.execute(
                    select(MessageRecord.direction, MessageRevisionRecord.text)
                    .join(
                        MessageRevisionRecord,
                        (MessageRevisionRecord.message_id == MessageRecord.id)
                        & (MessageRevisionRecord.revision_number == MessageRecord.current_revision),
                    )
                    .where(
                        MessageRecord.organization_id == item.organization_id,
                        MessageRecord.account_id == conversation.account_id,
                        MessageRecord.conversation_id == conversation.id,
                        MessageRecord.id != source_message.id,
                        ~MessageRecord.id.in_(batch_message_ids),
                        MessageRecord.platform == "TELEGRAM_BUSINESS",
                        MessageRecord.external_message_id < source_message.external_message_id,
                        MessageRecord.direction.in_(("INBOUND", "OUTBOUND")),
                        MessageRecord.deleted_at.is_(None),
                        MessageRevisionRecord.text.is_not(None),
                    )
                    .order_by(
                        MessageRecord.external_message_id.desc(),
                    )
                    .limit(RECENT_MESSAGE_LIMIT)
                )
            ).all()
            chronological = tuple((row.direction, row.text) for row in reversed(rows) if row.text)
            # Keep a bounded, customer-only catalog memory independently from
            # the small mixed chat window sent to the provider. This lets a
            # later "چقدر ممبر دارد؟" remain anchored to the last explicit
            # channel even after routine turns push it out of provider context.
            inbound_rows = (
                await session.execute(
                    select(MessageRevisionRecord.text)
                    .join(
                        MessageRecord,
                        (MessageRevisionRecord.message_id == MessageRecord.id)
                        & (MessageRevisionRecord.revision_number == MessageRecord.current_revision),
                    )
                    .where(
                        MessageRecord.organization_id == item.organization_id,
                        MessageRecord.account_id == conversation.account_id,
                        MessageRecord.conversation_id == conversation.id,
                        MessageRecord.platform == "TELEGRAM_BUSINESS",
                        MessageRecord.direction == "INBOUND",
                        MessageRecord.deleted_at.is_(None),
                        MessageRevisionRecord.text.is_not(None),
                    )
                    .order_by(MessageRecord.external_message_id.desc())
                    .limit(100)
                )
            ).all()
            customer_channel_history = tuple(row.text for row in reversed(inbound_rows) if row.text)
            prior_inbound_count = await session.scalar(
                select(func.count())
                .select_from(MessageRecord)
                .where(
                    MessageRecord.organization_id == item.organization_id,
                    MessageRecord.account_id == conversation.account_id,
                    MessageRecord.conversation_id == conversation.id,
                    MessageRecord.platform == "TELEGRAM_BUSINESS",
                    MessageRecord.direction == "INBOUND",
                    MessageRecord.id != source_message.id,
                    MessageRecord.deleted_at.is_(None),
                )
            )
            prior_fact_clarification_sent = bool(
                await session.scalar(
                    select(
                        exists().where(
                            PendingAiResponseRecord.organization_id == item.organization_id,
                            PendingAiResponseRecord.conversation_id == conversation.id,
                            PendingAiResponseRecord.id != response.id,
                            PendingAiResponseRecord.intent_category == "FACT_CLARIFICATION",
                            PendingAiResponseRecord.state == "SENT",
                        )
                    )
                )
            )
            if deferred_question is None:
                pending = (sales_state.state or {}).get("pending_customer_intent")
                if isinstance(pending, dict):
                    try:
                        pending_id = uuid.UUID(str(pending.get("source_message_id")))
                        raw_revision = pending.get("source_revision")
                        pending_revision = (
                            int(raw_revision) if isinstance(raw_revision, (str, int)) else None
                        )
                    except (TypeError, ValueError):
                        pending_id = None
                        pending_revision = None
                    if pending_id is not None and pending_revision is not None:
                        deferred_question = await session.scalar(
                            select(MessageRevisionRecord.text)
                            .join(
                                MessageRecord,
                                MessageRecord.id == MessageRevisionRecord.message_id,
                            )
                            .where(
                                MessageRevisionRecord.message_id == pending_id,
                                MessageRevisionRecord.revision_number == pending_revision,
                                MessageRecord.organization_id == item.organization_id,
                                MessageRecord.conversation_id == conversation.id,
                                MessageRecord.direction == "INBOUND",
                                MessageRecord.deleted_at.is_(None),
                            )
                        )
            return DraftInput(
                response_id=response.id,
                organization_id=response.organization_id,
                conversation_id=conversation.id,
                conversation_version=response.generated_for_version,
                conversation_mode=conversation.mode,
                account_name=account.name,
                account_id=account.id,
                recent_messages=chronological,
                customer_message=source_text,
                source_message_id=source_message.id,
                source_message_revision=response.source_message_revision,
                customer_message_parts=batch_parts,
                customer_content_type=source_content_type,
                is_first_customer_turn=not bool(prior_inbound_count),
                banner_was_requested=(gate is not None and gate.state == "AWAITING_CREATIVE"),
                banner_opted_out=(gate is not None and gate.state == "EXEMPT"),
                creative_gate_state=gate.state if gate is not None else "NEW",
                deferred_customer_question=deferred_question,
                creative_gate_rejection_pending=(
                    gate is not None
                    and gate.state == "REJECTED"
                    and gate.reviewed_message_id == source_message.id
                ),
                customer_channel_history=customer_channel_history,
                prior_fact_clarification_sent=prior_fact_clarification_sent,
                sales_state=state_payload,
                customer_state_history=customer_channel_history,
                deterministic_discovery=(update.is_campaign_enquiry and was_social_opening),
                advertisement_state=(
                    str((sales_state.state or {}).get("advertisement_state", "UNKNOWN"))
                ),
                pending_customer_intent=_pending_intent_name(sales_state.state or {}),
            )

    async def persist_state_extraction(
        self, draft: DraftInput, patch: StateExtractionPatch | None
    ) -> dict[str, object]:
        """Rebuild state from current revisions, then apply a validated semantic patch.

        The database lock makes duplicate workers converge on one projection. A
        failed semantic call is represented by ``None`` and therefore preserves
        deterministic extraction rather than blocking a reply.
        """
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(ConversationSalesStateRecord)
                .where(
                    ConversationSalesStateRecord.organization_id == draft.organization_id,
                    ConversationSalesStateRecord.conversation_id == draft.conversation_id,
                )
                .with_for_update()
            )
            if row is None:
                return draft.sales_state or {}
            texts = tuple(
                item
                for item in (
                    await session.scalars(
                        select(MessageRevisionRecord.text)
                        .join(
                            MessageRecord,
                            (MessageRevisionRecord.message_id == MessageRecord.id)
                            & (
                                MessageRevisionRecord.revision_number
                                == MessageRecord.current_revision
                            ),
                        )
                        .where(
                            MessageRecord.organization_id == draft.organization_id,
                            MessageRecord.conversation_id == draft.conversation_id,
                            MessageRecord.direction == "INBOUND",
                            MessageRecord.deleted_at.is_(None),
                            MessageRevisionRecord.text.is_not(None),
                        )
                        .order_by(MessageRecord.external_message_id)
                    )
                )
                if item
            )
            state = merge_semantic_state(deterministic_conversation_state(texts), patch)
            # Application-owned candidate/pending-intent metadata is not rebuilt
            # by the advisory semantic extractor.
            for key in (
                "advertisement_state",
                "current_advertisement_candidate_id",
                "pending_customer_intent",
            ):
                if key in (row.state or {}):
                    state[key] = (row.state or {})[key]
            campaign = state["campaign"]
            conversation = state["conversation"]
            assert isinstance(campaign, dict) and isinstance(conversation, dict)
            if row.state != state:
                row.state = state
                row.requirements = campaign
                row.phase = "discovery" if campaign.get("advertising") else "social_opening"
                row.customer_has_business_intent = bool(campaign.get("advertising"))
                row.sales_stage = "DISCOVERY" if campaign.get("advertising") else "SOCIAL_OPENING"
                row.intent = (
                    conversation.get("current_intent")
                    if isinstance(conversation.get("current_intent"), str)
                    else None
                )
                row.version += 1
                row.updated_at = datetime.now(UTC)
            return {
                "phase": row.phase,
                "customer_has_business_intent": row.customer_has_business_intent,
                "sales_stage": row.sales_stage,
                "intent": row.intent,
                "requirements": row.requirements,
                "state": row.state,
                "version": row.version,
            }

    async def record_creative_gate(
        self, draft: DraftInput, outcome: CreativeReviewOutcome, *, source_is_question: bool
    ) -> None:
        """Persist a gate transition under a customer/account row lock.

        The response engine remains idempotent; repeating the same inbound
        draft leaves a resolved state unchanged.
        """
        async with self._sessions() as session, session.begin():
            conversation = await session.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.id == draft.conversation_id,
                    ConversationRecord.organization_id == draft.organization_id,
                    ConversationRecord.version == draft.conversation_version,
                )
                .with_for_update()
            )
            if conversation is None or conversation.customer_id is None:
                return
            source = await session.scalar(
                select(MessageRecord).where(
                    MessageRecord.id
                    == (
                        await session.scalar(
                            select(PendingAiResponseRecord.source_message_id).where(
                                PendingAiResponseRecord.id == draft.response_id,
                                PendingAiResponseRecord.organization_id == draft.organization_id,
                            )
                        )
                    ),
                    MessageRecord.organization_id == draft.organization_id,
                )
            )
            if source is None:
                return
            gate = await session.scalar(
                select(CreativeGateRecord)
                .where(
                    CreativeGateRecord.organization_id == draft.organization_id,
                    CreativeGateRecord.account_id == conversation.account_id,
                    CreativeGateRecord.customer_id == conversation.customer_id,
                )
                .with_for_update()
            )
            now = datetime.now(UTC)
            if gate is None:
                gate = CreativeGateRecord(
                    organization_id=draft.organization_id,
                    account_id=conversation.account_id,
                    customer_id=conversation.customer_id,
                    state="NEW",
                    created_at=now,
                    updated_at=now,
                )
                session.add(gate)
            if outcome is CreativeReviewOutcome.ASK_FOR_CREATIVE and source_is_question:
                gate.state = "AWAITING_CREATIVE"
                gate.deferred_message_id = source.id
                gate.deferred_revision = source.current_revision
            elif outcome is CreativeReviewOutcome.DECLINED and gate.state == "AWAITING_CREATIVE":
                gate.state = "EXEMPT"
            elif outcome is CreativeReviewOutcome.RECEIVED:
                gate.state = "ELIGIBLE"
                gate.reviewed_message_id = source.id
                gate.reviewed_at = now
            elif outcome is CreativeReviewOutcome.PROHIBITED:
                gate.state = "REJECTED"
                gate.reviewed_message_id = source.id
                gate.reviewed_at = now
            elif outcome is CreativeReviewOutcome.PENDING_MANUAL_REVIEW:
                gate.state = "PENDING_MANUAL_REVIEW"
                gate.reviewed_message_id = source.id
            gate.updated_at = now

    async def record_advertisement_candidate(
        self, draft: DraftInput, outcome: CreativeReviewOutcome
    ) -> str:
        """Create or reuse one candidate, then persist its deterministic disposition."""

        if draft.source_message_id is None or draft.source_message_revision is None:
            return AdvertisementState.UNKNOWN.value
        async with self._sessions() as session, session.begin():
            conversation = await session.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.id == draft.conversation_id,
                    ConversationRecord.organization_id == draft.organization_id,
                    ConversationRecord.version == draft.conversation_version,
                )
                .with_for_update()
            )
            if conversation is None:
                return AdvertisementState.UNKNOWN.value
            source = await session.scalar(
                select(MessageRecord)
                .where(
                    MessageRecord.id == draft.source_message_id,
                    MessageRecord.organization_id == draft.organization_id,
                    MessageRecord.conversation_id == draft.conversation_id,
                    MessageRecord.direction == "INBOUND",
                    MessageRecord.deleted_at.is_(None),
                    MessageRecord.current_revision == draft.source_message_revision,
                )
                .with_for_update()
            )
            if source is None:
                return AdvertisementState.UNKNOWN.value
            candidate = await session.scalar(
                select(AdvertisementCandidateRecord)
                .where(
                    AdvertisementCandidateRecord.organization_id == draft.organization_id,
                    AdvertisementCandidateRecord.source_message_id == source.id,
                    AdvertisementCandidateRecord.source_revision == draft.source_message_revision,
                )
                .with_for_update()
            )
            now = datetime.now(UTC)
            state = (
                "VALIDATED"
                if outcome is CreativeReviewOutcome.RECEIVED
                else "REJECTED"
                if outcome is CreativeReviewOutcome.PROHIBITED
                else "PENDING_MANUAL_REVIEW"
            )
            fingerprint = hashlib.sha256(
                f"{source.id}:{draft.source_message_revision}:{draft.customer_content_type}:{draft.customer_message}".encode()
            ).hexdigest()
            if candidate is None:
                candidate = AdvertisementCandidateRecord(
                    id=uuid.uuid4(),
                    organization_id=draft.organization_id,
                    conversation_id=draft.conversation_id,
                    source_message_id=source.id,
                    source_revision=draft.source_message_revision,
                    content_fingerprint=fingerprint,
                    state=state,
                    validation_code=outcome.value,
                    reviewed_at=now if state in {"VALIDATED", "REJECTED"} else None,
                    created_at=now,
                    updated_at=now,
                )
                session.add(candidate)
            else:
                state = candidate.state
            sales_state = await session.scalar(
                select(ConversationSalesStateRecord)
                .where(
                    ConversationSalesStateRecord.organization_id == draft.organization_id,
                    ConversationSalesStateRecord.conversation_id == draft.conversation_id,
                )
                .with_for_update()
            )
            public_state = (
                AdvertisementState.VALIDATED.value
                if state == "VALIDATED"
                else AdvertisementState.REJECTED.value
                if state == "REJECTED"
                else AdvertisementState.SUBMITTED.value
            )
            if sales_state is not None:
                durable_state = dict(sales_state.state or {})
                durable_state["advertisement_state"] = public_state
                durable_state["current_advertisement_candidate_id"] = str(candidate.id)
                sales_state.state = durable_state
                sales_state.updated_at = now
            session.add(
                AuditEventRecord(
                    organization_id=draft.organization_id,
                    actor_user_id=None,
                    event_type=f"ADVERTISEMENT_CANDIDATE_{state}",
                    outcome="SUCCESS",
                    target_type="conversation",
                    target_id=draft.conversation_id,
                    details={
                        "candidate_id": str(candidate.id),
                        "source_message_id": str(source.id),
                    },
                    occurred_at=now,
                )
            )
            return public_state


class CreativeGateReviewService:
    """Tenant-scoped staff resolution for captionless creative reviews."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    async def resolve(
        self,
        principal: Principal,
        conversation_id: uuid.UUID,
        *,
        approved: bool,
        correlation_id: str,
    ) -> dict[str, object]:
        async with self._sessions() as session, session.begin():
            allowed = await session.scalar(
                select(
                    exists()
                    .select_from(RoleAssignmentRecord)
                    .join(
                        RolePermissionRecord,
                        RolePermissionRecord.role_id == RoleAssignmentRecord.role_id,
                    )
                    .join(
                        PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id
                    )
                    .where(
                        RoleAssignmentRecord.organization_id == principal.organization_id,
                        RoleAssignmentRecord.user_id == principal.user_id,
                        RoleAssignmentRecord.revoked_at.is_(None),
                        PermissionRecord.code == Permission.CONVERSATION_MANAGE.value,
                    )
                )
            )
            if not allowed:
                raise permission_denied()
            conversation = await session.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.id == conversation_id,
                    ConversationRecord.organization_id == principal.organization_id,
                )
                .with_for_update()
            )
            if conversation is None or conversation.customer_id is None:
                raise ApplicationError(
                    "CONVERSATION_NOT_FOUND", "The conversation was not found.", 404
                )
            candidate = await session.scalar(
                select(AdvertisementCandidateRecord)
                .join(
                    MessageRecord,
                    (MessageRecord.id == AdvertisementCandidateRecord.source_message_id)
                    & (
                        MessageRecord.organization_id
                        == AdvertisementCandidateRecord.organization_id
                    )
                    & (
                        MessageRecord.conversation_id
                        == AdvertisementCandidateRecord.conversation_id
                    ),
                )
                .where(
                    MessageRecord.deleted_at.is_(None),
                    MessageRecord.current_revision == AdvertisementCandidateRecord.source_revision,
                    AdvertisementCandidateRecord.organization_id == principal.organization_id,
                    AdvertisementCandidateRecord.conversation_id == conversation_id,
                    AdvertisementCandidateRecord.state == "PENDING_MANUAL_REVIEW",
                )
                .order_by(desc(AdvertisementCandidateRecord.created_at))
                .with_for_update()
            )
            if candidate is not None:
                now = datetime.now(UTC)
                candidate.state = "VALIDATED" if approved else "REJECTED"
                candidate.reviewer_user_id = principal.user_id
                candidate.reviewed_at = candidate.updated_at = now
                sales_state = await session.scalar(
                    select(ConversationSalesStateRecord)
                    .where(
                        ConversationSalesStateRecord.organization_id == principal.organization_id,
                        ConversationSalesStateRecord.conversation_id == conversation_id,
                    )
                    .with_for_update()
                )
                if sales_state is not None:
                    durable_state = dict(sales_state.state or {})
                    durable_state["advertisement_state"] = (
                        AdvertisementState.VALIDATED.value
                        if approved
                        else AdvertisementState.REJECTED.value
                    )
                    durable_state["current_advertisement_candidate_id"] = str(candidate.id)
                    sales_state.state = durable_state
                    sales_state.updated_at = now
                session.add(
                    AuditEventRecord(
                        organization_id=principal.organization_id,
                        actor_user_id=principal.user_id,
                        event_type=(
                            "ADVERTISEMENT_CANDIDATE_APPROVED"
                            if approved
                            else "ADVERTISEMENT_CANDIDATE_REJECTED"
                        ),
                        outcome="SUCCESS",
                        target_type="conversation",
                        target_id=conversation_id,
                        correlation_id=correlation_id,
                        details={"candidate_id": str(candidate.id)},
                        occurred_at=now,
                    )
                )
                existing = await session.scalar(
                    select(PendingAiResponseRecord.id).where(
                        PendingAiResponseRecord.organization_id == principal.organization_id,
                        PendingAiResponseRecord.conversation_id == conversation_id,
                        PendingAiResponseRecord.source_message_id == candidate.source_message_id,
                        PendingAiResponseRecord.source_message_revision
                        == candidate.source_revision,
                        PendingAiResponseRecord.state.in_(
                            ("AWAITING_POLICY", "PENDING", "SENDING")
                        ),
                    )
                )
                if existing is None:
                    session.add(
                        PendingAiResponseRecord(
                            organization_id=principal.organization_id,
                            conversation_id=conversation_id,
                            generated_for_version=conversation.version,
                            source_message_id=candidate.source_message_id,
                            source_message_revision=candidate.source_revision,
                            text="",
                            not_before=now,
                            state="AWAITING_POLICY",
                            created_at=now,
                            intent_category="GENERAL",
                        )
                    )
                return {
                    "conversation_id": conversation_id,
                    "state": candidate.state,
                    "duplicate": False,
                }
            gate = await session.scalar(
                select(CreativeGateRecord)
                .where(
                    CreativeGateRecord.organization_id == principal.organization_id,
                    CreativeGateRecord.account_id == conversation.account_id,
                    CreativeGateRecord.customer_id == conversation.customer_id,
                )
                .with_for_update()
            )
            if gate is None:
                raise ApplicationError(
                    "CREATIVE_GATE_NOT_FOUND", "No creative review is pending.", 404
                )
            if gate.state != "PENDING_MANUAL_REVIEW":
                return {"conversation_id": conversation_id, "state": gate.state, "duplicate": True}
            gate.state = "ELIGIBLE" if approved else "REJECTED"
            gate.reviewer_user_id = principal.user_id
            gate.reviewed_at = gate.updated_at = datetime.now(UTC)
            session.add(
                AuditEventRecord(
                    organization_id=principal.organization_id,
                    actor_user_id=principal.user_id,
                    event_type="CREATIVE_GATE_APPROVED" if approved else "CREATIVE_GATE_REJECTED",
                    outcome="SUCCESS",
                    target_type="conversation",
                    target_id=conversation_id,
                    correlation_id=correlation_id,
                    details={"gate_id": str(gate.id)},
                )
            )
            if (
                approved
                and gate.deferred_message_id is not None
                and gate.deferred_revision is not None
            ):
                existing = await session.scalar(
                    select(PendingAiResponseRecord.id).where(
                        PendingAiResponseRecord.organization_id == principal.organization_id,
                        PendingAiResponseRecord.conversation_id == conversation_id,
                        PendingAiResponseRecord.source_message_id == gate.deferred_message_id,
                        PendingAiResponseRecord.source_message_revision == gate.deferred_revision,
                        PendingAiResponseRecord.state.in_(
                            ("AWAITING_POLICY", "PENDING", "SENDING")
                        ),
                    )
                )
                if existing is None:
                    session.add(
                        PendingAiResponseRecord(
                            organization_id=principal.organization_id,
                            conversation_id=conversation_id,
                            generated_for_version=conversation.version,
                            source_message_id=gate.deferred_message_id,
                            source_message_revision=gate.deferred_revision,
                            text="",
                            not_before=datetime.now(UTC),
                            state="AWAITING_POLICY",
                            created_at=datetime.now(UTC),
                            intent_category="GENERAL",
                        )
                    )
            elif not approved and gate.reviewed_message_id is not None:
                reviewed = await session.scalar(
                    select(MessageRecord)
                    .where(
                        MessageRecord.id == gate.reviewed_message_id,
                        MessageRecord.organization_id == principal.organization_id,
                    )
                    .with_for_update()
                )
                if reviewed is not None:
                    session.add(
                        PendingAiResponseRecord(
                            organization_id=principal.organization_id,
                            conversation_id=conversation_id,
                            generated_for_version=conversation.version,
                            source_message_id=reviewed.id,
                            source_message_revision=reviewed.current_revision,
                            text="",
                            not_before=datetime.now(UTC),
                            state="AWAITING_POLICY",
                            created_at=datetime.now(UTC),
                            intent_category="GENERAL",
                        )
                    )
            return {"conversation_id": conversation_id, "state": gate.state, "duplicate": False}


class SqlAlchemyAutonomyUnitOfWork:
    """Locks authoritative scope and persists the gate result with the pending draft."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory
        self._session = None
        self._context: AutonomyReviewContext | None = None

    async def __aenter__(self):
        self._session = self._sessions()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        if self._session is not None:
            if self._session.in_transaction():
                await self._session.rollback()
            await self._session.close()
            self._session = None

    @property
    def session(self):
        if self._session is None:
            raise RuntimeError("Unit of work has not been entered")
        return self._session

    async def commit(self) -> None:
        await self.session.commit()

    async def load_review_context(
        self, organization_id: uuid.UUID, response_id: uuid.UUID
    ) -> AutonomyReviewContext:
        row = await self.session.execute(
            select(
                PendingAiResponseRecord,
                ConversationRecord,
                CustomerRecord,
                MessagingAccountRecord,
                OrganizationRecord,
            )
            .join(
                ConversationRecord,
                ConversationRecord.id == PendingAiResponseRecord.conversation_id,
            )
            .join(CustomerRecord, CustomerRecord.id == ConversationRecord.customer_id)
            .join(
                MessagingAccountRecord,
                MessagingAccountRecord.id == ConversationRecord.account_id,
            )
            .join(OrganizationRecord, OrganizationRecord.id == ConversationRecord.organization_id)
            .where(
                PendingAiResponseRecord.id == response_id,
                PendingAiResponseRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        joined = row.one_or_none()
        if joined is None:
            raise ApplicationError("AUTONOMY_SCOPE_NOT_FOUND", "Autonomy scope was not found.", 404)
        response, conversation, customer, account, organization = joined
        if response.state != "AWAITING_POLICY":
            raise ApplicationError(
                "AUTONOMY_RESPONSE_ALREADY_REVIEWED",
                "The response is not awaiting an autonomy decision.",
                409,
            )
        allowlisted = bool(
            await self.session.scalar(
                select(
                    exists().where(
                        AutonomyCustomerAllowlistRecord.organization_id == organization_id,
                        AutonomyCustomerAllowlistRecord.account_id == account.id,
                        AutonomyCustomerAllowlistRecord.customer_id == customer.id,
                    )
                )
            )
        )
        self._context = AutonomyReviewContext(
            organization_id=organization.id,
            account_id=account.id,
            conversation_id=conversation.id,
            customer_id=customer.id,
            conversation_version=conversation.version,
            conversation_mode=ConversationMode(conversation.mode),
            organization_enabled=organization.autonomous_messaging_enabled,
            account_enabled=account.autonomous_messaging_enabled,
            rollout_percentage=account.autonomous_rollout_percentage,
            customer_allowlisted=allowlisted,
        )
        return self._context

    async def apply_autonomy_decision(
        self, candidate: AutonomyCandidate, result: AutonomyDecision
    ) -> None:
        if self._context is None:
            raise RuntimeError("Review context must be loaded first")
        response = await self.session.scalar(
            select(PendingAiResponseRecord)
            .where(
                PendingAiResponseRecord.id == candidate.response_id,
                PendingAiResponseRecord.organization_id == candidate.organization_id,
            )
            .with_for_update()
        )
        if response is None or response.state != "AWAITING_POLICY":
            raise ApplicationError(
                "AUTONOMY_RESPONSE_ALREADY_REVIEWED", "The response was already reviewed.", 409
            )
        record = AutonomyDecisionRecord(
            id=result.id,
            organization_id=self._context.organization_id,
            account_id=self._context.account_id,
            conversation_id=self._context.conversation_id,
            customer_id=self._context.customer_id,
            response_id=response.id,
            decision_run_id=candidate.decision_run_id,
            policy_version=result.policy_version,
            intent=candidate.decision.intent.value,
            risk_level=candidate.decision.risk_level.value,
            confidence_millionths=round(candidate.decision.confidence * 1_000_000),
            disposition=result.disposition.value,
            reason_codes=[reason.value for reason in result.reason_codes],
            evidence_references=[
                {
                    "kind": evidence.kind.value,
                    "source_tool": evidence.source_tool,
                    "source_version": source_version,
                }
                for evidence in candidate.evidence
                for source_version in (evidence.source_versions or (evidence.source_version,))
            ],
            rollout_bucket=result.rollout_bucket,
            model_latency_ms=candidate.model_latency_ms,
            model_cost_minor_units=candidate.model_cost_minor_units,
            decided_at=result.decided_at,
        )
        self.session.add(record)
        response.text = candidate.decision.customer_message
        if candidate.decision.intent.value == "clarification" and candidate.decision.missing_fields:
            response.intent_category = "FACT_CLARIFICATION"
        response.autonomy_decision_id = result.id
        response.state = {
            AutonomyDisposition.AUTO_SEND: "PENDING",
            AutonomyDisposition.DRAFT_ONLY: "DRAFT_ONLY",
            AutonomyDisposition.HUMAN_REVIEW: "HUMAN_REVIEW",
        }[result.disposition]
        self.session.add(
            AuditEventRecord(
                organization_id=self._context.organization_id,
                actor_user_id=None,
                event_type=(
                    "AI_AUTONOMOUS_SEND_AUTHORIZED"
                    if result.allowed
                    else "AI_AUTONOMOUS_SEND_BLOCKED"
                ),
                outcome="SUCCESS" if result.allowed else "DENIED",
                target_type="pending_ai_response",
                target_id=response.id,
                details={
                    "policy_version": result.policy_version,
                    "disposition": result.disposition.value,
                    "reason_codes": [reason.value for reason in result.reason_codes],
                    "intent": candidate.decision.intent.value,
                    "rollout_bucket": result.rollout_bucket,
                    "evidence": record.evidence_references,
                },
                occurred_at=result.decided_at,
            )
        )


class SqlAlchemyWorkflowRepository:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    async def create(
        self,
        principal: Principal,
        workflow_id: uuid.UUID,
        conversation_id: uuid.UUID,
        conversation_version: int,
    ) -> WorkflowRecord:
        self._authenticate(principal, principal.organization_id)
        async with self._sessions() as session, session.begin():
            await self._require_permission(session, principal, Permission.CONVERSATION_MANAGE)
            conversation = await session.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.id == conversation_id,
                    ConversationRecord.organization_id == principal.organization_id,
                )
                .with_for_update()
            )
            self._require_draft_conversation(conversation, conversation_version)
            active = await session.scalar(
                select(ConversationWorkflowRecord.id).where(
                    ConversationWorkflowRecord.organization_id == principal.organization_id,
                    ConversationWorkflowRecord.conversation_id == conversation_id,
                    ConversationWorkflowRecord.status.in_(("ACTIVE", "PAUSED")),
                )
            )
            if active is not None:
                raise ApplicationError(
                    "AI_WORKFLOW_ALREADY_ACTIVE",
                    "An active workflow already exists for this conversation.",
                    409,
                )
            now = datetime.now(UTC)
            row = ConversationWorkflowRecord(
                id=workflow_id,
                organization_id=principal.organization_id,
                conversation_id=conversation_id,
                conversation_version=conversation_version,
                workflow_version=1,
                thread_id=str(workflow_id),
                stage=WorkflowStage.READY.value,
                status=WorkflowStatus.ACTIVE.value,
                created_by_user_id=principal.user_id,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        return self._workflow(row)

    async def claim_resume(
        self, principal: Principal, request: WorkflowResume, payload_sha256: str
    ) -> ResumeClaim:
        self._authenticate(principal, principal.organization_id)
        if await self._cancel_for_human_takeover(principal, request.workflow_id):
            raise ApplicationError(
                "AI_WORKFLOW_HUMAN_CONTROLLED",
                "The conversation is not controlled by the draft workflow.",
                409,
            )
        async with self._sessions() as session, session.begin():
            await self._require_permission(session, principal, Permission.CONVERSATION_MANAGE)
            workflow = await session.scalar(
                select(ConversationWorkflowRecord)
                .where(
                    ConversationWorkflowRecord.id == request.workflow_id,
                    ConversationWorkflowRecord.organization_id == principal.organization_id,
                )
                .with_for_update()
            )
            if workflow is None:
                raise ApplicationError("AI_WORKFLOW_NOT_FOUND", "The workflow was not found.", 404)
            event = await session.scalar(
                select(WorkflowResumeEventRecord).where(
                    WorkflowResumeEventRecord.id == request.resume_event_id,
                    WorkflowResumeEventRecord.workflow_id == request.workflow_id,
                    WorkflowResumeEventRecord.organization_id == principal.organization_id,
                )
            )
            if event is not None:
                if event.payload_sha256 != payload_sha256:
                    raise ApplicationError(
                        "IDEMPOTENCY_KEY_REUSED",
                        "The resume event was reused with another payload.",
                        409,
                    )
                status = (
                    ResumeClaimStatus.DUPLICATE
                    if event.state == "APPLIED"
                    else ResumeClaimStatus.CLAIMED
                )
                return ResumeClaim(status, self._workflow(workflow))
            if workflow.workflow_version != request.expected_workflow_version:
                raise ApplicationError(
                    "AI_WORKFLOW_STALE", "The workflow checkpoint is stale.", 409
                )
            conversation = await session.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.id == workflow.conversation_id,
                    ConversationRecord.organization_id == workflow.organization_id,
                )
                .with_for_update()
            )
            self._require_draft_conversation(conversation, request.conversation_version)
            if workflow.status not in {WorkflowStatus.ACTIVE.value, WorkflowStatus.PAUSED.value}:
                raise ApplicationError(
                    "AI_WORKFLOW_NOT_RESUMABLE", "The workflow cannot resume.", 409
                )
            workflow.workflow_version += 1
            workflow.conversation_version = request.conversation_version
            workflow.updated_at = datetime.now(UTC)
            session.add(
                WorkflowResumeEventRecord(
                    id=request.resume_event_id,
                    organization_id=principal.organization_id,
                    workflow_id=workflow.id,
                    payload_sha256=payload_sha256,
                    state="CLAIMED",
                    claimed_at=workflow.updated_at,
                )
            )
        return ResumeClaim(ResumeClaimStatus.CLAIMED, self._workflow(workflow))

    async def _cancel_for_human_takeover(
        self, principal: Principal, workflow_id: uuid.UUID
    ) -> bool:
        cancelled = False
        async with self._sessions() as session, session.begin():
            await self._require_permission(session, principal, Permission.CONVERSATION_MANAGE)
            row = await session.scalar(
                select(ConversationWorkflowRecord)
                .where(
                    ConversationWorkflowRecord.id == workflow_id,
                    ConversationWorkflowRecord.organization_id == principal.organization_id,
                )
                .with_for_update()
            )
            if row is None:
                return False
            mode = await session.scalar(
                select(ConversationRecord.mode).where(
                    ConversationRecord.id == row.conversation_id,
                    ConversationRecord.organization_id == row.organization_id,
                )
            )
            if mode != ConversationMode.AI_DRAFT_ONLY.value:
                row.status = WorkflowStatus.CANCELLED.value
                row.stage = WorkflowStage.ESCALATED.value
                row.last_error_code = "AI_WORKFLOW_HUMAN_CONTROLLED"
                row.updated_at = datetime.now(UTC)
                cancelled = True
        return cancelled

    async def mark_resume_applied(self, workflow_id: uuid.UUID, resume_event_id: uuid.UUID) -> None:
        async with self._sessions() as session, session.begin():
            event = await session.scalar(
                select(WorkflowResumeEventRecord)
                .where(
                    WorkflowResumeEventRecord.id == resume_event_id,
                    WorkflowResumeEventRecord.workflow_id == workflow_id,
                )
                .with_for_update()
            )
            if event is None:
                raise ApplicationError(
                    "AI_RESUME_EVENT_NOT_FOUND", "The resume event was not found.", 404
                )
            if event.state != "APPLIED":
                event.state = "APPLIED"
                event.applied_at = datetime.now(UTC)

    async def sync_state(
        self,
        workflow_id: uuid.UUID,
        workflow_version: int,
        stage: WorkflowStage,
        status: WorkflowStatus,
        checkpoint_id: str | None,
        last_error_code: str | None,
    ) -> None:
        async with self._sessions() as session, session.begin():
            row = await session.scalar(
                select(ConversationWorkflowRecord)
                .where(ConversationWorkflowRecord.id == workflow_id)
                .with_for_update()
            )
            if row is None:
                raise ApplicationError("AI_WORKFLOW_NOT_FOUND", "The workflow was not found.", 404)
            if row.workflow_version != workflow_version:
                raise ApplicationError(
                    "AI_WORKFLOW_STALE", "The workflow checkpoint is stale.", 409
                )
            row.stage = stage.value
            row.status = status.value
            row.checkpoint_id = checkpoint_id
            row.last_error_code = last_error_code
            row.updated_at = datetime.now(UTC)

    async def authorize_tool(self, context: ToolExecutionContext) -> None:
        self._authenticate(context.principal, context.organization_id)
        async with self._sessions() as session:
            await self._require_permission(
                session, context.principal, Permission.CONVERSATION_MANAGE
            )
            workflow = await session.scalar(
                select(ConversationWorkflowRecord).where(
                    ConversationWorkflowRecord.id == context.workflow_id,
                    ConversationWorkflowRecord.organization_id == context.organization_id,
                    ConversationWorkflowRecord.conversation_id == context.conversation_id,
                    ConversationWorkflowRecord.workflow_version == context.workflow_version,
                    ConversationWorkflowRecord.conversation_version == context.conversation_version,
                    ConversationWorkflowRecord.status.in_(("ACTIVE", "PAUSED")),
                )
            )
            conversation = await session.scalar(
                select(ConversationRecord).where(
                    ConversationRecord.id == context.conversation_id,
                    ConversationRecord.organization_id == context.organization_id,
                    ConversationRecord.version == context.conversation_version,
                    ConversationRecord.mode == ConversationMode.AI_DRAFT_ONLY.value,
                )
            )
            if workflow is None or conversation is None:
                raise ApplicationError("AI_TOOL_SCOPE_STALE", "The AI tool scope is stale.", 409)

    async def _require_permission(
        self, session, principal: Principal, permission: Permission
    ) -> None:
        allowed = await session.scalar(
            select(
                exists()
                .select_from(RoleAssignmentRecord)
                .join(
                    RolePermissionRecord,
                    RolePermissionRecord.role_id == RoleAssignmentRecord.role_id,
                )
                .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
                .join(UserRecord, UserRecord.id == RoleAssignmentRecord.user_id)
                .where(
                    RoleAssignmentRecord.organization_id == principal.organization_id,
                    RoleAssignmentRecord.user_id == principal.user_id,
                    RoleAssignmentRecord.revoked_at.is_(None),
                    UserRecord.disabled_at.is_(None),
                    PermissionRecord.code == permission.value,
                )
            )
        )
        if not allowed:
            raise permission_denied()

    def _authenticate(self, principal: Principal, organization_id: uuid.UUID) -> None:
        if principal.organization_id != organization_id or principal.expires_at <= datetime.now(
            UTC
        ):
            raise ApplicationError(
                "AI_WORKFLOW_UNAUTHORIZED", "The workflow request is unauthorized.", 401
            )

    def _require_draft_conversation(
        self, conversation: ConversationRecord | None, expected_version: int
    ) -> None:
        if conversation is None:
            raise ApplicationError("CONVERSATION_NOT_FOUND", "The conversation was not found.", 404)
        if conversation.mode != ConversationMode.AI_DRAFT_ONLY.value:
            raise ApplicationError(
                "AI_WORKFLOW_HUMAN_CONTROLLED",
                "The conversation is not controlled by the draft workflow.",
                409,
            )
        if conversation.version != expected_version:
            raise ApplicationError("AI_WORKFLOW_STALE", "The workflow checkpoint is stale.", 409)

    def _workflow(self, row: ConversationWorkflowRecord) -> WorkflowRecord:
        return WorkflowRecord(
            id=row.id,
            organization_id=row.organization_id,
            conversation_id=row.conversation_id,
            conversation_version=row.conversation_version,
            workflow_version=row.workflow_version,
            thread_id=row.thread_id,
            stage=WorkflowStage(row.stage),
            status=WorkflowStatus(row.status),
        )
