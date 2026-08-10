import logging
import re

from app.connectors import Connectors
from app.connectors.github_mcp import demo_issue_payload, demo_repo_payload
from app.orchestration.failures import mark_failed
from app.state.models import RunStatus, WorkflowRun
from app.state.repository import SQLiteRunRepository

logger = logging.getLogger(__name__)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:60] or "ai-delivery-project"


async def execute_approved_actions(
    run: WorkflowRun, connectors: Connectors, repository: SQLiteRunRepository
) -> WorkflowRun:
    if run.status not in {RunStatus.APPROVED, RunStatus.FAILED} or not run.approval:
        raise PermissionError("Run must have a verified approval before execution")
    repository.transition(run, RunStatus.EXECUTING)
    try:
        repo_name = _slug(run.title)
        repo_result, _ = repository.effect(
            f"{run.run_id}:github:create_repo:{repo_name}", run.run_id,
            lambda: demo_repo_payload(repo_name),
        )
        # The connector enforces policy and emits the trace; the durable effect ledger owns replay safety.
        await connectors.github.create_repo(repo_name, run.raw_request, approved=True)
        issues = []
        for title in ("Validate use case and data controls", "Build approval-gated workflow", "Add evaluation and observability"):
            action_key = f"{run.run_id}:github:create_issue:{_slug(title)}"
            cached, created = repository.effect(
                action_key, run.run_id,
                lambda title=title: demo_issue_payload(repo_result["full_name"], title),
            )
            if created:
                traced_result = await connectors.github.create_issue(repo_result["full_name"], title, "Starter delivery task", approved=True)
                cached.update(traced_result)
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
        run.artifacts["slack_update"] = await connectors.slack.send_status(
            f"Run {run.run_id} completed: {repository_url}", state_changed=True
        )
    except Exception as exc:
        logger.exception("Completion notification failed for run %s", run.run_id)
        run.artifacts["slack_update"] = {"status": "failed", "error": str(exc)}
        repository.audit(run.run_id, "notification_failed", {"error": str(exc)})
    repository.save(run)
