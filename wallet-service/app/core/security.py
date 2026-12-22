import secrets
import uuid
from typing import Any

from jose import JWTError, jwt

from app.core.config import settings
from app.core.exceptions import InvalidTokenError, TokenExpiredError


def decode_access_token(token: str) -> dict[str, Any]:
    """Validate an access token issued by auth-service."""

    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require_exp": True, "require_aud": True, "require_sub": True},
            audience=settings.JWT_AUDIENCE,
            issuer=settings.JWT_ISSUER,
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Access token has expired") from exc
    except (JWTError, TypeError, ValueError, OverflowError) as exc:
        raise InvalidTokenError("Access token is invalid") from exc

    if payload.get("type") != "access":
        raise InvalidTokenError("Token is not an access token")

    return payload


def extract_auth_user_id(payload: dict[str, Any]) -> uuid.UUID:
    try:
        return uuid.UUID(payload["sub"])
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise InvalidTokenError(
            "Access token subject is invalid"
        ) from exc


def verify_internal_api_key(api_key: str) -> bool:
    """Verify credentials presented by a trusted internal service."""

    if not api_key:
        return False

    expected_api_key = (
        settings.WALLET_SERVICE_INTERNAL_API_KEY.get_secret_value()
    )

    return secrets.compare_digest(
        api_key.encode("utf-8"),
        expected_api_key.encode("utf-8"),
    )
