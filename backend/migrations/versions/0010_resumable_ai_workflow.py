"""Add resumable AI workflows and LangGraph PostgreSQL checkpoints.

Revision ID: 0010_resumable_ai_workflow
Revises: 0009_structured_ai_runtime
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_resumable_ai_workflow"
down_revision: str | None = "0009_structured_ai_runtime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "messaging_conversations",
        "mode",
        existing_type=sa.String(24),
        server_default="AI_DRAFT_ONLY",
        existing_nullable=False,
    )
    op.add_column("campaign_requirements", sa.Column("idempotency_key", sa.String(128)))
    op.add_column("campaign_requirements", sa.Column("request_hash", sa.String(64)))
    op.create_index(
        "uq_campaign_requirement_idempotency",
        "campaign_requirements",
        ["organization_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )

    op.create_table(
        "ai_conversation_workflows",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("conversation_version", sa.BigInteger(), nullable=False),
        sa.Column("workflow_version", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.String(80), nullable=False),
        sa.Column("stage", sa.String(40), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("checkpoint_id", sa.Text()),
        sa.Column("last_error_code", sa.String(80)),
        sa.Column("created_by_user_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("workflow_version > 0", name="ck_ai_workflow_version"),
        sa.CheckConstraint("conversation_version > 0", name="ck_ai_workflow_conversation_version"),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED', 'COMPLETED', 'ESCALATED', 'CANCELLED')",
            name="ck_ai_workflow_status",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("thread_id"),
    )
    op.create_index(
        "ix_ai_workflows_conversation",
        "ai_conversation_workflows",
        ["organization_id", "conversation_id", "updated_at"],
    )
    op.create_index(
        "uq_ai_workflow_active_conversation",
        "ai_conversation_workflows",
        ["organization_id", "conversation_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('ACTIVE', 'PAUSED')"),
    )
    op.create_table(
        "ai_workflow_resume_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("workflow_id", sa.UUID(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("state IN ('CLAIMED', 'APPLIED')", name="ck_ai_resume_event_state"),
        sa.ForeignKeyConstraint(
            ["workflow_id", "organization_id"],
            ["ai_conversation_workflows.id", "ai_conversation_workflows.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
    )

    # These are the v3.1.2 AsyncPostgresSaver tables. The migration ledger prevents runtime DDL.
    op.create_table("checkpoint_migrations", sa.Column("v", sa.Integer(), primary_key=True))
    op.create_table(
        "checkpoints",
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("checkpoint_ns", sa.Text(), nullable=False, server_default=""),
        sa.Column("checkpoint_id", sa.Text(), nullable=False),
        sa.Column("parent_checkpoint_id", sa.Text()),
        sa.Column("type", sa.Text()),
        sa.Column("checkpoint", postgresql.JSONB(), nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"], ["ai_conversation_workflows.thread_id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("thread_id", "checkpoint_ns", "checkpoint_id"),
    )
    op.create_table(
        "checkpoint_blobs",
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("checkpoint_ns", sa.Text(), nullable=False, server_default=""),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("blob", sa.LargeBinary()),
        sa.ForeignKeyConstraint(
            ["thread_id"], ["ai_conversation_workflows.thread_id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("thread_id", "checkpoint_ns", "channel", "version"),
    )
    op.create_table(
        "checkpoint_writes",
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("checkpoint_ns", sa.Text(), nullable=False, server_default=""),
        sa.Column("checkpoint_id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("type", sa.Text()),
        sa.Column("blob", sa.LargeBinary(), nullable=False),
        sa.Column("task_path", sa.Text(), nullable=False, server_default=""),
        sa.ForeignKeyConstraint(
            ["thread_id"], ["ai_conversation_workflows.thread_id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"),
    )
    op.create_index("checkpoints_thread_id_idx", "checkpoints", ["thread_id"])
    op.create_index("checkpoint_blobs_thread_id_idx", "checkpoint_blobs", ["thread_id"])
    op.create_index("checkpoint_writes_thread_id_idx", "checkpoint_writes", ["thread_id"])
    op.execute("INSERT INTO checkpoint_migrations (v) SELECT generate_series(0, 9)")


def downgrade() -> None:
    op.drop_index("checkpoint_writes_thread_id_idx", table_name="checkpoint_writes")
    op.drop_index("checkpoint_blobs_thread_id_idx", table_name="checkpoint_blobs")
    op.drop_index("checkpoints_thread_id_idx", table_name="checkpoints")
    op.drop_table("checkpoint_writes")
    op.drop_table("checkpoint_blobs")
    op.drop_table("checkpoints")
    op.drop_table("checkpoint_migrations")
    op.drop_table("ai_workflow_resume_events")
    op.drop_index("uq_ai_workflow_active_conversation", table_name="ai_conversation_workflows")
    op.drop_index("ix_ai_workflows_conversation", table_name="ai_conversation_workflows")
    op.drop_table("ai_conversation_workflows")
    op.drop_index("uq_campaign_requirement_idempotency", table_name="campaign_requirements")
    op.drop_column("campaign_requirements", "request_hash")
    op.drop_column("campaign_requirements", "idempotency_key")
    op.alter_column(
        "messaging_conversations",
        "mode",
        existing_type=sa.String(24),
        server_default="AI_ACTIVE",
        existing_nullable=False,
    )
