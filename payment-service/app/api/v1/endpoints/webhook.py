from fastapi import APIRouter, Depends, Request, status

from app.api.v1.dependencies import get_webhook_service
from app.providers import get_provider_by_name
from app.schemas.webhook import WebhookAckResponse
from app.services.webhook_service import WebhookService

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post(
    "/{provider_name}",
    response_model=WebhookAckResponse,
    status_code=status.HTTP_200_OK,
    summary="Receive a payment provider webhook",
)
async def receive_webhook(
    provider_name: str,
    request: Request,
    webhook_service: WebhookService = Depends(get_webhook_service),
) -> WebhookAckResponse:
    # Webhooks authenticate via provider signature verification, not a user
    # JWT -- deliberately no `get_current_auth_user_id` dependency here. The
    # exact, unmodified request bytes are required for signature
    # verification, so the raw body is read directly rather than via a
    # Pydantic model that would re-serialize (and potentially reorder/
    # reformat) it first.
    from fastapi import HTTPException
    from app.core.config import settings
    if provider_name != settings.PAYMENT_PROVIDER:
        raise HTTPException(404, "Unknown provider")
    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > 65536:
            raise HTTPException(413, "Webhook too large")
        buffer.extend(chunk)
    raw_body = bytes(buffer)
    headers = {k.lower(): v for k, v in request.headers.items()}

    provider = get_provider_by_name(provider_name)
    event = await webhook_service.process_webhook(
        provider=provider, raw_body=raw_body, headers=headers
    )
    return WebhookAckResponse(received=True, processing_status=event.processing_status.value)
