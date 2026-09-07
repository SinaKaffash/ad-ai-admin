"""Add immutable prompts and safe draft-decision traces.

Revision ID: 0009_structured_ai_runtime
Revises: 0008_commercial_workflow
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_structured_ai_runtime"
down_revision: str | None = "0008_commercial_workflow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_prompt_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("prompt_key", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_ai_prompt_version_positive"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("organization_id", "prompt_key", "version"),
    )
    op.execute(
        """
        CREATE FUNCTION prevent_ai_prompt_registry_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'AI prompt registry records are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_ai_prompt_versions_immutable
        BEFORE UPDATE OR DELETE ON ai_prompt_versions
        FOR EACH ROW EXECUTE FUNCTION prevent_ai_prompt_registry_mutation()
        """
    )
    op.create_table(
        "ai_prompt_activations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("prompt_version_id", sa.UUID(), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("supersedes_activation_id", sa.UUID()),
        sa.Column("rollback_of_activation_id", sa.UUID()),
        sa.Column("rollback_reason", sa.String(500)),
        sa.CheckConstraint(
            "(rollback_of_activation_id IS NULL) = (rollback_reason IS NULL)",
            name="ck_ai_prompt_activation_rollback_metadata",
        ),
        sa.ForeignKeyConstraint(
            ["prompt_version_id", "organization_id"],
            ["ai_prompt_versions.id", "ai_prompt_versions.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_activation_id", "organization_id"],
            ["ai_prompt_activations.id", "ai_prompt_activations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["rollback_of_activation_id", "organization_id"],
            ["ai_prompt_activations.id", "ai_prompt_activations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
    )
    op.create_index(
        "ix_ai_prompt_activation_lookup",
        "ai_prompt_activations",
        ["organization_id", "activated_at"],
    )
    op.execute(
        """
        CREATE TRIGGER trg_ai_prompt_activations_immutable
        BEFORE UPDATE OR DELETE ON ai_prompt_activations
        FOR EACH ROW EXECUTE FUNCTION prevent_ai_prompt_registry_mutation()
        """
    )
    op.create_table(
        "ai_decision_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("conversation_version", sa.BigInteger(), nullable=False),
        sa.Column("prompt_version_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("model", sa.String(160), nullable=False),
        sa.Column("config_version", sa.String(80), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("requested_tool", sa.String(80)),
        sa.Column("next_action", sa.String(80)),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.Column("context_sha256", sa.String(64), nullable=False),
        sa.Column("decision_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("safe_error_code", sa.String(80)),
        sa.Column("safe_error_type", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("conversation_version > 0", name="ck_ai_run_conversation_version"),
        sa.CheckConstraint("latency_ms >= 0", name="ck_ai_run_latency"),
        sa.CheckConstraint("input_tokens >= 0 AND output_tokens >= 0", name="ck_ai_run_tokens"),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["prompt_version_id", "organization_id"],
            ["ai_prompt_versions.id", "ai_prompt_versions.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ai_decision_runs_conversation",
        "ai_decision_runs",
        ["organization_id", "conversation_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_ai_decision_runs_conversation", table_name="ai_decision_runs")
    op.drop_table("ai_decision_runs")
    op.drop_index("ix_ai_prompt_activation_lookup", table_name="ai_prompt_activations")
    op.drop_table("ai_prompt_activations")
    op.drop_table("ai_prompt_versions")
    op.execute("DROP FUNCTION prevent_ai_prompt_registry_mutation()")
