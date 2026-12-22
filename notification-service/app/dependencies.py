from uuid import UUID

import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer
from jose import JWTError, jwt

from app.core.config import settings

def identity(auth=Depends(HTTPBearer(auto_error=False))):
    try:
        if not auth:
            raise ValueError()
        claims = jwt.decode(auth.credentials, settings.JWT_SECRET_KEY,
                            algorithms=[settings.JWT_ALGORITHM], issuer=settings.JWT_ISSUER,
                            audience=settings.JWT_AUDIENCE,
                            options={"require_exp": True, "require_sub": True, "require_aud": True})
        if claims.get("type") != "access":
            raise ValueError()
        return UUID(claims["sub"]), auth.credentials
    except (JWTError, ValueError, TypeError, AttributeError, OverflowError):
        raise HTTPException(401, "Access token required") from None


async def fetch(token, path, **params):
    base = settings.TRANSACTION_SERVICE_BASE_URL.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.get(base + "/api/v1/" + path, params=params,
                                        headers={"Authorization": "Bearer " + token})
        if response.status_code in (401, 403, 404, 422):
            raise HTTPException(response.status_code, "Source rejected the request")
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Source unavailable") from None
