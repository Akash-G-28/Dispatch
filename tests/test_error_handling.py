import importlib
import secrets

import pytest

from app.core.config import get_settings
from app.orchestration.engine import WorkflowPreparationError, prepare_workflow
from app.orchestration.executor import execute_approved_actions
from app.orchestration.planner import RuleBasedClassifier
from app.state.models import ApprovalRecord, RunStatus, WorkflowRun
from app.state.repository import (
    DuplicateIdempotencyKeyError,
    RepositoryError,
    RunNotFoundError,
)


async def approved_run(repository, connectors, make_run) -> WorkflowRun:
    run = make_run()
    await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    run.approval = ApprovalRecord(approved_by="owner")
    repository.transition(run, RunStatus.APPROVED)
    return run


@pytest.mark.asyncio
async def test_preparation_failure_marks_run_failed_and_propagates(repository, connectors, make_run):
    run = make_run()

    async def broken_standards(_use_case_type: str) -> list[dict]:
        raise RuntimeError("notion unreachable")

    connectors.notion.get_relevant_standards = broken_standards
    with pytest.raises(WorkflowPreparationError) as excinfo:
        await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    stored = repository.get(run.run_id)
    assert stored.status == RunStatus.FAILED
    assert "notion unreachable" in stored.error


@pytest.mark.asyncio
async def test_execution_failure_marks_run_failed_and_reraises(repository, connectors, make_run):
    run = await approved_run(repository, connectors, make_run)

    async def broken_create_repo(*_args, **_kwargs) -> dict:
        raise RuntimeError("github unreachable")

    connectors.github.create_repo = broken_create_repo
    with pytest.raises(RuntimeError, match="github unreachable"):
        await execute_approved_actions(run, connectors, repository)
    stored = repository.get(run.run_id)
    assert stored.status == RunStatus.FAILED
    assert stored.error == "github unreachable"


@pytest.mark.asyncio
async def test_notification_failure_is_recorded_without_losing_completion(
    repository, connectors, make_run
):
    run = await approved_run(repository, connectors, make_run)

    async def broken_send_status(*_args, **_kwargs) -> dict:
        raise RuntimeError("slack unreachable")

    connectors.slack.send_status = broken_send_status
    completed = await execute_approved_actions(run, connectors, repository)
    assert completed.status == RunStatus.COMPLETED
    stored = repository.get(run.run_id)
    assert stored.status == RunStatus.COMPLETED
    assert stored.artifacts["slack_update"] == {"status": "failed", "error": "slack unreachable"}


def test_effect_ledger_does_not_record_failed_operations(repository):
    calls = 0

    def operation() -> dict:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("connector timeout")
        return {"id": calls}

    with pytest.raises(RuntimeError, match="connector timeout"):
        repository.effect("retryable-action", "run", operation)
    result, created = repository.effect("retryable-action", "run", operation)
    assert (result, created) == ({"id": 2}, True)


def test_duplicate_idempotency_key_raises_typed_error(make_run):
    make_run(run_id="run-a", idempotency_key="shared-key-1")
    with pytest.raises(DuplicateIdempotencyKeyError):
        make_run(run_id="run-b", idempotency_key="shared-key-1")


def test_corrupt_payload_raises_repository_error(repository, make_run):
    run = make_run()
    with repository._session("test corruption", write=True) as db:
        db.execute("UPDATE runs SET payload = ? WHERE run_id = ?", ("{}", run.run_id))
    with pytest.raises(RepositoryError):
        repository.get(run.run_id)


def test_missing_run_error_message_names_the_run(repository):
    with pytest.raises(RunNotFoundError) as excinfo:
        repository.get("absent")
    assert str(excinfo.value) == "Run not found: absent"


def test_failed_save_leaves_run_status_unchanged(repository, make_run):
    run = make_run()

    def broken_save(_run: WorkflowRun) -> WorkflowRun:
        raise RepositoryError("database locked")

    repository.save = broken_save
    with pytest.raises(RepositoryError):
        repository.transition(run, RunStatus.CLASSIFIED)
    assert run.status == RunStatus.RECEIVED


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    get_settings.cache_clear()
    import app.main

    main = importlib.reload(app.main)
    with TestClient(main.app, raise_server_exceptions=False) as test_client:
        yield test_client, main
    get_settings.cache_clear()


def test_health_reports_unavailable_storage(client):
    test_client, main = client

    def broken_healthcheck() -> None:
        raise RepositoryError("disk gone")

    main.repository.healthcheck = broken_healthcheck
    response = test_client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"


def test_create_run_returns_502_when_preparation_fails(client):
    test_client, main = client

    async def broken_standards(_use_case_type: str) -> list[dict]:
        raise RuntimeError("notion unreachable")

    main.connectors.notion.get_relevant_standards = broken_standards
    response = test_client.post("/runs", json={
        "requester": "demo", "title": "Exposure commentary",
        "raw_request": "Automate monthly exposure commentary generation",
        "idempotency_key": "prep-failure-001",
    })
    assert response.status_code == 502
    assert "preparation failed" in response.json()["detail"]


def test_storage_failure_returns_503(client):
    test_client, main = client

    def broken_lookup(_key: str) -> None:
        raise RepositoryError("database locked")

    main.repository.get_by_idempotency_key = broken_lookup
    response = test_client.post("/runs", json={
        "requester": "demo", "title": "Exposure commentary",
        "raw_request": "Automate monthly exposure commentary generation",
        "idempotency_key": "storage-failure-001",
    })
    assert response.status_code == 503
    assert response.json()["detail"] == "Workflow storage is unavailable"


def test_execute_unknown_run_returns_404(client):
    test_client, _ = client
    response = test_client.post(
        "/runs/missing/execute", json={"approval_token": secrets.token_urlsafe(32)}
    )
    assert response.status_code == 404
