import uuid

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.transaction_client import TransactionServiceClient
from app.clients.wallet_client import WalletServiceClient
from app.core.security import decode_access_token, extract_auth_user_id
from app.db.session import get_db
from app.providers import get_configured_payment_provider
from app.providers.base import PaymentProvider
from app.repositories.idempotency_repository import IdempotencyRepository
from app.services.payment_service import PaymentService
from app.services.refund_service import RefundService
from app.services.webhook_service import WebhookService

bearer_scheme = HTTPBearer(auto_error=True)


async def get_current_auth_user_id(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> uuid.UUID:
    """Validates the JWT access token issued by auth-service and returns the
    authenticated user's id. Never trusts a user id supplied in a request
    body -- every endpoint below resolves the acting user from this
    dependency alone."""
    payload = decode_access_token(credentials.credentials)
    return extract_auth_user_id(payload)


def get_payment_provider() -> PaymentProvider:
    return get_configured_payment_provider()


def get_wallet_client(
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
) -> WalletServiceClient:
    return WalletServiceClient(credentials.credentials if credentials else None)


def get_transaction_client() -> TransactionServiceClient:
    return TransactionServiceClient()


def get_idempotency_repository(session: AsyncSession = Depends(get_db)) -> IdempotencyRepository:
    return IdempotencyRepository(session)


def get_payment_service(
    session: AsyncSession = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
    wallet_client: WalletServiceClient = Depends(get_wallet_client),
    transaction_client: TransactionServiceClient = Depends(get_transaction_client),
) -> PaymentService:
    return PaymentService(
        session,
        provider=provider,
        wallet_client=wallet_client,
        transaction_client=transaction_client,
    )


def get_refund_service(
    session: AsyncSession = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
    wallet: WalletServiceClient = Depends(get_wallet_client),
) -> RefundService:
    return RefundService(session, provider=provider, wallet=wallet)


def get_webhook_service(
    session: AsyncSession = Depends(get_db),
    payment_service: PaymentService = Depends(get_payment_service),
) -> WebhookService:
    return WebhookService(session, payment_service=payment_service)
