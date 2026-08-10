from app.orchestration.drafter import draft_solution_brief
from app.orchestration.engine import prepare_workflow
from app.orchestration.planner import RuleBasedClassifier
from app.state.models import RunStatus, WorkflowRun


def make_run(title: str = "Exposure commentary", request: str = "Automate monthly commentary"):
    return WorkflowRun(
        run_id="run-1",
        idempotency_key="idem-0001",
        requester="demo",
        title=title,
        raw_request=request,
    )


async def test_prepare_workflow_records_classification_standards_and_brief(repository, connectors):
    run = make_run()
    repository.save(run)
    prepared = await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    assert prepared.status == RunStatus.PENDING_APPROVAL
    assert prepared.classification["use_case_type"] == "document_generation"
    assert prepared.pending_write_actions == prepared.classification["write_actions"]
    assert len(prepared.artifacts["standards"]) == 3
    assert repository.get(run.run_id).status == RunStatus.PENDING_APPROVAL


async def test_prepare_workflow_leaves_no_write_artifacts_before_approval(repository, connectors):
    run = make_run()
    repository.save(run)
    prepared = await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    assert "repository" not in prepared.artifacts
    assert prepared.approval is None


async def test_public_documentation_request_is_medium_sensitivity_document_intelligence():
    result = await RuleBasedClassifier().classify(
        "Summarize public product documentation for support staff"
    )
    assert result.data_sensitivity == "MEDIUM"
    assert result.recommended_pattern == "document intelligence"
    assert result.use_case_type == "workflow_automation"
    assert (result.value_score, result.risk_score) == (6, 5)


async def test_brief_includes_sensitivity_pattern_and_standards():
    run = make_run(title="Exposure commentary", request="Automate monthly exposure commentary")
    classification = await RuleBasedClassifier().classify(run.raw_request)
    brief = await draft_solution_brief(
        run, classification, [{"title": "Human approval for external side effects"}]
    )
    assert "# Solution Brief: Exposure commentary" in brief
    assert "**HIGH**" in brief
    assert "Human approval for external side effects" in brief


async def test_brief_states_when_no_standards_apply():
    run = make_run()
    classification = await RuleBasedClassifier().classify(run.raw_request)
    assert "No matching standards" in await draft_solution_brief(run, classification, [])
