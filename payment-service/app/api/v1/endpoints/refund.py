import uuid

from fastapi import APIRouter, Depends, status

from app.api.v1.dependencies import (
    get_current_auth_user_id,
    get_idempotency_repository,
    get_refund_service,
)
from app.api.v1.idempotency import get_idempotency_key, run_with_idempotency
from app.repositories.idempotency_repository import IdempotencyRepository
from app.schemas.refund import CreateRefundRequest, RefundListResponse, RefundResponse
from app.services.refund_service import RefundService

payment_router = APIRouter(prefix="/payments", tags=["refunds"])
refund_router = APIRouter(prefix="/refunds", tags=["refunds"])


@payment_router.post(
    "/{payment_id}/refunds",
    response_model=RefundResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate a full or partial refund",
)
async def create_refund(
    payment_id: uuid.UUID,
    payload: CreateRefundRequest,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    refund_service: RefundService = Depends(get_refund_service),
    idempotency_repo: IdempotencyRepository = Depends(get_idempotency_repository),
    idempotency_key: str | None = Depends(get_idempotency_key),
) -> RefundResponse:
    async def _do() -> RefundResponse:
        refund = await refund_service.initiate_refund(
            payment_id=payment_id,
            user_id=user_id,
            amount=payload.amount,
            reason=payload.reason,
            idempotency_key=idempotency_key,
        )
        return RefundResponse.from_model(refund)

    request_payload = payload.model_dump(mode="json")
    request_payload["payment_id"] = str(payment_id)

    result = await run_with_idempotency(
        idempotency_repo=idempotency_repo,
        endpoint="POST /api/v1/payments/{payment_id}/refunds",
        idempotency_key=idempotency_key,
        user_id=user_id,
        request_payload=request_payload,
        status_code=status.HTTP_201_CREATED,
        handler=_do,
    )
    return result


@payment_router.get(
    "/{payment_id}/refunds", response_model=RefundListResponse, summary="List refunds for a payment"
)
async def list_refunds(
    payment_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    refund_service: RefundService = Depends(get_refund_service),
) -> RefundListResponse:
    refunds = await refund_service.list_refunds_for_payment(payment_id=payment_id, user_id=user_id)
    return RefundListResponse(items=[RefundResponse.from_model(r) for r in refunds])


@refund_router.get("/{refund_id}", response_model=RefundResponse, summary="Get refund details")
async def get_refund(
    refund_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    refund_service: RefundService = Depends(get_refund_service),
) -> RefundResponse:
    refund = await refund_service.get_refund(refund_id=refund_id, user_id=user_id)
    return RefundResponse.from_model(refund)
