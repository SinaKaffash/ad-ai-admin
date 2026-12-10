"""Add auditable advertisement candidates.

Revision ID: 0024_advertisement_candidates
Revises: 0023_conversation_state_memory
"""

import sqlalchemy as sa
from alembic import op

revision = "0024_advertisement_candidates"
down_revision = "0023_conversation_state_memory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "advertisement_candidates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("source_message_id", sa.Uuid(), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("content_fingerprint", sa.String(64), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("validation_code", sa.String(80)),
        sa.Column("reviewer_user_id", sa.Uuid()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('SUBMITTED', 'PENDING_MANUAL_REVIEW', 'VALIDATED', 'REJECTED')",
            name="ck_advertisement_candidate_state",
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
        sa.ForeignKeyConstraint(["reviewer_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "organization_id",
            "source_message_id",
            "source_revision",
            name="uq_advertisement_candidate_source_revision",
        ),
    )
    op.create_index(
        "ix_advertisement_candidate_conversation_state",
        "advertisement_candidates",
        ["organization_id", "conversation_id", "state"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_advertisement_candidate_conversation_state",
        table_name="advertisement_candidates",
    )
    op.drop_table("advertisement_candidates")
