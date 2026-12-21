import json
import logging
import os
import re
import time
import uuid

from fastapi import HTTPException

logger = logging.getLogger("orion.errors")
access_logger = logging.getLogger("orion.access")

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def sanitize_request_id(raw_value: str | None) -> str:
    """Accept short safe caller X-Request-ID values; otherwise mint a fresh UUID4 hex."""
    if raw_value and _SAFE_REQUEST_ID_RE.match(raw_value):
        return raw_value
    return uuid.uuid4().hex


def log_access_event(
    *,
    request_id: str,
    method: str,
    path: str,
    status_code: int,
    duration_ms: float,
) -> None:
    """Emit a single-line structured JSON access event without headers, bodies, or query strings."""
    payload = {
        "event": "http_access",
        "request_id": request_id,
        "method": method,
        "path": path,
        "status_code": int(status_code),
        "duration_ms": round(float(duration_ms), 2),
        "ts": round(time.time(), 3),
    }
    access_logger.info(json.dumps(payload, separators=(",", ":")))


def init_optional_sentry() -> bool:
    """Initialize Sentry error tracking only when SENTRY_DSN is set and sentry-sdk is installed."""
    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk  # type: ignore[import-not-found]
    except ImportError:
        logger.warning("SENTRY_DSN is set, but optional package 'sentry-sdk' is not installed; skipping Sentry.")
        return False
    sentry_sdk.init(dsn=dsn, send_default_pii=False)
    logger.info("Sentry error tracking initialized (send_default_pii=False).")
    return True


def _log_and_raise(
    e: Exception,
    context: str,
    status: int = 500,
    detail: str = "Internal error; see server logs",
):
    """Log full exception with context, raise HTTPException with generic detail."""
    logger.exception("%s: %s", context, type(e).__name__)
    raise HTTPException(status_code=status, detail=detail)
