# ruff: noqa: E501
"""Add the human-operated commercial workflow.

Revision ID: 0008_commercial_workflow
Revises: 0007_durable_response_engine
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_commercial_workflow"
down_revision: str | None = "0007_durable_response_engine"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    ddl = """
CREATE TABLE campaign_requirements (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
 conversation_id uuid, state varchar(16) NOT NULL, requirements jsonb NOT NULL,
 created_by_user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT, created_at timestamptz NOT NULL,
 UNIQUE(id, organization_id), CONSTRAINT ck_campaign_requirement_state CHECK(state IN ('READY','CANCELLED')),
 FOREIGN KEY(conversation_id, organization_id) REFERENCES messaging_conversations(id, organization_id) ON DELETE RESTRICT);
CREATE TABLE discount_requests (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, requirement_id uuid NOT NULL, state varchar(16) NOT NULL,
 requested_minor_units bigint NOT NULL, currency varchar(3) NOT NULL, request_reason text NOT NULL,
 requested_by_user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT, requested_at timestamptz NOT NULL,
 reviewer_id uuid REFERENCES users(id) ON DELETE RESTRICT, reviewed_at timestamptz, decision_reason text,
 idempotency_key varchar(128) NOT NULL, request_hash varchar(64) NOT NULL, UNIQUE(id, organization_id),
 UNIQUE(organization_id,idempotency_key), CONSTRAINT ck_discount_request_state CHECK(state IN ('PENDING','APPROVED','REJECTED')),
 CONSTRAINT ck_discount_amount_positive CHECK(requested_minor_units > 0),
 FOREIGN KEY(requirement_id,organization_id) REFERENCES campaign_requirements(id,organization_id) ON DELETE RESTRICT);
CREATE TABLE quotations (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, requirement_id uuid NOT NULL, discount_request_id uuid,
 state varchar(16) NOT NULL, currency varchar(3) NOT NULL, subtotal_minor_units bigint NOT NULL,
 discount_minor_units bigint NOT NULL, total_minor_units bigint NOT NULL, expires_at timestamptz NOT NULL,
 version integer NOT NULL, created_by_user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 created_at timestamptz NOT NULL, accepted_at timestamptz, idempotency_key varchar(128) NOT NULL, request_hash varchar(64) NOT NULL,
 UNIQUE(id,organization_id), UNIQUE(organization_id,idempotency_key), CONSTRAINT ck_quotation_state CHECK(state IN ('ISSUED','ACCEPTED','EXPIRED','CANCELLED')),
 CONSTRAINT ck_quotation_amounts CHECK(subtotal_minor_units >= discount_minor_units AND discount_minor_units >= 0),
 FOREIGN KEY(requirement_id,organization_id) REFERENCES campaign_requirements(id,organization_id) ON DELETE RESTRICT,
 FOREIGN KEY(discount_request_id,organization_id) REFERENCES discount_requests(id,organization_id) ON DELETE RESTRICT);
CREATE INDEX ix_quotations_org_state ON quotations(organization_id,state);
CREATE TABLE quotation_lines (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, quotation_id uuid NOT NULL, plan_version_id uuid NOT NULL,
 channel_id uuid NOT NULL, plan_name varchar(160) NOT NULL, price_minor_units bigint NOT NULL,
 discount_minor_units bigint NOT NULL, final_minor_units bigint NOT NULL, currency varchar(3) NOT NULL,
 UNIQUE(id,organization_id), UNIQUE(quotation_id,plan_version_id),
 FOREIGN KEY(quotation_id,organization_id) REFERENCES quotations(id,organization_id) ON DELETE RESTRICT,
 FOREIGN KEY(plan_version_id,organization_id) REFERENCES advertising_plan_versions(id,organization_id) ON DELETE RESTRICT,
 FOREIGN KEY(channel_id,organization_id) REFERENCES channels(id,organization_id) ON DELETE RESTRICT);
CREATE TABLE orders (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, quotation_id uuid NOT NULL UNIQUE, state varchar(32) NOT NULL,
 currency varchar(3) NOT NULL, expected_minor_units bigint NOT NULL, version integer NOT NULL,
 created_by_user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT, created_at timestamptz NOT NULL,
 updated_at timestamptz NOT NULL, idempotency_key varchar(128) NOT NULL, request_hash varchar(64) NOT NULL,
 UNIQUE(id,organization_id), UNIQUE(organization_id,idempotency_key),
 CONSTRAINT ck_order_state CHECK(state IN ('AWAITING_RECEIPT','PAYMENT_REVIEW','PAID_PENDING_APPROVAL','PARTIALLY_APPROVED','APPROVED','REJECTED')),
 FOREIGN KEY(quotation_id,organization_id) REFERENCES quotations(id,organization_id) ON DELETE RESTRICT);
