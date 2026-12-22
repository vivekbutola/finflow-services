from pydantic import BaseModel


class WebhookAckResponse(BaseModel):
    received: bool
    processing_status: str
