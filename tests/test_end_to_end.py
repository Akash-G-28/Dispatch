import pytest

from app.orchestration.engine import prepare_workflow
from app.orchestration.executor import execute_approved_actions
from app.orchestration.planner import RuleBasedClassifier
from app.state.models import ApprovalRecord, RunStatus


@pytest.mark.asyncio
async def test_full_demo_flow(repository, connectors, make_run):
    run = make_run()
    prepared = await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    assert prepared.status == RunStatus.PENDING_APPROVAL
    assert "Solution Brief" in prepared.artifacts["solution_brief"]
    prepared.approval = ApprovalRecord(approved_by="control-owner")
    repository.transition(prepared, RunStatus.APPROVED)
    completed = await execute_approved_actions(prepared, connectors, repository)
    assert completed.status == RunStatus.COMPLETED
    assert len(completed.artifacts["issues"]) == 3
    assert completed.artifacts["slack_update"]["channel"]
