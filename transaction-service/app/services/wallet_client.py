import uuid
from decimal import Decimal, InvalidOperation
from typing import Literal

import httpx

from app.core.config import settings
from app.core.exceptions import (
    InsufficientFundsError,
    InvalidAmountError,
    InvalidCurrencyError,
    WalletNotFoundError,
    WalletNotOperableError,
    WalletOwnershipError,
    WalletIdempotencyConflictError,
    WalletOperationUnknownError,
)
from app.core.logging import get_logger
from app.core.metrics import wallet_service_call_total

logger = get_logger(__name__)

_ERROR_TYPE_MAP = {
    (404, "wallet_not_found"): WalletNotFoundError,
    (400, "wallet_frozen"): WalletNotOperableError,
    (400, "wallet_closed"): WalletNotOperableError,
    (400, "insufficient_balance"): InsufficientFundsError,
    (403, "wallet_ownership_violation"): WalletOwnershipError,
    (409, "idempotency_conflict"): WalletIdempotencyConflictError,
    (422, "invalid_amount"): InvalidAmountError,
    (422, "unsupported_currency"): InvalidCurrencyError,
}


class WalletServiceClient:
    """Client for authenticated internal Wallet Service operations."""

    def __init__(self) -> None:
        self._base_url = settings.WALLET_SERVICE_BASE_URL.rstrip("/")
        self._api_key = settings.WALLET_SERVICE_INTERNAL_API_KEY
        self._timeout = settings.WALLET_SERVICE_TIMEOUT_SECONDS

    async def debit(
        self,
        wallet_id: str,
        amount: Decimal,
        reference_id: str,
        *,
        actor_user_id: uuid.UUID,
        currency: str = "INR",
    ) -> None:
        await self._call(
            operation="debit",
            wallet_id=wallet_id,
            amount=amount,
            reference_id=reference_id,
            currency=currency,
            actor_user_id=actor_user_id,
        )

    async def credit(
        self,
        wallet_id: str,
        amount: Decimal,
        reference_id: str,
        *,
        currency: str = "INR",
    ) -> uuid.UUID:
        return await self._call(
            operation="credit",
            wallet_id=wallet_id,
            amount=amount,
            reference_id=reference_id,
            currency=currency,
        )

    async def _call(
        self,
        operation: Literal["debit", "credit"],
        wallet_id: str,
        amount: Decimal,
        reference_id: str,
        currency: str,
        actor_user_id: uuid.UUID | None = None,
    ) -> uuid.UUID:

        url = (
            f"{self._base_url}/internal/v1/"
            f"wallets/{wallet_id}/{operation}"
        )

        payload = {
            "amount": str(amount),
            "currency": currency,
            "reference_id": reference_id,
        }

        if operation == "debit":
            if actor_user_id is None:
                raise WalletOwnershipError(
                    "Actor user ID is required for debit."
                )
            payload["actor_user_id"] = str(actor_user_id)

        headers = {
            "X-Internal-Api-Key": self._api_key,
        }

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout
            ) as client:
                response = await client.post(
                    url,
                    json=payload,
                    headers=headers,
                )

        except httpx.HTTPError as exc:
            wallet_service_call_total.labels(
                operation=operation,
                outcome="unknown",
            ).inc()

            logger.warning(
                "wallet_operation_outcome_unknown",
                extra={
                    "operation": operation,
                    "wallet_id": wallet_id,
                    "reference_id": reference_id,
                },
            )

            raise WalletOperationUnknownError(
                f"Could not confirm wallet {operation} outcome."
            ) from exc

        if response.status_code == 200:
            try:
                body = response.json()
                ledger = body["ledger_entry"]

                owner = uuid.UUID(body["owner_user_id"])
                valid = (
                    (actor_user_id is None or owner == actor_user_id)
                    and body["wallet_id"] == wallet_id
                    and body["currency"] == currency
                    and ledger["reference_id"] == reference_id
                    and Decimal(str(ledger["amount"])) == amount
                    and ledger["entry_type"].lower() == operation
                    and isinstance(body["replayed"], bool)
                )

                if not valid:
                    raise ValueError("Wallet response mismatch")

            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                InvalidOperation,
            ) as exc:
                wallet_service_call_total.labels(
                    operation=operation,
                    outcome="unknown",
                ).inc()

                raise WalletOperationUnknownError(
                    "Wallet Service returned an invalid response."
                ) from exc

            wallet_service_call_total.labels(
                operation=operation,
                outcome="success",
            ).inc()

            return owner

        error_type = "unknown_error"

        try:
            body = response.json()
            if isinstance(body, dict):
                value = body.get("type", "")
                if isinstance(value, str):
                    error_type = (
                        value.rsplit("/", 1)[-1]
                        or "unknown_error"
                    )
        except ValueError:
            pass

        exception_cls = _ERROR_TYPE_MAP.get(
            (response.status_code, error_type)
        )

        if exception_cls is None:
            wallet_service_call_total.labels(
                operation=operation,
                outcome="unknown",
            ).inc()

            raise WalletOperationUnknownError(
                f"Unconfirmed wallet {operation} outcome: "
                f"HTTP {response.status_code}"
            )

        wallet_service_call_total.labels(
            operation=operation,
            outcome=error_type,
        ).inc()

        raise exception_cls(
            f"Wallet Service rejected {operation}: {error_type}"
        )
