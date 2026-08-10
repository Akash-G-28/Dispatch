import hashlib
import secrets

from fastapi import Header, HTTPException, status

from app.core.config import get_settings
from app.state.models import WorkflowRun, utcnow


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
) -> None:
    """Authenticate the caller with a static API key.

    Local development runs without a key. Any other environment refuses to serve
    requests until `API_KEY` is configured.
    """
    settings = get_settings()
    if not settings.api_key:
        if settings.is_local:
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="API_KEY is not configured; refusing to serve authenticated routes",
        )
    presented = x_api_key
    if not presented and authorization and authorization.lower().startswith("bearer "):
        presented = authorization.split(" ", 1)[1].strip()
    if not presented or not secrets.compare_digest(presented, settings.api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )


def verify_approval_token(run: WorkflowRun, presented_token: str) -> None:
    if not run.approval_token_hash or not secrets.compare_digest(
        run.approval_token_hash, token_hash(presented_token)
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid approval token")
    if run.approval_token_expires_at and run.approval_token_expires_at <= utcnow():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Approval token expired")
