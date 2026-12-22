import secrets
import uuid

from fastapi import HTTPException, APIRouter, Depends, Query, status

from app.api.v1.dependencies import (
    get_current_auth_user_id,
    get_idempotency_repository,
    get_payment_service,
    get_payment_provider,
    get_webhook_service,
)
from app.api.v1.idempotency import get_idempotency_key, run_with_idempotency
from app.models.payment import PaymentStatus, PaymentType
from app.repositories.idempotency_repository import IdempotencyRepository
from app.schemas.payment import (
    CancelPaymentRequest,
    CreatePaymentRequest,
    PaymentListResponse,
    PaymentResponse,
    PaymentStatusResponse,
)
from app.services.payment_service import PaymentService

router = APIRouter(prefix="/payments", tags=["payments"])


def _generate_payment_reference() -> str:
    return f"PAY-{secrets.token_hex(10).upper()}"


@router.post(
    "",
    response_model=PaymentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate a payment (add money or withdrawal)",
)
async def create_payment(
    payload: CreatePaymentRequest,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    payment_service: PaymentService = Depends(get_payment_service),
    idempotency_repo: IdempotencyRepository = Depends(get_idempotency_repository),
    idempotency_key: str | None = Depends(get_idempotency_key),
) -> PaymentResponse:
    async def _do() -> PaymentResponse:
        payment_reference = _generate_payment_reference()
        if payload.payment_type == PaymentType.ADD_MONEY:
            checkout = await payment_service.initiate_add_money(
                user_id=user_id,
                amount=payload.amount,
                currency=payload.currency,
                description=payload.description,
                payment_reference=payment_reference,
                idempotency_key=idempotency_key,
            )
            return PaymentResponse.from_model(checkout.payment, checkout_url=checkout.checkout_url)

        payment = await payment_service.initiate_withdrawal(
            user_id=user_id,
            amount=payload.amount,
            currency=payload.currency,
            description=payload.description,
            payment_reference=payment_reference,
            idempotency_key=idempotency_key,
        )
        return PaymentResponse.from_model(payment)

    result = await run_with_idempotency(
        idempotency_repo=idempotency_repo,
        endpoint="POST /api/v1/payments",
        idempotency_key=idempotency_key,
        user_id=user_id,
        request_payload=payload.model_dump(mode="json"),
        status_code=status.HTTP_201_CREATED,
        handler=_do,
    )
    return result


@router.get(
    "", response_model=PaymentListResponse, summary="List the authenticated user's payments"
)
async def list_payments(
    status_filter: PaymentStatus | None = Query(default=None, alias="status"),
    payment_type: PaymentType | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentListResponse:
    items, total = await payment_service.list_payments(
        user_id=user_id,
        status=status_filter,
        payment_type=payment_type,
        page=page,
        page_size=page_size,
    )
    return PaymentListResponse(
        items=[PaymentResponse.from_model(p) for p in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{payment_id}", response_model=PaymentResponse, summary="Get payment details")
async def get_payment(
    payment_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentResponse:
    payment = await payment_service.get_payment(payment_id=payment_id, user_id=user_id)
    return PaymentResponse.from_model(payment)


@router.get(
    "/{payment_id}/status",
    response_model=PaymentStatusResponse,
    summary="Get the current payment status",
)
async def get_payment_status(
    payment_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentStatusResponse:
    payment = await payment_service.get_payment(payment_id=payment_id, user_id=user_id)
    return PaymentStatusResponse(
        id=payment.id,
        status=payment.status,
        failure_code=payment.failure_code,
        failure_message=payment.failure_message,
        updated_at=payment.updated_at,
    )


@router.post(
    "/{payment_id}/cancel", response_model=PaymentResponse, summary="Cancel an eligible payment"
)
async def cancel_payment(
    payment_id: uuid.UUID,
    payload: CancelPaymentRequest = CancelPaymentRequest(),
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentResponse:
    payment = await payment_service.cancel_payment(
        payment_id=payment_id, user_id=user_id, reason=payload.reason
    )
    return PaymentResponse.from_model(payment)


@router.post("/{payment_id}/simulate-success", response_model=PaymentResponse)
async def simulate_success(
    payment_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_auth_user_id),
    service: PaymentService = Depends(get_payment_service),
    provider=Depends(get_payment_provider),
    webhook=Depends(get_webhook_service),
):
    """Finish an owned mock checkout without giving signing credentials to the browser."""
    from app.core.config import settings
    from app.providers.base import ProviderPaymentStatus
    from app.providers.mock_provider import MockPaymentProvider

    if not (settings.ENABLE_MOCK_CHECKOUT and settings.APP_ENV in {"development", "test"}
            and isinstance(provider, MockPaymentProvider)):
        raise HTTPException(404, "Mock checkout disabled")
    payment = await service.get_payment(payment_id=payment_id, user_id=user_id)
    if (payment.provider_name != "mock" or payment.payment_type != PaymentType.ADD_MONEY
            or not payment.provider_payment_id):
        raise HTTPException(409, "No confirmed mock checkout for this payment")
    if payment.status.value in {"PENDING", "PROCESSING"}:
        raw, headers = provider.build_webhook_request(
            provider_payment_id=payment.provider_payment_id,
            status=ProviderPaymentStatus.SUCCEEDED,
            event_id=f"checkout-{payment_id}",
        )
        await webhook.process_webhook(provider=provider, raw_body=raw, headers=headers)
    current = await service.get_payment(payment_id=payment_id, user_id=user_id)
    return PaymentResponse.from_model(current)
