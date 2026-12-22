import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.payment import Payment


class PaymentEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only audit trail of every state transition and notable
    occurrence (provider call made, webhook received, compensation applied)
    for a payment. No update or delete method is exposed by its repository,
    matching the immutable-audit-trail convention established by
    transaction-service's TransactionAudit."""

    __tablename__ = "payment_events"

    # created_at only (no updated_at) -- this table is append-only, so an
    # "updated_at" column would never actually be updated.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payments.id", ondelete="CASCADE"), nullable=False
    )

    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    event_source: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_event_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Sanitized -- card numbers, CVVs, and other sensitive provider fields
    # are never written here; see providers/base.py's NormalizedProviderResponse,
    # which is the only shape ever persisted into this column.
    event_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    payment: Mapped["Payment"] = relationship(back_populates="events")

    __table_args__ = (Index("ix_payment_events_payment_id_created_at", "payment_id", "created_at"),)
