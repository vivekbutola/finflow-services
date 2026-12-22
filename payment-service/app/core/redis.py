"""Thin async Redis wrapper used only for non-authoritative purposes:
- a short-lived advisory lock to cut down on same-key races reaching the
  database at all (the DB unique constraint on (endpoint, idempotency_key)
  remains the actual correctness guarantee -- see
  app/repositories/idempotency_repository.py);
- caching read-mostly, non-sensitive provider configuration.

Every call here degrades gracefully: if Redis is unreachable, functions
return a value meaning "could not acquire/could not read" rather than
raising, and callers proceed as if the optimization simply wasn't
available. PostgreSQL remains correct with Redis absent entirely.
"""

import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as redis_asyncio

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_client: redis_asyncio.Redis | None = None


def get_redis_client() -> redis_asyncio.Redis:
    global _client
    if _client is None:
        _client = redis_asyncio.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=settings.REDIS_CONNECT_TIMEOUT_SECONDS,
            socket_timeout=settings.REDIS_SOCKET_TIMEOUT_SECONDS,
            decode_responses=True,
        )
    return _client


async def close_redis_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


@asynccontextmanager
async def try_lock(key: str, *, ttl_seconds: int = 10) -> AsyncIterator[bool]:
    """Best-effort advisory lock. Yields True if the lock was acquired,
    False if it was already held *or if Redis could not be reached at all*
    -- in both cases the caller should fall back to relying on the
    database's own uniqueness guarantee rather than treating "could not
    lock" as an error."""
    client = get_redis_client()
    lock_key = f"payment-service:lock:{key}"
    acquired = False
    try:
        acquired = bool(await client.set(lock_key, "1", nx=True, ex=ttl_seconds))
        yield acquired
    except redis_asyncio.RedisError:
        logger.warning("redis_unavailable_lock_skipped", extra={"lock_key": lock_key})
        yield False
        return
    finally:
        if acquired:
            with contextlib.suppress(redis_asyncio.RedisError):
                await client.delete(lock_key)
