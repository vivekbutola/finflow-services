import uuid

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import (
    APIKeyHeader,
    HTTPAuthorizationCredentials,
    HTTPBearer,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    decode_access_token,
    extract_auth_user_id,
    verify_internal_api_key,
)
from app.db.session import get_db
from app.services.wallet_service import WalletService


bearer_scheme = HTTPBearer(auto_error=True)

internal_api_key_scheme = APIKeyHeader(
    name="X-Internal-Api-Key",
    auto_error=False,
)


def get_wallet_service(
    session: AsyncSession = Depends(get_db),
) -> WalletService:
    return WalletService(session)


async def get_current_auth_user_id(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> uuid.UUID:
    """Validate the JWT and return the authenticated user's ID."""

    payload = decode_access_token(credentials.credentials)
    return extract_auth_user_id(payload)


async def require_internal_service(
    api_key: str | None = Security(internal_api_key_scheme),
) -> None:
    """Authenticate requests from trusted internal services."""

    if not api_key or not verify_internal_api_key(api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing internal service credentials",
            headers={"WWW-Authenticate": "APIKey"},
        )
