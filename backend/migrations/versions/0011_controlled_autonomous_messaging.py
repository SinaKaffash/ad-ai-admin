"""Add controlled autonomous messaging policy state and audit decisions.

Revision ID: 0011_controlled_autonomy
Revises: 0010_resumable_ai_workflow
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_controlled_autonomy"
down_revision: str | None = "0010_resumable_ai_workflow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column(
            "autonomous_messaging_enabled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(
        "messaging_accounts",
        sa.Column(
            "autonomous_messaging_enabled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(
        "messaging_accounts",
        sa.Column(
            "autonomous_rollout_percentage", sa.Integer(), server_default="0", nullable=False
        ),
    )
    op.create_check_constraint(
        "ck_accounts_autonomy_rollout",
        "messaging_accounts",
        "autonomous_rollout_percentage BETWEEN 0 AND 100",
    )
    op.create_table(
        "ai_autonomy_customer_allowlist",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id", "account_id", "organization_id"],
            ["customers.id", "customers.account_id", "customers.organization_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "account_id", "customer_id"),
    )
    op.create_table(
        "ai_autonomy_decisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("response_id", sa.UUID(), nullable=False),
        sa.Column("decision_run_id", sa.UUID(), nullable=False),
        sa.Column("policy_version", sa.String(40), nullable=False),
        sa.Column("intent", sa.String(48), nullable=False),
        sa.Column("risk_level", sa.String(16), nullable=False),
        sa.Column("confidence_millionths", sa.Integer(), nullable=False),
        sa.Column("disposition", sa.String(24), nullable=False),
        sa.Column("reason_codes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence_references", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rollout_bucket", sa.Integer(), nullable=False),
        sa.Column("model_latency_ms", sa.Integer(), nullable=False),
        sa.Column("model_cost_minor_units", sa.BigInteger(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "disposition IN ('auto_send', 'draft_only', 'human_review')",
            name="ck_ai_autonomy_disposition",
        ),
        sa.ForeignKeyConstraint(
            ["response_id", "organization_id"],
            ["pending_ai_responses.id", "pending_ai_responses.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "account_id", "organization_id"],
            ["customers.id", "customers.account_id", "customers.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["decision_run_id"], ["ai_decision_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("response_id"),
    )
    op.create_index(
        "ix_ai_autonomy_decisions_org_time",
        "ai_autonomy_decisions",
        ["organization_id", "decided_at"],
    )
    op.add_column("pending_ai_responses", sa.Column("autonomy_decision_id", sa.UUID()))
    op.create_foreign_key(
        "fk_pending_response_autonomy_decision",
        "pending_ai_responses",
        "ai_autonomy_decisions",
        ["autonomy_decision_id"],
        ["id"],
        ondelete="RESTRICT",
        deferrable=True,
        initially="DEFERRED",
    )
    op.drop_constraint("ck_pending_ai_response_state", "pending_ai_responses", type_="check")
    op.create_check_constraint(
        "ck_pending_ai_response_state",
        "pending_ai_responses",
        "state IN ('AWAITING_POLICY', 'DRAFT_ONLY', 'HUMAN_REVIEW', 'PENDING', "
        "'SENDING', 'SENT', 'CANCELLED', 'STALE', 'FAILED')",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE pending_ai_responses SET state = 'CANCELLED', "
        "cancellation_reason = 'AUTONOMY_SCHEMA_DOWNGRADE' "
        "WHERE state IN ('AWAITING_POLICY', 'DRAFT_ONLY', 'HUMAN_REVIEW')"
    )
    op.drop_constraint("ck_pending_ai_response_state", "pending_ai_responses", type_="check")
    op.create_check_constraint(
        "ck_pending_ai_response_state",
        "pending_ai_responses",
        "state IN ('PENDING', 'SENDING', 'SENT', 'CANCELLED', 'STALE', 'FAILED')",
    )
    op.drop_constraint(
        "fk_pending_response_autonomy_decision", "pending_ai_responses", type_="foreignkey"
    )
    op.drop_column("pending_ai_responses", "autonomy_decision_id")
    op.drop_index("ix_ai_autonomy_decisions_org_time", table_name="ai_autonomy_decisions")
    op.drop_table("ai_autonomy_decisions")
    op.drop_table("ai_autonomy_customer_allowlist")
    op.drop_constraint("ck_accounts_autonomy_rollout", "messaging_accounts", type_="check")
    op.drop_column("messaging_accounts", "autonomous_rollout_percentage")
    op.drop_column("messaging_accounts", "autonomous_messaging_enabled")
    op.drop_column("organizations", "autonomous_messaging_enabled")
