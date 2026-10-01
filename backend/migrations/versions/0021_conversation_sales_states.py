"""Persist deterministic advertising-discovery state per conversation.

Revision ID: 0021_conversation_sales_states
Revises: 0020_telegram_receipt_origin
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0021_conversation_sales_states"
down_revision = "0020_telegram_receipt_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversation_sales_states",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("phase", sa.String(32), nullable=False, server_default="social_opening"),
        sa.Column("customer_has_business_intent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sales_stage", sa.String(32), nullable=False, server_default="SOCIAL_OPENING"),
        sa.Column("intent", sa.String(64)),
        sa.Column("requirements", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_message_id", sa.Uuid()),
        sa.Column("last_message_revision", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("conversation_id", "organization_id", name="uq_conversation_sales_state"),
        sa.CheckConstraint("phase IN ('social_opening', 'discovery')", name="ck_sales_state_phase"),
        sa.CheckConstraint("sales_stage IN ('SOCIAL_OPENING', 'DISCOVERY')", name="ck_sales_state_stage"),
    )
    op.alter_column("conversation_sales_states", "phase", server_default=None)
    op.alter_column("conversation_sales_states", "customer_has_business_intent", server_default=None)
    op.alter_column("conversation_sales_states", "sales_stage", server_default=None)
    op.alter_column("conversation_sales_states", "requirements", server_default=None)
    op.alter_column("conversation_sales_states", "version", server_default=None)


def downgrade() -> None:
    op.drop_table("conversation_sales_states")
