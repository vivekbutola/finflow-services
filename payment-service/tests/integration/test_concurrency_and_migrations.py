import asyncio
import os
import subprocess
import sys
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.exceptions import IdempotentRequestInProgressError
from app.repositories.idempotency_repository import IdempotencyRepository
from tests.conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.asyncio


async def test_concurrent_duplicate_idempotency_keys_only_one_proceeds(db_session) -> None:
    """Two independent connections race on the same Idempotency-Key. The
    database's unique constraint -- not an application pre-check -- must let
    exactly one through to do the work."""
    engine_a = create_async_engine(TEST_DATABASE_URL)
    engine_b = create_async_engine(TEST_DATABASE_URL)
    factory_a = async_sessionmaker(bind=engine_a, expire_on_commit=False)
    factory_b = async_sessionmaker(bind=engine_b, expire_on_commit=False)
    user_id = uuid.uuid4()
    key = str(uuid.uuid4())
    payload = {"amount": "10.00"}

    async def attempt(factory):
        async with factory() as session:
            repo = IdempotencyRepository(session)
            return await repo.begin(
                endpoint="POST /api/v1/payments",
                idempotency_key=key,
                user_id=user_id,
                request_payload=payload,
                ttl_hours=24,
            )

    results = await asyncio.gather(attempt(factory_a), attempt(factory_b), return_exceptions=True)
    await engine_a.dispose()
    await engine_b.dispose()

    proceeded = [r for r in results if not isinstance(r, Exception) and not r.replayed]
    rejected = [r for r in results if isinstance(r, IdempotentRequestInProgressError)]
    assert len(proceeded) == 1
    assert len(rejected) == 1  # the loser sees the winner still IN_PROGRESS


async def test_alembic_migration_upgrade_and_downgrade() -> None:
    """Runs the real migration (upgrade head, then downgrade base) against
    an empty database and checks the expected tables appear and vanish."""
    admin = create_async_engine(
        TEST_DATABASE_URL.replace("payment_service_test_db", "postgres"), isolation_level="AUTOCOMMIT"
    )
    async with admin.connect() as conn:
        await conn.execute(text("DROP DATABASE IF EXISTS payment_service_migration_test_db"))
        await conn.execute(text("CREATE DATABASE payment_service_migration_test_db"))
    await admin.dispose()

    url = TEST_DATABASE_URL.replace("payment_service_test_db", "payment_service_migration_test_db")
    env = {**os.environ, "DATABASE_URL": url}
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=root, env=env, capture_output=True, text=True
        )

    up = run("upgrade", "head")
    assert up.returncode == 0, up.stderr

    engine = create_async_engine(url)
    async with engine.connect() as conn:
        tables = {
            r[0]
            for r in await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            )
        }
    assert {"payments", "refunds", "payment_events", "webhook_events", "idempotency_keys"} <= tables

    down = run("downgrade", "base")
    assert down.returncode == 0, down.stderr
    async with engine.connect() as conn:
        tables = {
            r[0]
            for r in await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            )
        }
    assert "payments" not in tables
    await engine.dispose()
