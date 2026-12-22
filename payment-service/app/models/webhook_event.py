import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin


class WebhookProcessingStatus(str, enum.Enum):
    RECEIVED = "RECEIVED"
    PROCESSED = "PROCESSED"
    FAILED = "FAILED"
    IGNORED = "IGNORED"


class WebhookEvent(UUIDPrimaryKeyMixin, Base):
    """Durable record of every provider webhook delivery. The unique
    constraint on (provider_name, provider_event_id) is what actually makes
    webhook processing idempotent -- a duplicate delivery of the same event
    (which every real payment provider documents as a possibility, often
    deliberately via at-least-once retries) hits this constraint and is
    short-circuited *before* any payment state is touched a second time."""

    __tablename__ = "webhook_events"

    provider_name: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(150), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)

    processing_status: Mapped[WebhookProcessingStatus] = mapped_column(
        Enum(WebhookProcessingStatus, name="webhook_processing_status", native_enum=True),
        default=WebhookProcessingStatus.RECEIVED,
        nullable=False,
    )

    payment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # The verified, parsed webhook body. The mock provider never includes
    # card data or secrets in its payloads; a real provider integration
    # must strip such fields before this is ever persisted (see README
    # "Security Requirements").
    raw_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    __table_args__ = (
        Index(
            "ux_webhook_events_provider_name_event_id",
            "provider_name",
            "provider_event_id",
            unique=True,
        ),
        Index("ix_webhook_events_payment_id", "payment_id"),
        Index("ix_webhook_events_processing_status", "processing_status"),
    )
