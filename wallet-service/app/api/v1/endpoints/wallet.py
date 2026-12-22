import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.db.models.wallet_ledger import WalletLedger
from app.schemas.wallet import WalletLedgerEntryResponse

from fastapi import APIRouter, Depends, status

from app.api.v1.dependencies import get_current_auth_user_id, get_wallet_service
from app.schemas.wallet import WalletResponse
from app.services.wallet_service import WalletService

router = APIRouter(prefix="/wallet", tags=["wallet"])


@router.get("", response_model=WalletResponse, summary="Get the current user's wallet")
async def get_wallet(
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    wallet_service: WalletService = Depends(get_wallet_service),
) -> WalletResponse:
    wallet = await wallet_service.get_wallet(user_id)
    return WalletResponse.from_model(wallet)


@router.post(
    "/create",
    response_model=WalletResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a wallet for the current user (one per user)",
)
async def create_wallet(
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    wallet_service: WalletService = Depends(get_wallet_service),
) -> WalletResponse:
    wallet = await wallet_service.create_wallet(user_id)
    return WalletResponse.from_model(wallet)


@router.post("/freeze", response_model=WalletResponse, summary="Freeze the current user's wallet")
async def freeze_wallet(
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    wallet_service: WalletService = Depends(get_wallet_service),
) -> WalletResponse:
    wallet = await wallet_service.freeze_wallet(user_id)
    return WalletResponse.from_model(wallet)


@router.post("/unfreeze", response_model=WalletResponse, summary="Unfreeze the current user's wallet")
async def unfreeze_wallet(
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    wallet_service: WalletService = Depends(get_wallet_service),
) -> WalletResponse:
    wallet = await wallet_service.unfreeze_wallet(user_id)
    return WalletResponse.from_model(wallet)


@router.post("/close", response_model=WalletResponse, summary="Close the current user's wallet")
async def close_wallet(
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    wallet_service: WalletService = Depends(get_wallet_service),
) -> WalletResponse:
    wallet = await wallet_service.close_wallet(user_id)
    return WalletResponse.from_model(wallet)


@router.get("/ledger", response_model=list[WalletLedgerEntryResponse])
async def ledger(
    start: date | None = None,
    end: date | None = None,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    wallet_service: WalletService = Depends(get_wallet_service),
    session: AsyncSession = Depends(get_db),
):
    """UTC statement window. Reject truncation instead of reporting partial totals."""
    wallet = await wallet_service.get_wallet(user_id)
    stmt = select(WalletLedger).where(WalletLedger.wallet_id == wallet.id)
    if start and end and start > end:
        raise HTTPException(422, "Invalid date range")
    if start:
        stmt = stmt.where(WalletLedger.created_at >= datetime.combine(start, time.min, timezone.utc))
    if end and end < date.max:
        stop = datetime.combine(end + timedelta(days=1), time.min, timezone.utc)
        stmt = stmt.where(WalletLedger.created_at < stop)
    rows = await session.scalars(stmt.order_by(WalletLedger.created_at.desc(), WalletLedger.id.desc()).limit(501))
    entries = list(rows)
    if len(entries) > 500:
        raise HTTPException(422, "Select a shorter statement period")
    return entries
