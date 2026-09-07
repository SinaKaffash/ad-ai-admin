"""Add unified inbox projections, modes, assignments, notes, and AI send guards.

Revision ID: 0006_unified_inbox
Revises: 0005_telegram_business_messaging
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_unified_inbox"
down_revision: str | None = "0005_telegram_business_messaging"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("external_user_id", sa.BigInteger(), nullable=False),
        sa.Column("display_name", sa.String(160)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("id", "account_id", "organization_id"),
        sa.UniqueConstraint("account_id", "external_user_id"),
    )
    op.add_column("messaging_conversations", sa.Column("customer_id", sa.UUID()))
    op.add_column(
        "messaging_conversations",
        sa.Column("mode", sa.String(24), server_default="AI_ACTIVE", nullable=False),
    )
    op.add_column(
        "messaging_conversations",
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
    )
    op.create_check_constraint(
        "ck_conversations_mode",
        "messaging_conversations",
        "mode IN ('AI_ACTIVE', 'AI_DRAFT_ONLY', 'HUMAN_ACTIVE', 'PAUSED', 'CLOSED')",
    )
    op.create_foreign_key(
        "fk_conversation_customer_org",
        "messaging_conversations",
        "customers",
        ["customer_id", "account_id", "organization_id"],
        ["id", "account_id", "organization_id"],
        ondelete="RESTRICT",
    )
    op.create_table(
        "conversation_assignments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("assigned_by_user_id", sa.UUID(), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assigned_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_conversation_assignment_active",
        "conversation_assignments",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.create_table(
        "conversation_reads",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("organization_id", "conversation_id", "user_id"),
    )
    op.create_table(
        "conversation_internal_notes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("author_user_id", sa.UUID(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("allow_in_model_context", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_unique_constraint(
        "uq_message_conversation_organization",
        "messages",
        ["id", "conversation_id", "organization_id"],
    )
    op.create_table(
        "pending_ai_responses",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("generated_for_version", sa.BigInteger(), nullable=False),
        sa.Column("source_message_id", sa.UUID(), nullable=False),
        sa.Column("source_message_revision", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "state IN ('PENDING', 'SENDING', 'SENT', 'CANCELLED', 'STALE')",
            name="ck_pending_ai_response_state",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_message_id", "conversation_id", "organization_id"],
            ["messages.id", "messages.conversation_id", "messages.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_pending_ai_responses_due",
        "pending_ai_responses",
        ["state", "not_before"],
    )


def downgrade() -> None:
    op.drop_index("ix_pending_ai_responses_due", table_name="pending_ai_responses")
    op.drop_table("pending_ai_responses")
    op.drop_constraint("uq_message_conversation_organization", "messages", type_="unique")
    op.drop_table("conversation_internal_notes")
    op.drop_table("conversation_reads")
    op.drop_index("uq_conversation_assignment_active", table_name="conversation_assignments")
    op.drop_table("conversation_assignments")
    op.drop_constraint(
        "fk_conversation_customer_org", "messaging_conversations", type_="foreignkey"
    )
    op.drop_constraint("ck_conversations_mode", "messaging_conversations", type_="check")
    op.drop_column("messaging_conversations", "version")
    op.drop_column("messaging_conversations", "mode")
    op.drop_column("messaging_conversations", "customer_id")
    op.drop_table("customers")
