import hashlib
import secrets

from fastapi import Header, HTTPException, status

from app.core.config import get_settings


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_matches(expected_hash: str | None, token: str) -> bool:
    if not expected_hash:
        return False
    return secrets.compare_digest(expected_hash, token_hash(token))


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
