from time import monotonic

from fastapi import Depends, FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_db

configure_logging()
logger = get_logger(__name__)
app = FastAPI(title=settings.APP_NAME)
app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS,
                   allow_methods=["GET", "POST", "PATCH"], allow_headers=["Authorization", "Content-Type"])
requests = Counter("finflow_notification_requests_total", "Completed requests", ["route", "status"])


@app.middleware("http")
async def observe(request, call_next):
    start = monotonic()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        route = getattr(request.scope.get("route"), "path", "unknown")
        requests.labels(route, str(status)).inc()
        logger.info("request", extra={"route": route, "status": status,
                                     "duration_ms": round((monotonic() - start) * 1000)})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/health/ready")
async def ready(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
async def metrics():
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


from app.routes import router

app.include_router(router, prefix=settings.API_V1_PREFIX)
