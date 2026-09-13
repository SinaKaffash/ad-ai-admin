"""Add explicit channel packages and their aliases/members."""

import sqlalchemy as sa
from alembic import op


revision = "0018_channel_packages"
down_revision = "0017_llm_first_orchestration"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_channels_id_org_account", "channels", ["id", "organization_id", "account_id"]
    )
    op.create_table(
        "channel_packages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("normalized_name", sa.String(160), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="ACTIVE"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("id", "organization_id", "account_id"),
        sa.UniqueConstraint("organization_id", "account_id", "normalized_name"),
        sa.CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_package_state"),
    )
    op.create_index(
        "ix_packages_org_account", "channel_packages", ["organization_id", "account_id"]
    )
    op.create_table(
        "channel_package_aliases",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.String(160), nullable=False),
        sa.Column("normalized_alias", sa.String(160), nullable=False),
        sa.ForeignKeyConstraint(
            ["package_id", "organization_id", "account_id"],
            [
                "channel_packages.id",
                "channel_packages.organization_id",
                "channel_packages.account_id",
            ],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("organization_id", "account_id", "normalized_alias"),
    )
    op.create_table(
        "channel_package_members",
        sa.Column("package_id", sa.Uuid(), primary_key=True),
        sa.Column("channel_id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["package_id", "organization_id", "account_id"],
            [
                "channel_packages.id",
                "channel_packages.organization_id",
                "channel_packages.account_id",
            ],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["channel_id", "organization_id", "account_id"],
            ["channels.id", "channels.organization_id", "channels.account_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("package_id", "position"),
    )


def downgrade():
    op.drop_table("channel_package_members")
    op.drop_table("channel_package_aliases")
    op.drop_index("ix_packages_org_account", table_name="channel_packages")
    op.drop_table("channel_packages")
    op.drop_constraint("uq_channels_id_org_account", "channels", type_="unique")
