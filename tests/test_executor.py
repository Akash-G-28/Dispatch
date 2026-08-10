import pytest

from app.orchestration.executor import _slug, execute_approved_actions
from app.state.models import ApprovalRecord, RunStatus, WorkflowRun


def make_run(title: str = "Monthly commentary") -> WorkflowRun:
    return WorkflowRun(
        run_id="run-1",
        idempotency_key="idem-0001",
        requester="demo",
        title=title,
        raw_request="Automate monthly portfolio commentary drafting",
    )


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Monthly Commentary", "monthly-commentary"),
        ("  Spaces & symbols!  ", "spaces-symbols"),
        ("***", None),
        ("x" * 80, "x" * 60),
    ],
)
def test_slug_normalizes_titles(title, expected):
    result = _slug(title)
    assert result == expected if expected else result.startswith("dispatch-")


async def test_execution_requires_approved_status(repository, connectors):
    run = make_run()
    repository.save(run)
    with pytest.raises(PermissionError):
        await execute_approved_actions(run, connectors, repository)


async def test_execution_requires_an_approval_record(repository, connectors):
    run = make_run()
    run.status = RunStatus.APPROVED
    repository.save(run)
    with pytest.raises(PermissionError):
        await execute_approved_actions(run, connectors, repository)


async def test_connector_failure_marks_run_failed_and_records_error(repository, connectors):
    run = make_run()
    run.status = RunStatus.APPROVED
    run.approval = ApprovalRecord(approved_by="owner")
    repository.save(run)

    async def boom(*args, **kwargs):
        raise RuntimeError("github unavailable")

    connectors.github.create_repo = boom
    with pytest.raises(RuntimeError, match="github unavailable"):
        await execute_approved_actions(run, connectors, repository)
    stored = repository.get(run.run_id)
    assert stored.status == RunStatus.FAILED
    assert stored.error == "github unavailable"


async def test_cached_issue_effects_skip_the_connector_call(repository, connectors):
    run = make_run()
    run.status = RunStatus.APPROVED
    run.approval = ApprovalRecord(approved_by="owner")
    repository.save(run)
    for title in (
        "Validate use case and data controls",
        "Build approval-gated workflow",
        "Add evaluation and observability",
    ):
        repository.effect(
            f"{run.run_id}:github:create_issue:{_slug(title)}",
            run.run_id,
            lambda title=title: {"number": 1, "title": title},
        )

    async def fail(*args, **kwargs):
        raise AssertionError("connector must not be called for a cached effect")

    connectors.github.create_issue = fail
    completed = await execute_approved_actions(run, connectors, repository)
    assert [issue["number"] for issue in completed.artifacts["issues"]] == [1, 1, 1]
    assert "url" not in completed.artifacts["issues"][0]


async def test_failed_run_can_be_retried_without_duplicating_effects(repository, connectors):
    run = make_run()
    run.status = RunStatus.FAILED
    run.approval = ApprovalRecord(approved_by="owner")
    repository.save(run)
    completed = await execute_approved_actions(run, connectors, repository)
    assert completed.status == RunStatus.COMPLETED
    assert completed.artifacts["repository"]["full_name"].startswith("demo-org/monthly-commentary-")
    assert [issue["number"] for issue in completed.artifacts["issues"]] == [
        issue["number"] for issue in repository.get(run.run_id).artifacts["issues"]
    ]
