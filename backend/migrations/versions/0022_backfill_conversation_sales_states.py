"""Backfill initial sales state for conversations created before discovery state.

Revision ID: 0022_backfill_sales_state
Revises: 0021_conversation_sales_states
"""

import uuid

import sqlalchemy as sa
from alembic import op


revision = "0022_backfill_sales_state"
down_revision = "0021_conversation_sales_states"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    conversations = bind.execute(
        sa.text(
            "SELECT id, organization_id, created_at, updated_at "
            "FROM messaging_conversations"
        )
    ).mappings()
    statement = sa.text(
        "INSERT INTO conversation_sales_states ("
        "id, organization_id, conversation_id, phase, customer_has_business_intent, "
        "sales_stage, requirements, version, created_at, updated_at"
        ") VALUES ("
        ":id, :organization_id, :conversation_id, 'social_opening', false, "
        "'SOCIAL_OPENING', CAST(:requirements AS jsonb), 1, :created_at, :updated_at"
        ") ON CONFLICT (conversation_id, organization_id) DO NOTHING"
    )
    for conversation in conversations:
        bind.execute(
            statement,
            {
                "id": uuid.uuid4(),
                "organization_id": conversation["organization_id"],
                "conversation_id": conversation["id"],
                "requirements": (
                    '{"advertising":false,"business_type":null,"channel":null,'
                    '"date":null,"time":null,"placement_type":null,"creative":null}'
                ),
                "created_at": conversation["created_at"],
                "updated_at": conversation["updated_at"],
            },
        )


def downgrade() -> None:
    # Existing rows and rows created by this migration are intentionally
    # indistinguishable; deleting them would destroy valid production state.
    pass
