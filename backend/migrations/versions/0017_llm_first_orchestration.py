"""Persist the bounded lead plan associated with each customer writer run."""

import sqlalchemy as sa
from alembic import op


revision = "0017_llm_first_orchestration"
down_revision = "0016_ai_response_categories"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ai_decision_runs", sa.Column("orchestration_plan", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("ai_decision_runs", "orchestration_plan")
