import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    IdempotentRequestInProgressError,
)
from app.core.settlement import require_replay
from app.models.idempotency_key import IdempotencyKey, IdempotencyRecordStatus


def fingerprint_request(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class IdempotencyOutcome:
    record: IdempotencyKey
    replayed: bool


class IdempotencyRepository:
    """PostgreSQL-backed idempotency enforcement for financial write
    endpoints. See app/models/idempotency_key.py for why this -- not
    Redis -- is the system of record.

    The core correctness property: `begin` always either (a) creates a
    brand-new IN_PROGRESS record and returns `replayed=False`, meaning the
    caller must do the work, or (b) returns an existing record with
    `replayed=True` without ever creating a duplicate row, by relying on
    the database's own unique constraint rather than a check-then-act
    pre-check. Two concurrent requests with the same key racing into
    `begin` will have exactly one come back with `replayed=False`.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def begin(
        self,
        *,
        endpoint: str,
        idempotency_key: str,
        user_id: uuid.UUID,
        request_payload: dict[str, Any],
        ttl_hours: int,
    ) -> IdempotencyOutcome:
        fingerprint = fingerprint_request(request_payload)

        try:
            record = IdempotencyKey(
                idempotency_key=idempotency_key,
                endpoint=endpoint,
                user_id=user_id,
                request_fingerprint=fingerprint,
                status=IdempotencyRecordStatus.IN_PROGRESS,
                expires_at=datetime.now(UTC) + timedelta(hours=ttl_hours),
            )
            self._session.add(record)
            # Committed immediately (not merely flushed) so a concurrent
            # duplicate request sees this row and hits the unique
            # constraint instead of also proceeding to move money.
            await self._session.commit()
            return IdempotencyOutcome(record=record, replayed=False)
        except IntegrityError as exc:
            await self._session.rollback()
            if "ux_idempotency_keys_endpoint_key" not in str(exc.orig):
                raise

            existing = await self.get(endpoint=endpoint, idempotency_key=idempotency_key)
            if existing is None:
                # Extremely unlikely (the row that caused the conflict
                # vanished between the failed insert and this lookup) --
                # surface as an in-progress conflict rather than silently
                # retrying, since silently retrying a financial POST is
                # exactly what idempotency exists to prevent.
                raise IdempotentRequestInProgressError() from exc

            require_replay(existing, user_id, fingerprint)
            return IdempotencyOutcome(record=existing, replayed=True)

    async def get(self, *, endpoint: str, idempotency_key: str) -> IdempotencyKey | None:
        result = await self._session.execute(
            select(IdempotencyKey).where(
                IdempotencyKey.endpoint == endpoint,
                IdempotencyKey.idempotency_key == idempotency_key,
            )
        )
        return result.scalar_one_or_none()

    async def complete(
        self, record: IdempotencyKey, *, response_status_code: int, response_body: dict[str, Any]
    ) -> IdempotencyKey:
        record.status = IdempotencyRecordStatus.COMPLETED
        record.response_status_code = response_status_code
        record.response_body = response_body
        record.updated_at = datetime.now(UTC)
        await self._session.commit()
        return record
