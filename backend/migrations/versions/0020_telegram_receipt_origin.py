"""Retain Telegram media references and customer receipt origin.

Revision ID: 0020_telegram_receipt_origin
Revises: 0019_customer_creative_gate
"""

import sqlalchemy as sa
from alembic import op


revision = "0020_telegram_receipt_origin"
down_revision = "0019_customer_creative_gate"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("message_revisions", sa.Column("media_file_id", sa.String(512)))
    op.alter_column("payment_receipts", "uploaded_by_user_id", nullable=True)
    op.add_column("payment_receipts", sa.Column("source_message_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_receipt_source_message", "payment_receipts", "messages",
        ["source_message_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index(
        "uq_receipt_source_message", "payment_receipts",
        ["organization_id", "source_message_id"], unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_receipt_source_message", table_name="payment_receipts")
    op.drop_constraint("fk_receipt_source_message", "payment_receipts", type_="foreignkey")
    op.drop_column("payment_receipts", "source_message_id")
    op.alter_column("payment_receipts", "uploaded_by_user_id", nullable=False)
    op.drop_column("message_revisions", "media_file_id")
