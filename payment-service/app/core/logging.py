import json
import logging
import sys
from typing import Any

from app.core.config import settings

_RESERVED_LOG_RECORD_ATTRS = {
    "args",
    "asctime",
    "created",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "thread",
    "threadName",
    "taskName",
}

# Keys that must never reach the logs even if accidentally passed as `extra`
# -- defense in depth alongside never putting these in `extra` in the first
# place anywhere in this codebase.
_REDACTED_KEYS = {
    "card_number",
    "cvv",
    "card_cvv",
    "password",
    "authorization",
    "webhook_secret",
    "provider_api_key",
    "jwt_secret_key",
    "access_token",
    "raw_body",
}


class JSONFormatter(logging.Formatter):
    """Dependency-free structured JSON log formatter, compatible with
    Grafana Loki / EKS log collection (one JSON object per line)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "service": settings.APP_NAME,
            "env": settings.APP_ENV,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        for key, value in record.__dict__.items():
            if key in _RESERVED_LOG_RECORD_ATTRS:
                continue
            if key.lower() in _REDACTED_KEYS:
                payload[key] = "***redacted***"
                continue
            payload[key] = value

        return json.dumps(payload, default=str)


def configure_logging() -> None:
    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL)
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter())
    root.addHandler(handler)

    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.DB_ECHO else logging.WARNING
    )


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
