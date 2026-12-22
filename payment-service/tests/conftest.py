import asyncio
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.v1.dependencies import (
    get_payment_provider,
    get_transaction_client,
    get_wallet_client,
)
from app.core.config import settings
from app.core.exceptions import (
    InsufficientFundsError,
    WalletNotFoundError,
    WalletNotOperableError,
)
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.providers.mock_provider import MockPaymentProvider, reset_mock_provider_state

TEST_DATABASE_URL = (
    "postgresql+asyncpg://payment_service:payment_service_password"
    "@localhost:5432/payment_service_test_db"
)


@pytest_asyncio.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine(TEST_DATABASE_URL)
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_factory() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


class FakeWalletServiceClient:
    """In-memory stand-in for wallet-service's actual, implemented
    `/api/v1/wallet/*` API (not an assumed internal one -- see
    app/clients/wallet_client.py). Each test seeds the balance it needs; one
    wallet per `user_id`, auto-created on first `get_wallet` call, exactly
    like wallet-service's real `/wallet` semantics for an existing wallet.

    Mirrors wallet-service's own idempotency: a `credit`/`debit` call with a
    `reference_id` already seen for that wallet is a no-op replay, not a
    second movement of funds -- this is what makes payment-service's "safe
    to retry the wallet call after a crash" reasoning actually testable.
    """

    def __init__(self) -> None:
        self.balances: dict[uuid.UUID, Decimal] = {}
        self.frozen_users: set[uuid.UUID] = set()
        self.missing_users: set[uuid.UUID] = set()
        self.seen_references: dict[uuid.UUID, set[str]] = {}
        self.calls: list[tuple[str, uuid.UUID, Decimal, str]] = []

    def seed(self, user_id: uuid.UUID, balance: Decimal) -> None:
        self.balances[user_id] = balance

    async def get_wallet(self, user_id: uuid.UUID):
        from app.clients.wallet_client import WalletSnapshot

        if user_id in self.missing_users:
            raise WalletNotFoundError()
        self.balances.setdefault(user_id, Decimal("0.00"))
        status = "FROZEN" if user_id in self.frozen_users else "ACTIVE"
        return WalletSnapshot(
            wallet_id=f"WAL-{user_id.hex[:12].upper()}",
            user_id=user_id,
            available_balance=self.balances[user_id],
            currency="INR",
            status=status,
        )

    async def credit(self, user_id: uuid.UUID, *, wallet_id: str, amount: Decimal, reference_id: str) -> None:
        self.calls.append(("credit", user_id, amount, reference_id))
        seen = self.seen_references.setdefault(user_id, set())
        if reference_id in seen:
            return  # idempotent replay, matching wallet-service's real behavior
        if user_id in self.missing_users:
            raise WalletNotFoundError()
        if user_id in self.frozen_users:
            raise WalletNotOperableError()
        self.balances[user_id] = self.balances.get(user_id, Decimal("0")) + amount
        seen.add(reference_id)

    async def debit(self, user_id: uuid.UUID, *, wallet_id: str, amount: Decimal, reference_id: str) -> None:
        self.calls.append(("debit", user_id, amount, reference_id))
        seen = self.seen_references.setdefault(user_id, set())
        if reference_id in seen:
            return
        if user_id in self.missing_users:
            raise WalletNotFoundError()
        if user_id in self.frozen_users:
            raise WalletNotOperableError()
        balance = self.balances.get(user_id, Decimal("0"))
        if balance < amount:
            raise InsufficientFundsError()
        self.balances[user_id] = balance - amount
        seen.add(reference_id)


class FakeTransactionServiceClient:
    """Best-effort mirror client fake -- always succeeds, records calls."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def record_external_transaction(self, **kwargs) -> bool:
        self.calls.append(kwargs)
        return True


@pytest_asyncio.fixture()
async def fake_wallet_client() -> FakeWalletServiceClient:
    return FakeWalletServiceClient()


@pytest_asyncio.fixture()
async def fake_transaction_client() -> FakeTransactionServiceClient:
    return FakeTransactionServiceClient()


@pytest_asyncio.fixture(autouse=True)
async def _reset_mock_provider():
    reset_mock_provider_state()
    yield
    reset_mock_provider_state()


@pytest_asyncio.fixture()
async def client(
    db_session: AsyncSession,
    fake_wallet_client: FakeWalletServiceClient,
    fake_transaction_client: FakeTransactionServiceClient,
) -> AsyncGenerator[AsyncClient, None]:
    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_wallet_client] = lambda: fake_wallet_client
    app.dependency_overrides[get_transaction_client] = lambda: fake_transaction_client
    app.dependency_overrides[get_payment_provider] = lambda: MockPaymentProvider()

    async def key_for_write(request):
        if request.method == "POST" and request.url.path.startswith("/api/v1/payments"):
            request.headers.setdefault("Idempotency-Key", str(uuid.uuid4()))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, event_hooks={"request": [key_for_write]}, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


def make_access_token(
    auth_user_id: uuid.UUID | None = None,
    *,
    expired: bool = False,
    issuer: str | None = None,
    audience: str | None = None,
    token_type: str = "access",
) -> str:
    now = datetime.now(UTC)
    exp = now - timedelta(minutes=5) if expired else now + timedelta(minutes=15)

    payload = {
        "sub": str(auth_user_id or uuid.uuid4()),
        "type": token_type,
        "iat": now,
        "exp": exp,
        "nbf": now,
        "jti": str(uuid.uuid4()),
        "iss": issuer or settings.JWT_ISSUER,
        "aud": audience or settings.JWT_AUDIENCE,
        "status": "active",
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def auth_headers(auth_user_id: uuid.UUID | None = None, **kwargs) -> dict[str, str]:
    token = make_access_token(auth_user_id, **kwargs)
    return {"Authorization": f"Bearer {token}"}
