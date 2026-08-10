import logging

from app.state.models import RunStatus, WorkflowRun
from app.state.repository import SQLiteRunRepository

logger = logging.getLogger(__name__)


def mark_failed(run: WorkflowRun, repository: SQLiteRunRepository, exc: Exception) -> None:
    """Record a failure on the run without masking the original error.

    Callers re-raise afterwards; persistence problems here are logged so the
    underlying failure still reaches the caller.
    """
    run.error = str(exc)
    try:
        repository.transition(run, RunStatus.FAILED, {"error": run.error})
        return
    except Exception:
        # Terminal states such as COMPLETED cannot enter FAILED; keep the error and audit it.
        logger.exception("Could not transition run %s to FAILED", run.run_id)
    try:
        repository.save(run)
        repository.audit(run.run_id, "run_failed", {"error": run.error, "status": run.status})
    except Exception:
        logger.exception("Could not persist failure for run %s", run.run_id)
