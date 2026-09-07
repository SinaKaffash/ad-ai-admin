"""Add Telegram Business messaging persistence.

Revision ID: 0005_telegram_business_messaging
Revises: 0004_slot_inventory
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_telegram_business_messaging"
down_revision: str | None = "0004_slot_inventory"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messaging_accounts", sa.Column("bot_token_secret_ref", sa.String(255)))
    op.add_column("messaging_accounts", sa.Column("webhook_secret_digest", sa.String(64)))
    op.create_table(
        "telegram_business_connections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("external_connection_id", sa.String(256), nullable=False),
        sa.Column("business_user_id", sa.BigInteger()),
        sa.Column("user_chat_id", sa.BigInteger()),
        sa.Column("can_reply", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True)),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('ACTIVE', 'PENDING', 'REVOKED')", name="ck_tg_connection_state"
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("account_id", "external_connection_id"),
    )
    op.create_table(
        "messaging_conversations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("connection_id", sa.UUID(), nullable=False),
        sa.Column("external_chat_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_type", sa.String(32), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("latest_inbound_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('ACTIVE', 'CLOSED')", name="ck_conversations_state"),
        sa.ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["connection_id", "organization_id"],
            ["telegram_business_connections.id", "telegram_business_connections.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("account_id", "connection_id", "external_chat_id"),
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("external_message_id", sa.BigInteger(), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("external_sender_id", sa.BigInteger()),
        sa.Column("current_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "direction IN ('INBOUND', 'OUTBOUND', 'UNKNOWN')", name="ck_messages_direction"
        ),
        sa.CheckConstraint("platform = 'TELEGRAM_BUSINESS'", name="ck_messages_platform"),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint(
            "platform",
            "account_id",
            "conversation_id",
            "external_message_id",
            name="uq_external_message",
        ),
    )
    op.create_table(
        "message_revisions",
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text()),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("external_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("message_id", "revision_number"),
    )
    op.create_table(
        "telegram_webhook_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("update_id", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("external_connection_id", sa.String(256)),
        sa.Column("external_chat_id", sa.BigInteger()),
        sa.Column("external_message_ids", postgresql.JSONB(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("payload_size", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('PROCESSED', 'DUPLICATE')", name="ck_tg_events_status"),
        sa.ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "update_id", name="uq_tg_account_update"),
    )
    op.create_index(
        "ix_tg_events_received", "telegram_webhook_events", ["organization_id", "received_at"]
    )
    op.create_table(
        "outbound_message_attempts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("external_message_id", sa.BigInteger()),
        sa.Column("failure_code", sa.String(80)),
        sa.Column("correlation_id", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "state IN ('PENDING', 'SENT', 'FAILED', 'UNKNOWN', 'ESCALATED')",
            name="ck_outbound_attempt_state",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "organization_id"],
            ["messaging_conversations.id", "messaging_conversations.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "idempotency_key"),
    )


def downgrade() -> None:
    op.drop_table("outbound_message_attempts")
    op.drop_index("ix_tg_events_received", table_name="telegram_webhook_events")
    op.drop_table("telegram_webhook_events")
    op.drop_table("message_revisions")
    op.drop_table("messages")
    op.drop_table("messaging_conversations")
    op.drop_table("telegram_business_connections")
    op.drop_column("messaging_accounts", "webhook_secret_digest")
    op.drop_column("messaging_accounts", "bot_token_secret_ref")
