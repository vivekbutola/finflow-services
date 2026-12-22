import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Enum, Index, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.payment_event import PaymentEvent
    from app.models.refund import Refund


class PaymentType(str, enum.Enum):
    ADD_MONEY = "ADD_MONEY"
    WITHDRAWAL = "WITHDRAWAL"


class PaymentStatus(str, enum.Enum):
    CREATED = "CREATED"
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REFUND_PENDING = "REFUND_PENDING"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"


# The payment lifecycle's valid transitions. Enforced centrally here (rather
# than scattered across service methods) so the state machine has exactly
# one source of truth that both PaymentService and the tests can consult.
# Terminal states (FAILED, CANCELLED, REFUNDED) have no outgoing edges.
ALLOWED_TRANSITIONS: dict[PaymentStatus, frozenset[PaymentStatus]] = {
    PaymentStatus.CREATED: frozenset(
        {PaymentStatus.PENDING, PaymentStatus.CANCELLED, PaymentStatus.FAILED}
    ),
    PaymentStatus.PENDING: frozenset(
        {PaymentStatus.PROCESSING, PaymentStatus.CANCELLED, PaymentStatus.FAILED}
    ),
    PaymentStatus.PROCESSING: frozenset({PaymentStatus.SUCCEEDED, PaymentStatus.FAILED}),
    PaymentStatus.SUCCEEDED: frozenset(
        {PaymentStatus.REFUND_PENDING, PaymentStatus.PARTIALLY_REFUNDED, PaymentStatus.REFUNDED}
    ),
    PaymentStatus.FAILED: frozenset(),
    PaymentStatus.CANCELLED: frozenset(),
    PaymentStatus.REFUND_PENDING: frozenset(
        {PaymentStatus.PARTIALLY_REFUNDED, PaymentStatus.REFUNDED, PaymentStatus.SUCCEEDED}
    ),
    PaymentStatus.PARTIALLY_REFUNDED: frozenset(
        {PaymentStatus.REFUND_PENDING, PaymentStatus.REFUNDED, PaymentStatus.PARTIALLY_REFUNDED}
    ),
    PaymentStatus.REFUNDED: frozenset(),
}


def is_transition_allowed(current: PaymentStatus, target: PaymentStatus) -> bool:
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The durable system-of-record for one payment operation (an add-money
    top-up or a withdrawal). This table -- together with PaymentEvent -- is
    the authoritative source for "did we actually credit/debit this wallet",
    independent of whatever transaction-service may or may not have
    recorded (see TransactionServiceClient for why that call is best-effort
    only). `user_id`/`wallet_id` are logical references to auth-service/
    wallet-service; no physical foreign key crosses a service/database
    boundary, matching the database-per-service convention used throughout
    FinFlow.

    Money is stored as an integer number of minor units (`amount_minor`,
    e.g. paise for INR) -- never float, never Decimal-via-string-of-float
    -- so no provider or internal computation can introduce rounding error.
    """

    __tablename__ = "payments"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    # wallet-service's wallet_id is its own short public identifier (e.g.
    # "WAL-9F3A7C1B2E4D"), not a UUID -- this column's type matches that
    # real, implemented contract rather than the UUID suggested in the
    # original spec. See README "Integration Compatibility".
    wallet_id: Mapped[str] = mapped_column(String(32), nullable=False)

    payment_reference: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_payment_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    payment_type: Mapped[PaymentType] = mapped_column(
        Enum(PaymentType, name="payment_type", native_enum=True), nullable=False
    )

    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus, name="payment_status", native_enum=True),
        nullable=False,
        default=PaymentStatus.CREATED,
    )

    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    failure_message: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Mapped to the DB column literally named "metadata" per the spec;
    # `metadata` itself is a reserved attribute name on DeclarativeBase, so
    # the Python-side attribute is `payment_metadata` (identical pattern to
    # transaction-service's TransactionAudit.audit_metadata).
    payment_metadata: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)

    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    events: Mapped[list["PaymentEvent"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan", order_by="PaymentEvent.created_at"
    )
    refunds: Mapped[list["Refund"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("amount_minor > 0", name="ck_payments_amount_positive"),
        Index("ux_payments_payment_reference", "payment_reference", unique=True),
        Index("ix_payments_user_id_created_at", "user_id", "created_at"),
        Index("ix_payments_wallet_id", "wallet_id"),
        Index("ix_payments_status", "status"),
        Index("ix_payments_idempotency_key", "idempotency_key"),
        Index(
            "ux_payments_provider_name_provider_payment_id",
            "provider_name",
            "provider_payment_id",
            unique=True,
            postgresql_where="provider_payment_id IS NOT NULL",
        ),
    )

    def is_terminal(self) -> bool:
        return self.status in (
            PaymentStatus.FAILED,
            PaymentStatus.CANCELLED,
            PaymentStatus.REFUNDED,
        )

    def is_refundable(self) -> bool:
        return self.status in (
            PaymentStatus.SUCCEEDED,
            PaymentStatus.PARTIALLY_REFUNDED,
        )

    def is_cancellable(self) -> bool:
        return self.status in (PaymentStatus.CREATED, PaymentStatus.PENDING)
