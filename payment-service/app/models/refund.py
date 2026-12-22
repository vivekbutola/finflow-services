import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Enum, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.payment import Payment


class RefundStatus(str, enum.Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class Refund(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A full or partial refund against a SUCCEEDED payment. Multiple
    refunds may exist against one payment; RefundService is responsible for
    ensuring their amounts never sum to more than the original payment's
    `amount_minor` (enforced with a row lock on the parent payment, not
    just an application-level pre-check -- see RefundService.initiate_refund)."""

    __tablename__ = "refunds"

    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payments.id", ondelete="CASCADE"), nullable=False
    )

    refund_reference: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_refund_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    status: Mapped[RefundStatus] = mapped_column(
        Enum(RefundStatus, name="refund_status", native_enum=True),
        nullable=False,
        default=RefundStatus.PENDING,
    )

    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)

    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    payment: Mapped["Payment"] = relationship(back_populates="refunds")

    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="ck_refunds_amount_positive"),
        Index("ux_refunds_refund_reference", "refund_reference", unique=True),
        Index("ix_refunds_payment_id", "payment_id"),
        Index("ix_refunds_idempotency_key", "idempotency_key"),
        Index(
            "ux_refunds_provider_refund_id",
            "provider_refund_id",
            unique=True,
            postgresql_where="provider_refund_id IS NOT NULL",
        ),
    )
