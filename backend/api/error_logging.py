import logging
from fastapi import HTTPException

logger = logging.getLogger("orion.errors")


def _log_and_raise(
    e: Exception,
    context: str,
    status: int = 500,
    detail: str = "Internal error; see server logs",
):
    """Log full exception with context, raise HTTPException with generic detail."""
    logger.exception("%s: %s", context, type(e).__name__)
    raise HTTPException(status_code=status, detail=detail)
