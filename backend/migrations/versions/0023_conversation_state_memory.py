"""Add structured durable memory to conversation sales states.

Revision ID: 0023_conversation_state_memory
Revises: 0022_backfill_sales_state
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0023_conversation_state_memory"
down_revision = "0022_backfill_sales_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_sales_states",
        sa.Column("state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.execute(
        """
        UPDATE conversation_sales_states
        SET state = jsonb_build_object(
          'customer_profile', jsonb_build_object(
            'business_category', NULL,
            'business_description', requirements->'business_type',
            'products', '[]'::jsonb
          ),
          'campaign', requirements,
          'commercial', jsonb_build_object(
            'asked_for_tariff', false, 'tariff_answered', false,
            'asked_for_metrics', false, 'asked_for_discount', false,
            'asked_for_quotation', false
          ),
          'conversation', jsonb_build_object(
            'current_intent', intent,
            'stage', sales_stage
          )
        )
        WHERE state IS NULL
        """
    )
    op.alter_column("conversation_sales_states", "state", nullable=False)


def downgrade() -> None:
    op.drop_column("conversation_sales_states", "state")
