import asyncio
import hashlib
import subprocess
import sys

import pytest

from app.orchestration.engine import prepare_workflow
from app.orchestration.executor import execute_approved_actions
from app.orchestration.planner import RuleBasedClassifier
from app.state.models import ApprovalRecord, RunStatus, WorkflowRun
from app.state.transitions import validate_transition


def make_run(run_id: str = "run", title: str = "Demo") -> WorkflowRun:
    return WorkflowRun(
        run_id=run_id,
        idempotency_key=f"{run_id}-key",
        requester="tester",
        title=title,
        raw_request="Automate a useful internal workflow",
        approval_token_hash=hashlib.sha256(b"token").hexdigest(),
    )


@pytest.mark.asyncio
async def test_connector_failure_preserves_original_error(repository, connectors):
    run = make_run()
    repository.save(run)
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)

    async def fail(*args, **kwargs):
        raise RuntimeError("slack unavailable")

    connectors.slack.send_status = fail
    with pytest.raises(RuntimeError, match="slack unavailable"):
        await execute_approved_actions(run, connectors, repository)
    persisted = repository.get(run.run_id)
    assert persisted.status == RunStatus.FAILED
    assert persisted.error == "slack unavailable"


@pytest.mark.asyncio
async def test_issue_ledger_matches_returned_connector_value(repository, connectors):
    run = make_run()
    repository.save(run)
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)
    completed = await execute_approved_actions(run, connectors, repository)
    assert all("url" in issue for issue in completed.artifacts["issues"])
    replay = repository.get(run.run_id)
    assert replay.artifacts["issues"] == completed.artifacts["issues"]


def test_issue_number_is_deterministic_across_processes():
    script = (
        "from app.connectors.github_mcp import GitHubMCPConnector; import asyncio; "
        "print(asyncio.run(GitHubMCPConnector().create_issue('demo-org/r','t','b',approved=True))['number'])"
    )
    values = [
        subprocess.check_output([sys.executable, "-c", script], text=True).strip()
        for _ in range(2)
    ]
    assert values[0] == values[1]


@pytest.mark.asyncio
async def test_intake_failure_is_persisted_as_failed(repository, connectors):
    class FailingClassifier:
        async def classify(self, raw_request):
            raise RuntimeError("classifier unavailable")

    run = make_run()
    repository.save(run)
    with pytest.raises(RuntimeError, match="classifier unavailable"):
        await prepare_workflow(run, connectors, FailingClassifier(), repository)
    failed = repository.get(run.run_id)
    assert failed.status == RunStatus.FAILED
    assert failed.error == "classifier unavailable"


def test_drafted_cannot_execute():
    with pytest.raises(ValueError):
        validate_transition(RunStatus.DRAFTED, RunStatus.EXECUTING)


@pytest.mark.asyncio
async def test_retry_clears_stale_error(repository, connectors):
    run = make_run()
    repository.save(run)
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)
    run.error = "old failure"
    repository.save(run)
    completed = await execute_approved_actions(run, connectors, repository)
    assert completed.error is None


@pytest.mark.asyncio
async def test_repo_names_are_unique_across_runs(repository, connectors):
    runs = [make_run("run-a", "Same title"), make_run("run-b", "Same title")]
    for run in runs:
        repository.save(run)
        await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
        run.approval = ApprovalRecord(approved_by="owner")
        repository.transition(run, RunStatus.APPROVED)
    results = [await execute_approved_actions(run, connectors, repository) for run in runs]
    assert results[0].artifacts["repository"]["full_name"] != results[1].artifacts["repository"]["full_name"]


@pytest.mark.asyncio
async def test_concurrent_execution_only_claims_once(repository, connectors):
    run = make_run()
    repository.save(run)
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)
    first, second = await asyncio.gather(
        execute_approved_actions(repository.get(run.run_id), connectors, repository),
        execute_approved_actions(repository.get(run.run_id), connectors, repository),
    )
    assert first.status == second.status == RunStatus.COMPLETED
    assert len(repository.get(run.run_id).artifacts["issues"]) == 3
