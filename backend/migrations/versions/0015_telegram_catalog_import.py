"""Telegram catalog source metadata and import audit records."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0015_telegram_catalog_import"
down_revision = "0014_catalog_workspace"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("channels") as batch:
        batch.add_column(sa.Column("catalog_source_id", sa.String(64)))
        batch.add_column(sa.Column("telegram_username", sa.String(64)))
        batch.add_column(sa.Column("public_url", sa.String(200)))
        batch.add_column(sa.Column("category", sa.String(160)))
        batch.add_column(sa.Column("subscribers", sa.BigInteger()))
        batch.add_column(sa.Column("average_views", sa.BigInteger()))
        batch.add_column(sa.Column("source_page", sa.Integer()))
        batch.add_column(sa.Column("catalog_imported_at", sa.DateTime(timezone=True)))
    op.create_index("uq_channel_catalog_source", "channels", ["organization_id", "account_id", "catalog_source_id"], unique=True, postgresql_where=sa.text("catalog_source_id IS NOT NULL"))
    op.add_column("advertising_plan_versions", sa.Column("source_regular_price_minor_units", sa.BigInteger()))
    op.add_column("advertising_plan_versions", sa.Column("source_festival_price_minor_units", sa.BigInteger()))
    op.create_table("catalog_imports",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", UUID(as_uuid=True), nullable=False),
        sa.Column("account_id", UUID(as_uuid=True), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("channel_count", sa.Integer(), nullable=False),
        sa.Column("plan_count", sa.Integer(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "account_id", "source_digest"),
        sa.ForeignKeyConstraint(["account_id", "organization_id"], ["messaging_accounts.id", "messaging_accounts.organization_id"]),
    )


def downgrade():
    op.drop_table("catalog_imports")
    op.drop_column("advertising_plan_versions", "source_festival_price_minor_units")
    op.drop_column("advertising_plan_versions", "source_regular_price_minor_units")
    op.drop_index("uq_channel_catalog_source", table_name="channels")
    with op.batch_alter_table("channels") as batch:
        for name in ("catalog_imported_at", "source_page", "average_views", "subscribers", "category", "public_url", "telegram_username", "catalog_source_id"):
            batch.drop_column(name)
