import os
import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from db.database import get_db, log_audit

JWT_SECRET = os.getenv("JWT_SECRET")
if not JWT_SECRET:
    raise RuntimeError(
        "JWT_SECRET is not configured. Add JWT_SECRET=<hex> to your .env "
        "(generate with: openssl rand -hex 32). See .env.example."
    )

JWT_ALGORITHM = "HS256"


def safe_actor_id(payload: dict | None) -> int | None:
    """Safely parse integer user id from JWT 'sub' claim."""
    if not payload or payload.get("sub") is None:
        return None
    try:
        return int(payload["sub"])
    except (TypeError, ValueError):
        return None


def _decode_bearer(authorization: str | None) -> dict:
    """Decode Bearer JWT. Raise 401 on missing/malformed/invalid/expired."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed Authorization header",
        )
    token = authorization.split(" ", 1)[1]
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as err:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired") from err
    except jwt.PyJWTError as err:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from err


async def maybe_decode_bearer(authorization: str | None = Header(default=None)) -> dict | None:
    """Optional Bearer JWT decode for public routes — returns None if missing/invalid."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.split(" ", 1)[1]
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None


async def require_operator(authorization: str | None = Header(default=None)):
    """FastAPI dependency: require operator or admin JWT in the Authorization header."""
    payload = _decode_bearer(authorization)
    if payload.get("role") not in {"operator", "admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Operator role required")
    return payload


async def require_admin(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """FastAPI dependency: require admin JWT. Logs denied attempts best-effort."""
    payload = _decode_bearer(authorization)
    if payload.get("role") != "admin":
        log_audit(
            db,
            payload,
            "admin.denied",
            target_type="route",
            target_id=request.url.path,
            details={"method": request.method},
            status="denied",
            request=request,
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    return payload
