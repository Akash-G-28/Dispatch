import logging

from fastapi import Depends, HTTPException, status

from app.connectors import Connectors
from app.core.security import token_matches
from app.state.models import WorkflowRun, utcnow
from app.state.repository import RepositoryError, RunNotFoundError, SQLiteRunRepository

logger = logging.getLogger(__name__)


def get_repository() -> SQLiteRunRepository:
    from app.main import repository
    return repository


def get_connectors() -> Connectors:
    from app.main import connectors
    return connectors


def storage_unavailable(exc: Exception) -> HTTPException:
    logger.exception("Workflow storage error: %s", exc)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Workflow storage is unavailable"
    )


def load_run(run_id: str, repository: SQLiteRunRepository = Depends(get_repository)) -> WorkflowRun:
    try:
        return repository.get(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Run not found") from exc
    except RepositoryError as exc:
        raise storage_unavailable(exc) from exc


def require_approval_token(run: WorkflowRun, approval_token: str) -> None:
    if not token_matches(run.approval_token_hash, approval_token):
        raise HTTPException(status_code=403, detail="Invalid approval token")
    if run.approval_token_expires_at and run.approval_token_expires_at <= utcnow():
        raise HTTPException(status_code=403, detail="Approval token expired")
