import asyncio
import subprocess
import sys

import pytest

from app.orchestration.engine import prepare_workflow
from app.orchestration.executor import _slug, execute_approved_actions
from app.orchestration.planner import RuleBasedClassifier
from app.state.models import ApprovalRecord, RunStatus
from app.state.transitions import validate_transition


@pytest.mark.asyncio
async def test_completion_notification_failure_is_non_fatal(repository, connectors, make_run):
    run = make_run()
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)

    async def fail(*args, **kwargs):
        raise RuntimeError("slack unavailable")

    connectors.slack.send_status = fail
    completed = await execute_approved_actions(run, connectors, repository)
    assert completed.status == RunStatus.COMPLETED
    assert completed.artifacts["slack_update"]["status"] == "failed"
    assert repository.get(run.run_id).artifacts["slack_update"]["error"] == "slack unavailable"
    with repository._session("audit check", write=False) as db:
        assert db.execute(
            "SELECT 1 FROM audit_events WHERE run_id = ? AND event = 'notification_failed'",
            (run.run_id,),
        ).fetchone()


def test_slug_truncates_then_strips_and_handles_non_ascii():
    assert not _slug("a" * 60 + "!").endswith("-")
    assert _slug("漢字タイトル").startswith("dispatch-")


def test_drafted_cannot_execute():
    with pytest.raises(ValueError):
        validate_transition(RunStatus.DRAFTED, RunStatus.EXECUTING)


@pytest.mark.asyncio
async def test_retry_clears_stale_error(repository, connectors, make_run):
    run = make_run()
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)
    run.error = "old failure"
    repository.save(run)
    completed = await execute_approved_actions(run, connectors, repository)
    assert completed.error is None


@pytest.mark.asyncio
async def test_repo_names_are_unique_across_runs(repository, connectors, make_run):
    first = make_run(run_id="run-a", idempotency_key="key-a", title="Same title")
    second = make_run(run_id="run-b", idempotency_key="key-b", title="Same title")
    for run in (first, second):
        await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
        run.approval = ApprovalRecord(approved_by="owner")
        repository.transition(run, RunStatus.APPROVED)
    results = [
        await execute_approved_actions(run, connectors, repository) for run in (first, second)
    ]
    assert results[0].artifacts["repository"]["full_name"] != results[1].artifacts["repository"]["full_name"]


def test_issue_number_is_deterministic_across_processes():
    script = (
        "from app.connectors.github_mcp import demo_issue_payload; "
        "print(demo_issue_payload('demo-org/r', 'title')['number'])"
    )
    values = [
        subprocess.check_output([sys.executable, "-c", script], text=True).strip()
        for _ in range(2)
    ]
    assert values[0] == values[1]


@pytest.mark.asyncio
async def test_concurrent_execution_only_claims_once(repository, connectors, make_run):
    run = make_run()
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)
    first, second = await asyncio.gather(
        execute_approved_actions(repository.get(run.run_id), connectors, repository),
        execute_approved_actions(repository.get(run.run_id), connectors, repository),
    )
    assert {first.status, second.status} <= {RunStatus.EXECUTING, RunStatus.COMPLETED}
    assert repository.get(run.run_id).status == RunStatus.COMPLETED