CREATE INDEX ix_orders_org_state ON orders(organization_id,state);
CREATE TABLE order_lines (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, order_id uuid NOT NULL, quotation_line_id uuid NOT NULL,
 channel_id uuid NOT NULL, plan_version_id uuid NOT NULL, price_minor_units bigint NOT NULL,
 discount_minor_units bigint NOT NULL, final_minor_units bigint NOT NULL, currency varchar(3) NOT NULL,
 FOREIGN KEY(order_id,organization_id) REFERENCES orders(id,organization_id) ON DELETE RESTRICT,
 FOREIGN KEY(quotation_line_id,organization_id) REFERENCES quotation_lines(id,organization_id) ON DELETE RESTRICT);
CREATE TABLE payment_receipts (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, order_id uuid NOT NULL, state varchar(24) NOT NULL,
 object_key varchar(512) NOT NULL, content_type varchar(80) NOT NULL, size_bytes bigint NOT NULL, sha256 varchar(64) NOT NULL,
 uploaded_by_user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT, created_at timestamptz NOT NULL,
 idempotency_key varchar(128) NOT NULL, request_hash varchar(64) NOT NULL, UNIQUE(id,organization_id),
 UNIQUE(organization_id,idempotency_key), UNIQUE(organization_id,object_key),
 CONSTRAINT ck_receipt_state CHECK(state IN ('AWAITING_REVIEW','APPROVED','REJECTED')),
 FOREIGN KEY(order_id,organization_id) REFERENCES orders(id,organization_id) ON DELETE RESTRICT);
CREATE INDEX ix_receipts_org_state ON payment_receipts(organization_id,state);
CREATE TABLE payment_reviews (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, receipt_id uuid NOT NULL UNIQUE,
 reviewer_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT, reviewed_at timestamptz NOT NULL,
 decision varchar(16) NOT NULL, reason text NOT NULL, expected_minor_units bigint NOT NULL,
 observed_minor_units bigint, currency varchar(3) NOT NULL,
 CONSTRAINT ck_payment_review_decision CHECK(decision IN ('APPROVED','REJECTED')),
 FOREIGN KEY(receipt_id,organization_id) REFERENCES payment_receipts(id,organization_id) ON DELETE RESTRICT);
CREATE TABLE order_channel_approvals (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL, order_id uuid NOT NULL, channel_id uuid NOT NULL,
 state varchar(16) NOT NULL, reviewer_id uuid REFERENCES users(id) ON DELETE RESTRICT, decided_at timestamptz, reason text,
 UNIQUE(id,organization_id), UNIQUE(order_id,channel_id), CONSTRAINT ck_channel_approval_state CHECK(state IN ('PENDING','APPROVED','REJECTED')),
 FOREIGN KEY(order_id,organization_id) REFERENCES orders(id,organization_id) ON DELETE RESTRICT,
 FOREIGN KEY(channel_id,organization_id) REFERENCES channels(id,organization_id) ON DELETE RESTRICT);
CREATE INDEX ix_approvals_org_state ON order_channel_approvals(organization_id,state);
CREATE TABLE commercial_workflow_transitions (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
 aggregate_type varchar(32) NOT NULL, aggregate_id uuid NOT NULL, from_state varchar(32), to_state varchar(32) NOT NULL,
 actor_user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT, reason text, occurred_at timestamptz NOT NULL);
CREATE TABLE notification_outbox (
 id uuid PRIMARY KEY, organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
 topic varchar(80) NOT NULL, aggregate_type varchar(32) NOT NULL, aggregate_id uuid NOT NULL, payload jsonb NOT NULL,
 state varchar(16) NOT NULL, attempts integer NOT NULL, available_at timestamptz NOT NULL, last_error_code varchar(80),
 idempotency_key varchar(180) NOT NULL, created_at timestamptz NOT NULL, UNIQUE(organization_id,idempotency_key),
 CONSTRAINT ck_notification_outbox_state CHECK(state IN ('PENDING','PUBLISHED','FAILED')));
CREATE INDEX ix_notification_outbox_due ON notification_outbox(state,available_at);
"""
    # Async PostgreSQL drivers accept one prepared statement at a time.
    for statement in ddl.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade() -> None:
    for table in (
        "notification_outbox",
        "commercial_workflow_transitions",
        "order_channel_approvals",
        "payment_reviews",
        "payment_receipts",
        "order_lines",
        "orders",
        "quotation_lines",
        "quotations",
        "discount_requests",
        "campaign_requirements",
    ):
        op.drop_table(table)
