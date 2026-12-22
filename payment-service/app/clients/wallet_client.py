"""Use caller identity for discovery and a separate credential for ledger writes."""
import re
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import httpx

from app.core.config import settings
from app.core.exceptions import (
    InsufficientFundsError, PaymentAccessDeniedError, WalletNotFoundError,
    WalletNotOperableError, WalletServiceUnavailableError,
)


@dataclass(frozen=True)
class WalletSnapshot:
    wallet_id: str
    user_id: uuid.UUID
    available_balance: Decimal
    currency: str
    status: str


class WalletServiceClient:
    def __init__(self, token: str | None = None):
        self.token = token
        self.base = settings.WALLET_SERVICE_BASE_URL.rstrip("/")

    async def _request(self, method, path, **kwargs):
        try:
            async with httpx.AsyncClient(timeout=settings.WALLET_SERVICE_TIMEOUT_SECONDS,
                                         trust_env=False, follow_redirects=False) as client:
                response = await client.request(method, self.base + path, **kwargs)
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError()
        except (httpx.HTTPError, ValueError) as exc:
            raise WalletServiceUnavailableError("Wallet outcome unconfirmed") from exc
        if response.status_code == 200:
            return body
        code = str(body.get("type", "")).rsplit("/", 1)[-1]
        rejection = {
            (400, "insufficient_balance"): InsufficientFundsError,
            (400, "wallet_frozen"): WalletNotOperableError,
            (400, "wallet_closed"): WalletNotOperableError,
            (404, "wallet_not_found"): WalletNotFoundError,
            (403, "wallet_ownership_violation"): PaymentAccessDeniedError,
        }.get((response.status_code, code))
        if rejection:
            raise rejection()
        raise WalletServiceUnavailableError("Wallet outcome unconfirmed")

    async def get_wallet(self, user_id: uuid.UUID) -> WalletSnapshot:
        if not self.token:
            raise PaymentAccessDeniedError()
        body = await self._request("GET", "/api/v1/wallet",
                                   headers={"Authorization": "Bearer " + self.token})
        if body.get("user_id") != str(user_id):
            raise PaymentAccessDeniedError()
        try:
            key = body["wallet_id"]
            if not re.fullmatch(r"WAL-[A-F0-9]{12}", key):
                raise ValueError()
            if body["currency"] != "INR" or body["status"] != "ACTIVE":
                raise WalletNotOperableError()
            return WalletSnapshot(key, user_id, Decimal(str(body["available_balance"])), "INR", "ACTIVE")
        except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
            raise WalletServiceUnavailableError() from exc

    async def debit(self, user_id, **kwargs):
        await self._move("debit", user_id, **kwargs)

    async def credit(self, user_id, **kwargs):
        await self._move("credit", user_id, **kwargs)

    async def _move(self, operation, user_id, *, wallet_id, amount, reference_id):
        if not re.fullmatch(r"WAL-[A-F0-9]{12}", wallet_id):
            raise WalletNotOperableError()
        payload = dict(amount=str(amount), currency="INR", reference_id=reference_id)
        if operation == "debit":
            payload["actor_user_id"] = str(user_id)
        body = await self._request(
            "POST", f"/internal/v1/wallets/{wallet_id}/{operation}", json=payload,
            headers={"X-Internal-Api-Key": settings.WALLET_SERVICE_INTERNAL_API_KEY},
        )
        try:
            entry = body["ledger_entry"]
            if not (body["owner_user_id"] == str(user_id) and body["wallet_id"] == wallet_id
                    and body["currency"] == "INR" and isinstance(body["replayed"], bool)
                    and entry["entry_type"] == operation.upper()
                    and entry["reference_id"] == reference_id
                    and Decimal(str(entry["amount"])) == amount):
                raise ValueError()
        except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
            raise WalletServiceUnavailableError("Wallet confirmation mismatch") from exc
