from fastapi import APIRouter, Depends

from app.api.v1.dependencies import (
    get_wallet_service,
    require_internal_service,
)
from app.schemas.internal_wallet import (
    InternalWalletCreditRequest,
    InternalWalletDebitRequest,
    InternalWalletOperationResponse,
)
from app.schemas.wallet import WalletLedgerEntryResponse
from app.services.wallet_service import WalletService


router = APIRouter(
    prefix="/wallets",
    tags=["Internal Wallet"],
    dependencies=[Depends(require_internal_service)],
    include_in_schema=False,
)


@router.post(
    "/{wallet_id}/credit",
    response_model=InternalWalletOperationResponse,
)
async def credit_wallet(
    wallet_id: str,
    payload: InternalWalletCreditRequest,
    service: WalletService = Depends(get_wallet_service),
) -> InternalWalletOperationResponse:

    wallet, entry, replayed = await service.credit(
        wallet_id,
        amount=payload.amount,
        currency=payload.currency,
        reference_id=payload.reference_id,
    )

    return InternalWalletOperationResponse(
        wallet_id=wallet.wallet_id,
        available_balance=wallet.balance,
        currency=wallet.currency,
        status=wallet.status,
        ledger_entry=WalletLedgerEntryResponse.model_validate(entry),
        owner_user_id=wallet.user_id,
        replayed=replayed,
    )


@router.post(
    "/{wallet_id}/debit",
    response_model=InternalWalletOperationResponse,
)
async def debit_wallet(
    wallet_id: str,
    payload: InternalWalletDebitRequest,
    service: WalletService = Depends(get_wallet_service),
) -> InternalWalletOperationResponse:

    wallet, entry, replayed = await service.debit(
        wallet_id,
        actor_user_id=payload.actor_user_id,
        amount=payload.amount,
        currency=payload.currency,
        reference_id=payload.reference_id,
    )

    return InternalWalletOperationResponse(
        wallet_id=wallet.wallet_id,
        available_balance=wallet.balance,
        currency=wallet.currency,
        status=wallet.status,
        ledger_entry=WalletLedgerEntryResponse.model_validate(entry),
        owner_user_id=wallet.user_id,
        replayed=replayed,
    )
