"""Versioned public catalog content and immutable plan supersession."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0014_catalog_workspace"
down_revision = "0013_production_readiness"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "catalog_content",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", UUID(as_uuid=True), nullable=False),
        sa.Column("channel_id", UUID(as_uuid=True)),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("internal_notes", sa.Text(), nullable=False),
        sa.UniqueConstraint("id", "organization_id"),
        sa.ForeignKeyConstraint(
            ["channel_id", "organization_id"], ["channels.id", "channels.organization_id"]
        ),
        sa.CheckConstraint("kind IN ('PROFILE','FAQ','POLICY')", name="ck_content_kind"),
    )
    op.create_index(
        "uq_channel_profile",
        "catalog_content",
        ["channel_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'PROFILE'"),
    )
    op.create_table(
        "catalog_content_versions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", UUID(as_uuid=True), nullable=False),
        sa.Column("content_id", UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("content_id", "version"),
        sa.ForeignKeyConstraint(
            ["content_id", "organization_id"],
            ["catalog_content.id", "catalog_content.organization_id"],
        ),
        sa.CheckConstraint("state IN ('DRAFT','PUBLISHED')", name="ck_content_version_state"),
    )
    op.create_index(
        "uq_content_draft",
        "catalog_content_versions",
        ["content_id"],
        unique=True,
        postgresql_where=sa.text("state = 'DRAFT'"),
    )
    op.create_table(
        "plan_supersessions",
        sa.Column("version_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", UUID(as_uuid=True), nullable=False),
        sa.Column("replacement_id", UUID(as_uuid=True), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id", "organization_id"],
            ["advertising_plan_versions.id", "advertising_plan_versions.organization_id"],
        ),
        sa.ForeignKeyConstraint(
            ["replacement_id", "organization_id"],
            ["advertising_plan_versions.id", "advertising_plan_versions.organization_id"],
        ),
    )
    op.create_table(
        "catalog_commands",
        sa.Column("organization_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("key", sa.String(160), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("result", JSONB(), nullable=False),
    )


def downgrade():
    op.drop_table("catalog_commands")
    op.drop_table("plan_supersessions")
    op.drop_table("catalog_content_versions")
    op.drop_table("catalog_content")
