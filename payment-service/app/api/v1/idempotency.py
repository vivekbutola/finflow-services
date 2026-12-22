"""Shared helper wiring `IdempotencyRepository` into an endpoint handler.

Every financial write endpoint (`POST /payments`, `POST /payments/{id}/refunds`)
follows the same shape: begin an idempotency record, and if this is a replay
of an identical prior request, return the stored response verbatim without
re-running any business logic at all -- the original request already moved
money (or decided not to); redoing that work is exactly what this exists to
prevent. A replay of the same key with a different payload is rejected by
`IdempotencyRepository.begin` itself (`IdempotencyKeyReusedWithDifferentPayloadError`).
"""

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Header, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.metrics import idempotency_replay_total
from app.repositories.idempotency_repository import IdempotencyRepository


async def get_idempotency_key(
    idempotency_key: str = Header(..., alias="Idempotency-Key", pattern=r"^[a-zA-Z0-9_.:-]{1,128}$"),
) -> str | None:
    return idempotency_key


async def run_with_idempotency(
    *,
    idempotency_repo: IdempotencyRepository,
    endpoint: str,
    idempotency_key: str | None,
    user_id,
    request_payload: dict[str, Any],
    status_code: int,
    handler: Callable[[], Awaitable[Any]],
):
    if not idempotency_key:
        raise HTTPException(422, "An Idempotency-Key is required")

    outcome = await idempotency_repo.begin(
        endpoint=endpoint,
        idempotency_key=idempotency_key,
        user_id=user_id,
        request_payload=request_payload,
        ttl_hours=settings.IDEMPOTENCY_KEY_TTL_HOURS,
    )

    if outcome.replayed:
        idempotency_replay_total.labels(endpoint=endpoint).inc()
        return JSONResponse(
            status_code=outcome.record.response_status_code or status_code,
            content=outcome.record.response_body,
        )

    result = await handler()
    response_body = jsonable_encoder(result)
    await idempotency_repo.complete(
        outcome.record, response_status_code=status_code, response_body=response_body
    )
    return result
