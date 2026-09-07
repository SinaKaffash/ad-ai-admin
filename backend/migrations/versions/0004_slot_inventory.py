"""Add PostgreSQL-authoritative slot inventory.

Revision ID: 0004_slot_inventory
Revises: 0003_channel_catalog
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_slot_inventory"
down_revision: str | None = "0003_channel_catalog"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inventory_slots",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("channel_id", sa.UUID(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("ends_at > starts_at", name="ck_inventory_slots_interval"),
        sa.CheckConstraint("state IN ('OPEN', 'RETIRED')", name="ck_inventory_slots_state"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("organization_id", "channel_id", "starts_at", "ends_at"),
    )
    op.create_index(
        "ix_inventory_slots_search",
        "inventory_slots",
        ["organization_id", "channel_id", "starts_at", "ends_at"],
    )
    op.create_table(
        "slot_holds",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("slot_id", sa.UUID(), nullable=False),
        sa.Column("holder_reference", sa.UUID(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.Column("converted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "state IN ('ACTIVE', 'RELEASED', 'EXPIRED', 'CONVERTED')", name="ck_slot_holds_state"
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("organization_id", "idempotency_key"),
    )
    op.create_index("ix_slot_holds_expiry", "slot_holds", ["state", "expires_at"])
    op.create_table(
        "slot_reservations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("slot_id", sa.UUID(), nullable=False),
        sa.Column("hold_id", sa.UUID(), nullable=False),
        sa.Column("holder_reference", sa.UUID(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("state IN ('ACTIVE', 'CANCELLED')", name="ck_slot_reservations_state"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["hold_id", "organization_id"],
            ["slot_holds.id", "slot_holds.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("hold_id"),
        sa.UniqueConstraint("organization_id", "idempotency_key"),
    )
    op.create_table(
        "slot_blocks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("slot_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("state IN ('ACTIVE', 'RELEASED')", name="ck_slot_blocks_state"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id"),
        sa.UniqueConstraint("organization_id", "idempotency_key"),
    )
    op.create_table(
        "slot_claims",
        sa.Column("slot_id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("claim_type", sa.String(16), nullable=False),
        sa.Column("claim_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "claim_type IN ('HOLD', 'RESERVATION', 'BLOCK')", name="ck_slot_claims_type"
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["slot_id", "organization_id"],
            ["inventory_slots.id", "inventory_slots.organization_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("slot_id"),
        sa.UniqueConstraint("organization_id", "claim_type", "claim_id"),
    )


def downgrade() -> None:
    op.drop_table("slot_claims")
    op.drop_table("slot_blocks")
    op.drop_table("slot_reservations")
    op.drop_index("ix_slot_holds_expiry", table_name="slot_holds")
    op.drop_table("slot_holds")
    op.drop_index("ix_inventory_slots_search", table_name="inventory_slots")
    op.drop_table("inventory_slots")
