"""Persist customer-response category for AI troubleshooting."""

import sqlalchemy as sa
from alembic import op


revision = "0016_ai_response_categories"
down_revision = "0015_telegram_catalog_import"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ai_decision_runs",
        sa.Column("response_category", sa.String(40), nullable=False, server_default="model_reply"),
    )
    op.alter_column("ai_decision_runs", "response_category", server_default=None)


def downgrade():
    op.drop_column("ai_decision_runs", "response_category")
