"""Add durable customer creative eligibility gates.

Revision ID: 0019_customer_creative_gate
Revises: 0018_channel_packages
"""

import sqlalchemy as sa
from alembic import op


revision = "0019_customer_creative_gate"
down_revision = "0018_channel_packages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customer_creative_gates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False, server_default="NEW"),
        sa.Column("deferred_message_id", sa.Uuid()),
        sa.Column("deferred_revision", sa.Integer()),
        sa.Column("reviewed_message_id", sa.Uuid()),
        sa.Column("reviewer_user_id", sa.Uuid()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('NEW', 'AWAITING_CREATIVE', 'EXEMPT', 'ELIGIBLE', "
            "'PENDING_MANUAL_REVIEW', 'REJECTED')",
            name="ck_creative_gate_state",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["customer_id", "account_id", "organization_id"],
            ["customers.id", "customers.account_id", "customers.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["deferred_message_id", "organization_id"],
            ["messages.id", "messages.organization_id"], ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_message_id", "organization_id"],
            ["messages.id", "messages.organization_id"], ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("organization_id", "account_id", "customer_id", name="uq_creative_gate_customer"),
    )
    op.create_index("ix_creative_gate_review", "customer_creative_gates", ["organization_id", "state"])


def downgrade() -> None:
    op.drop_index("ix_creative_gate_review", table_name="customer_creative_gates")
    op.drop_table("customer_creative_gates")
