import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin


class IdempotencyRecordStatus(str, enum.Enum):
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"


class IdempotencyKey(Base, UUIDPrimaryKeyMixin):
    """PostgreSQL-backed idempotency record for financial write endpoints
    (payment initiation, refund initiation). This -- not Redis -- is the
    authoritative store: Redis may be layered in front of it purely as an
    optimization (a short-lived lock to reduce the number of requests that
    race down to the DB at all), and the system must behave correctly with
    Redis absent entirely.

    The unique constraint on (endpoint, idempotency_key) is what makes
    concurrent duplicate requests safe: two requests racing to insert the
    same key will have one succeed and one hit the constraint, which the
    repository translates into "wait for / fetch the in-progress-or-completed
    record" rather than a raw IntegrityError.
    """

    __tablename__ = "idempotency_keys"

    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    # SHA-256 hex digest of the canonicalized request body. A replay of the
    # same key with a *different* payload is rejected (see
    # IdempotencyKeyReusedWithDifferentPayloadError) rather than silently
    # returning the first request's result for a different request.
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[IdempotencyRecordStatus] = mapped_column(
        Enum(IdempotencyRecordStatus, name="idempotency_record_status", native_enum=True),
        default=IdempotencyRecordStatus.IN_PROGRESS,
        nullable=False,
    )

    response_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_body: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index(
            "ux_idempotency_keys_endpoint_key",
            "endpoint",
            "idempotency_key",
            unique=True,
        ),
        Index("ix_idempotency_keys_expires_at", "expires_at"),
    )
