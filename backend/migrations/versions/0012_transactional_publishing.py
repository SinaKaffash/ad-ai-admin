"""Add transactional publishing handoff.

Revision ID: 0012_transactional_publishing
Revises: 0011_controlled_autonomy
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_transactional_publishing"
down_revision: str | None = "0011_controlled_autonomy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "advertisements",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("current_content_version_id", sa.UUID()),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('DRAFT','READY','CANCELLED')", name="ck_advertisement_state"),
        sa.ForeignKeyConstraint(
            ["order_id", "organization_id"],
            ["orders.id", "orders.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("organization_id", "order_id"),
        sa.UniqueConstraint("organization_id", "idempotency_key"),
    )
    op.create_table(
        "advertisement_content_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("advertisement_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("body", postgresql.JSONB(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by_user_id", sa.UUID()),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("state IN ('DRAFT','APPROVED','REVOKED')", name="ck_ad_content_state"),
        sa.ForeignKeyConstraint(
            ["advertisement_id", "organization_id"],
            ["advertisements.id", "advertisements.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("advertisement_id", "version"),
        sa.UniqueConstraint("organization_id", "idempotency_key"),
    )
    op.create_foreign_key(
        "fk_advertisement_current_content",
        "advertisements",
        "advertisement_content_versions",
        ["current_content_version_id", "organization_id"],
        ["id", "organization_id"],
        ondelete="RESTRICT",
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_table(
        "publication_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("advertisement_id", sa.UUID(), nullable=False),
        sa.Column("channel_id", sa.UUID(), nullable=False),
        sa.Column("reservation_id", sa.UUID(), nullable=False),
        sa.Column("content_version_id", sa.UUID(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("delivery_mode", sa.String(16), nullable=False),
        sa.Column("readiness_evidence", postgresql.JSONB(), nullable=False),
        sa.Column("readiness_version", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("external_publication_id", sa.String(200)),
        sa.Column("last_error_code", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('PENDING','PUBLISHING','RETRY_WAIT','RECONCILING',"
            "'PUBLISHED','CANCELLED','DEAD_LETTER')",
            name="ck_publication_job_state",
        ),
        sa.CheckConstraint(
            "delivery_mode IN ('SANDBOX','PRODUCTION')", name="ck_publication_delivery_mode"
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND max_attempts > 0", name="ck_publication_attempts"
        ),
        sa.ForeignKeyConstraint(
            ["advertisement_id", "organization_id"],
            ["advertisements.id", "advertisements.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["content_version_id", "organization_id"],
            ["advertisement_content_versions.id", "advertisement_content_versions.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reservation_id", "organization_id"],
            ["slot_reservations.id", "slot_reservations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("advertisement_id", "channel_id"),
    )
    op.create_index("ix_publication_jobs_due", "publication_jobs", ["state", "next_attempt_at"])
    op.create_table(
        "publication_attempts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(80)),
        sa.Column("external_publication_id", sa.String(200)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "outcome IN ('STARTED','SUCCEEDED','TRANSIENT','PERMANENT','AMBIGUOUS','NOT_FOUND')",
            name="ck_publication_attempt_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["job_id", "organization_id"],
            ["publication_jobs.id", "publication_jobs.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "attempt_number"),
    )
    op.create_table(
        "publication_transitions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("from_state", sa.String(20)),
        sa.Column("to_state", sa.String(20), nullable=False),
        sa.Column("actor_user_id", sa.UUID()),
        sa.Column("reason", sa.Text()),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id", "organization_id"],
            ["publication_jobs.id", "publication_jobs.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "publishing_outbox",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("topic", sa.String(80), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idempotency_key", sa.String(180), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dispatched_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("state IN ('PENDING','DISPATCHED')", name="ck_publishing_outbox_state"),
        sa.ForeignKeyConstraint(
            ["job_id", "organization_id"],
            ["publication_jobs.id", "publication_jobs.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "idempotency_key"),
    )
    op.create_index("ix_publishing_outbox_due", "publishing_outbox", ["state", "available_at"])


def downgrade() -> None:
    op.drop_index("ix_publishing_outbox_due", table_name="publishing_outbox")
    op.drop_table("publishing_outbox")
    op.drop_table("publication_transitions")
    op.drop_table("publication_attempts")
    op.drop_index("ix_publication_jobs_due", table_name="publication_jobs")
    op.drop_table("publication_jobs")
    op.drop_constraint("fk_advertisement_current_content", "advertisements", type_="foreignkey")
    op.drop_table("advertisement_content_versions")
    op.drop_table("advertisements")
