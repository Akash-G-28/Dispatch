import hashlib
import logging
import re

from app.connectors import Connectors
from app.orchestration.failures import mark_failed
from app.state.models import RunStatus, WorkflowRun
from app.state.repository import SQLiteRunRepository

logger = logging.getLogger(__name__)


def _hash_suffix(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:8]


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower())
    slug = slug[:60].strip("-")
    return slug or f"dispatch-{_hash_suffix(value)}"


async def execute_approved_actions(
    run: WorkflowRun, connectors: Connectors, repository: SQLiteRunRepository
) -> WorkflowRun:
    if run.status not in {RunStatus.APPROVED, RunStatus.FAILED} or not run.approval:
        raise PermissionError("Run must have a verified approval before execution")
    run.error = None
    if not repository.claim_execution(run):
        return repository.get(run.run_id)
    try:
        base_name = _slug(run.title)
        suffix = _hash_suffix(run.run_id)
        repo_name = f"{base_name[:51].rstrip('-')}-{suffix}"
        repo_result, _ = await repository.async_effect(
            f"{run.run_id}:github:create_repo:{repo_name}", run.run_id,
            lambda: connectors.github.create_repo(repo_name, run.raw_request, approved=True),
        )
        issues = []
        for title in ("Validate use case and data controls", "Build approval-gated workflow", "Add evaluation and observability"):
            action_key = f"{run.run_id}:github:create_issue:{_slug(title)}"
            cached, _ = await repository.async_effect(
                action_key, run.run_id,
                lambda title=title: connectors.github.create_issue(
                    repo_result["full_name"], title, "Starter delivery task", approved=True
                ),
            )
            issues.append(cached)
        run.artifacts.update({"repository": repo_result, "issues": issues})
        repository.transition(run, RunStatus.COMPLETED)
    except Exception as exc:
        logger.exception("Delivery execution failed for run %s", run.run_id)
        mark_failed(run, repository, exc)
        raise
    await _notify_completion(run, connectors, repository)
    return run


async def _notify_completion(
    run: WorkflowRun, connectors: Connectors, repository: SQLiteRunRepository
) -> None:
    """Publish the completion update. Delivery already succeeded and the run is
    COMPLETED, so a notification failure is surfaced on the run and in the audit
    trail rather than rolling the run back into FAILED."""
    repository_url = run.artifacts.get("repository", {}).get("url", "")
    try:
        run.artifacts["slack_update"], _ = await repository.async_effect(
            f"{run.run_id}:slack:completion",
            run.run_id,
            lambda: connectors.slack.send_status(
                f"Run {run.run_id} completed: {repository_url}", state_changed=True
            ),
        )
    except Exception as exc:
        logger.exception("Completion notification failed for run %s", run.run_id)
        run.artifacts["slack_update"] = {"status": "failed", "error": str(exc)}
        repository.audit(run.run_id, "notification_failed", {"error": str(exc)})
    repository.save(run)
