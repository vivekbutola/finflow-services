from fastapi import APIRouter

from app.api.v1.endpoints import payment as payment_endpoints
from app.api.v1.endpoints import refund as refund_endpoints
from app.api.v1.endpoints import webhook as webhook_endpoints

api_router = APIRouter()
api_router.include_router(payment_endpoints.router)
api_router.include_router(refund_endpoints.payment_router)
api_router.include_router(refund_endpoints.refund_router)
api_router.include_router(webhook_endpoints.router)
