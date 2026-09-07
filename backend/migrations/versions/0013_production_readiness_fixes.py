"""Add durable detection for interrupted AI sends.

Revision ID: 0013_production_readiness
Revises: 0012_transactional_publishing
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_production_readiness"
down_revision: str | None = "0012_transactional_publishing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pending_ai_responses",
        sa.Column("sending_started_at", sa.DateTime(timezone=True)),
    )
    op.execute("UPDATE pending_ai_responses SET sending_started_at = now() WHERE state = 'SENDING'")
    op.create_index(
        "ix_pending_ai_responses_sending",
        "pending_ai_responses",
        ["state", "sending_started_at"],
        postgresql_where=sa.text("state = 'SENDING'"),
    )


def downgrade() -> None:
    op.drop_index("ix_pending_ai_responses_sending", table_name="pending_ai_responses")
    op.drop_column("pending_ai_responses", "sending_started_at")
