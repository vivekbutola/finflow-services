"""initial schema: payments, refunds, payment_events, webhook_events, idempotency_keys

Revision ID: 0001
Revises:
Create Date: 2026-01-01 00:00:00

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')

    payment_type = postgresql.ENUM("ADD_MONEY", "WITHDRAWAL", name="payment_type")
    payment_type.create(op.get_bind(), checkfirst=True)

    payment_status = postgresql.ENUM(
        "CREATED", "PENDING", "PROCESSING", "SUCCEEDED", "FAILED", "CANCELLED",
        "REFUND_PENDING", "PARTIALLY_REFUNDED", "REFUNDED",
        name="payment_status",
    )
    payment_status.create(op.get_bind(), checkfirst=True)

    refund_status = postgresql.ENUM(
        "PENDING", "PROCESSING", "SUCCEEDED", "FAILED", name="refund_status"
    )
    refund_status.create(op.get_bind(), checkfirst=True)

    webhook_processing_status = postgresql.ENUM(
        "RECEIVED", "PROCESSED", "FAILED", "IGNORED", name="webhook_processing_status"
    )
    webhook_processing_status.create(op.get_bind(), checkfirst=True)

    idempotency_record_status = postgresql.ENUM(
        "IN_PROGRESS", "COMPLETED", name="idempotency_record_status"
    )
    idempotency_record_status.create(op.get_bind(), checkfirst=True)

    # --- payments -------------------------------------------------------
    op.create_table(
        "payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("wallet_id", sa.String(length=32), nullable=False),
        sa.Column("payment_reference", sa.String(length=64), nullable=False),
        sa.Column("provider_name", sa.String(length=50), nullable=False),
        sa.Column("provider_payment_id", sa.String(length=100), nullable=True),
        sa.Column(
            "payment_type",
            postgresql.ENUM("ADD_MONEY", "WITHDRAWAL", name="payment_type", create_type=False),
            nullable=False,
        ),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(
                "CREATED", "PENDING", "PROCESSING", "SUCCEEDED", "FAILED", "CANCELLED",
                "REFUND_PENDING", "PARTIALLY_REFUNDED", "REFUNDED",
                name="payment_status", create_type=False,
            ),
            nullable=False,
            server_default="CREATED",
        ),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column("failure_code", sa.String(length=100), nullable=True),
        sa.Column("failure_message", sa.String(length=255), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("amount_minor > 0", name="ck_payments_amount_positive"),
    )
    op.create_index("ux_payments_payment_reference", "payments", ["payment_reference"], unique=True)
    op.create_index("ix_payments_user_id_created_at", "payments", ["user_id", "created_at"])
    op.create_index("ix_payments_wallet_id", "payments", ["wallet_id"])
    op.create_index("ix_payments_status", "payments", ["status"])
    op.create_index("ix_payments_idempotency_key", "payments", ["idempotency_key"])
    op.create_index(
        "ux_payments_provider_name_provider_payment_id",
        "payments",
        ["provider_name", "provider_payment_id"],
        unique=True,
        postgresql_where=sa.text("provider_payment_id IS NOT NULL"),
    )

    # --- refunds ----------------------------------------------------------
    op.create_table(
        "refunds",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("refund_reference", sa.String(length=64), nullable=False),
        sa.Column("provider_refund_id", sa.String(length=100), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM("PENDING", "PROCESSING", "SUCCEEDED", "FAILED", name="refund_status", create_type=False),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("failure_reason", sa.String(length=255), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("amount_minor > 0", name="ck_refunds_amount_positive"),
    )
    op.create_index("ux_refunds_refund_reference", "refunds", ["refund_reference"], unique=True)
    op.create_index("ix_refunds_payment_id", "refunds", ["payment_id"])
    op.create_index("ix_refunds_idempotency_key", "refunds", ["idempotency_key"])
    op.create_index(
        "ux_refunds_provider_refund_id",
        "refunds",
        ["provider_refund_id"],
        unique=True,
        postgresql_where=sa.text("provider_refund_id IS NOT NULL"),
    )

    # --- payment_events (append-only audit trail) --------------------------
    op.create_table(
        "payment_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("previous_status", sa.String(length=30), nullable=True),
        sa.Column("new_status", sa.String(length=30), nullable=True),
        sa.Column("event_source", sa.String(length=50), nullable=False),
        sa.Column("provider_event_id", sa.String(length=100), nullable=True),
        sa.Column("event_payload", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_payment_events_payment_id_created_at", "payment_events", ["payment_id", "created_at"]
    )

    # --- webhook_events ------------------------------------------------------
    op.create_table(
        "webhook_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("provider_name", sa.String(length=50), nullable=False),
        sa.Column("provider_event_id", sa.String(length=150), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column(
            "processing_status",
            postgresql.ENUM(
                "RECEIVED", "PROCESSED", "FAILED", "IGNORED",
                name="webhook_processing_status", create_type=False,
            ),
            nullable=False,
            server_default="RECEIVED",
        ),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("raw_payload", postgresql.JSONB(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.String(length=255), nullable=True),
    )
    op.create_index(
        "ux_webhook_events_provider_name_event_id",
        "webhook_events",
        ["provider_name", "provider_event_id"],
        unique=True,
    )
    op.create_index("ix_webhook_events_payment_id", "webhook_events", ["payment_id"])
    op.create_index("ix_webhook_events_processing_status", "webhook_events", ["processing_status"])

    # --- idempotency_keys ------------------------------------------------
    op.create_table(
        "idempotency_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("endpoint", sa.String(length=100), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(
                "IN_PROGRESS", "COMPLETED", name="idempotency_record_status", create_type=False
            ),
            nullable=False,
            server_default="IN_PROGRESS",
        ),
        sa.Column("response_status_code", sa.Integer(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ux_idempotency_keys_endpoint_key", "idempotency_keys", ["endpoint", "idempotency_key"], unique=True
    )
    op.create_index("ix_idempotency_keys_expires_at", "idempotency_keys", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_idempotency_keys_expires_at", table_name="idempotency_keys")
    op.drop_index("ux_idempotency_keys_endpoint_key", table_name="idempotency_keys")
    op.drop_table("idempotency_keys")

    op.drop_index("ix_webhook_events_processing_status", table_name="webhook_events")
    op.drop_index("ix_webhook_events_payment_id", table_name="webhook_events")
    op.drop_index("ux_webhook_events_provider_name_event_id", table_name="webhook_events")
    op.drop_table("webhook_events")

    op.drop_index("ix_payment_events_payment_id_created_at", table_name="payment_events")
    op.drop_table("payment_events")

    op.drop_index("ux_refunds_provider_refund_id", table_name="refunds")
    op.drop_index("ix_refunds_idempotency_key", table_name="refunds")
    op.drop_index("ix_refunds_payment_id", table_name="refunds")
    op.drop_index("ux_refunds_refund_reference", table_name="refunds")
    op.drop_table("refunds")

    op.drop_index("ux_payments_provider_name_provider_payment_id", table_name="payments")
    op.drop_index("ix_payments_idempotency_key", table_name="payments")
    op.drop_index("ix_payments_status", table_name="payments")
    op.drop_index("ix_payments_wallet_id", table_name="payments")
    op.drop_index("ix_payments_user_id_created_at", table_name="payments")
    op.drop_index("ux_payments_payment_reference", table_name="payments")
    op.drop_table("payments")

    postgresql.ENUM(name="idempotency_record_status").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="webhook_processing_status").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="refund_status").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="payment_status").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="payment_type").drop(op.get_bind(), checkfirst=True)
