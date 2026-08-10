from fastapi import Depends, HTTPException

from app.connectors import Connectors
from app.core.security import token_matches
from app.state.models import WorkflowRun, utcnow
from app.state.repository import RunNotFoundError, SQLiteRunRepository


def get_repository() -> SQLiteRunRepository:
    from app.main import repository
    return repository


def get_connectors() -> Connectors:
    from app.main import connectors
    return connectors


def load_run(run_id: str, repository: SQLiteRunRepository = Depends(get_repository)) -> WorkflowRun:
    try:
        return repository.get(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Run not found") from exc


def require_approval_token(run: WorkflowRun, approval_token: str) -> None:
    if not token_matches(run.approval_token_hash, approval_token):
        raise HTTPException(status_code=403, detail="Invalid approval token")
    if run.approval_token_expires_at and run.approval_token_expires_at <= utcnow():
        raise HTTPException(status_code=403, detail="Approval token expired")
