"""Add organization-owned channels and versioned catalog.

Revision ID: 0003_channel_catalog
Revises: 0002_identity_rbac
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_channel_catalog"
down_revision: str | None = "0002_identity_rbac"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "messaging_accounts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_accounts_state"),
        sa.CheckConstraint("platform = 'TELEGRAM_BUSINESS'", name="ck_accounts_platform"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
    )
    op.create_table(
        "channels",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_channels_state"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
    )
    op.create_index("ix_channels_org_account", "channels", ["organization_id", "account_id"])
    op.create_table(
        "advertising_plans",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("channel_id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_plans_state"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("organization_id", "channel_id", "code"),
    )
    op.create_table(
        "advertising_plan_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("description", sa.String(2000)),
        sa.Column("price_minor_units", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("price_minor_units >= 0", name="ck_plan_version_price_nonnegative"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_plan_version_currency"),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name="ck_plan_version_validity"
        ),
        sa.CheckConstraint("state IN ('DRAFT', 'PUBLISHED')", name="ck_plan_version_state"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["plan_id", "organization_id"],
            ["advertising_plans.id", "advertising_plans.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("plan_id", "version_number"),
    )
    op.create_index(
        "uq_plan_one_draft",
        "advertising_plan_versions",
        ["plan_id"],
        unique=True,
        postgresql_where=sa.text("state = 'DRAFT'"),
    )
    op.create_table(
        "plan_eligibility_rules",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("plan_version_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("operator", sa.String(16), nullable=False),
        sa.CheckConstraint(
            "operator IN ('EQUALS', 'IN', 'GTE', 'LTE')", name="ck_eligibility_operator"
        ),
        sa.ForeignKeyConstraint(
            ["plan_version_id"], ["advertising_plan_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_version_id", "key"),
    )
    op.create_table(
        "plan_eligibility_rule_values",
        sa.Column("rule_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("value", sa.String(500), nullable=False),
        sa.ForeignKeyConstraint(["rule_id"], ["plan_eligibility_rules.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("rule_id", "position"),
    )
    op.create_table(
        "plan_content_constraints",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("plan_version_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("value", sa.String(500), nullable=False),
        sa.Column("unit", sa.String(32)),
        sa.ForeignKeyConstraint(
            ["plan_version_id"], ["advertising_plan_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_version_id", "key"),
    )


def downgrade() -> None:
    op.drop_table("plan_content_constraints")
    op.drop_table("plan_eligibility_rule_values")
    op.drop_table("plan_eligibility_rules")
    op.drop_index("uq_plan_one_draft", table_name="advertising_plan_versions")
    op.drop_table("advertising_plan_versions")
    op.drop_table("advertising_plans")
    op.drop_index("ix_channels_org_account", table_name="channels")
    op.drop_table("channels")
    op.drop_table("messaging_accounts")
