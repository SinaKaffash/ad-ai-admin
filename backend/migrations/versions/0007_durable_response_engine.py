"""Add durable inbound aggregation and delayed-response delivery state.

Revision ID: 0007_durable_response_engine
Revises: 0006_unified_inbox
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_durable_response_engine"
down_revision: str | None = "0006_unified_inbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_pending_ai_response_state", "pending_ai_responses", type_="check")
    op.create_check_constraint(
        "ck_pending_ai_response_state",
        "pending_ai_responses",
        "state IN ('PENDING', 'SENDING', 'SENT', 'CANCELLED', 'STALE', 'FAILED')",
    )
    op.add_column("pending_ai_responses", sa.Column("batch_id", sa.UUID()))
    op.add_column(
        "pending_ai_responses",
        sa.Column("intent_category", sa.String(32), server_default="GENERAL", nullable=False),
    )
    op.add_column(
        "pending_ai_responses",
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "pending_ai_responses",
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
    )
    op.add_column("pending_ai_responses", sa.Column("next_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("pending_ai_responses", sa.Column("cancellation_reason", sa.String(80)))
    op.add_column("pending_ai_responses", sa.Column("last_error_code", sa.String(80)))
    op.create_unique_constraint(
        "uq_pending_response_id_org", "pending_ai_responses", ["id", "organization_id"]
    )
    op.execute("UPDATE pending_ai_responses SET next_attempt_at = not_before")

    op.create_table(
        "conversation_processing_batches",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("first_received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("conversation_version", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "state IN ('OPEN', 'PROCESSING', 'COMPLETED', 'CANCELLED')",
            name="ck_processing_batch_state",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
    )
    op.create_index(
        "uq_processing_batch_open_conversation",
        "conversation_processing_batches",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("state = 'OPEN'"),
    )
    op.create_index(
        "ix_processing_batches_due",
        "conversation_processing_batches",
        ["state", "ready_at"],
    )
    op.create_table(
        "conversation_processing_batch_messages",
        sa.Column("batch_id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("message_revision", sa.Integer(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"], ["conversation_processing_batches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("batch_id", "message_id"),
        sa.UniqueConstraint("batch_id", "message_id"),
    )
    op.create_unique_constraint("uq_pending_response_batch", "pending_ai_responses", ["batch_id"])
    op.create_foreign_key(
        "fk_pending_response_batch",
        "pending_ai_responses",
        "conversation_processing_batches",
        ["batch_id", "organization_id"],
        ["id", "organization_id"],
        ondelete="RESTRICT",
    )
    op.create_table(
        "response_delivery_failures",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("response_id", sa.UUID(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(80), nullable=False),
        sa.Column("terminal", sa.Boolean(), nullable=False),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["response_id", "organization_id"],
            ["pending_ai_responses.id", "pending_ai_responses.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_response_failures_response", "response_delivery_failures", ["response_id", "failed_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_response_failures_response", table_name="response_delivery_failures")
    op.drop_table("response_delivery_failures")
    op.drop_constraint("fk_pending_response_batch", "pending_ai_responses", type_="foreignkey")
    op.drop_constraint("uq_pending_response_batch", "pending_ai_responses", type_="unique")
    op.drop_table("conversation_processing_batch_messages")
    op.drop_index("ix_processing_batches_due", table_name="conversation_processing_batches")
    op.drop_index(
        "uq_processing_batch_open_conversation", table_name="conversation_processing_batches"
    )
    op.drop_table("conversation_processing_batches")
    op.drop_constraint("uq_pending_response_id_org", "pending_ai_responses", type_="unique")
    for column in (
        "last_error_code",
        "cancellation_reason",
        "next_attempt_at",
        "max_attempts",
        "attempt_count",
        "intent_category",
        "batch_id",
    ):
        op.drop_column("pending_ai_responses", column)
    op.drop_constraint("ck_pending_ai_response_state", "pending_ai_responses", type_="check")
    op.create_check_constraint(
        "ck_pending_ai_response_state",
        "pending_ai_responses",
        "state IN ('PENDING', 'SENDING', 'SENT', 'CANCELLED', 'STALE')",
    )
