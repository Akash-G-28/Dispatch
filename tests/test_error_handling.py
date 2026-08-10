import importlib
import secrets

import pytest

from app.api import routes_runs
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


def submit(test_client, key: str = "failure-paths-001") -> tuple[str, str]:
    body = test_client.post("/runs", json={
        "requester": "demo", "title": "Exposure commentary",
        "raw_request": "Automate monthly exposure commentary generation",
        "idempotency_key": key,
    }).json()
    return body["run"]["run_id"], body["approval_token"]


def test_unhandled_error_returns_a_generic_500(client):
    test_client, main = client

    def exploding_healthcheck() -> None:
        raise RuntimeError("unexpected")

    main.repository.healthcheck = exploding_healthcheck
    response = test_client.get("/health")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


def test_get_run_returns_503_when_storage_fails(client):
    test_client, main = client
    run_id, _ = submit(test_client)

    def broken_get(_run_id: str) -> None:
        raise RepositoryError("database locked")

    main.repository.get = broken_get
    response = test_client.get(f"/runs/{run_id}")
    assert response.status_code == 503
    assert response.json()["detail"] == "Workflow storage is unavailable"


def test_create_run_returns_the_winner_of_an_idempotency_race(client):
    test_client, main = client
    existing_id, _ = submit(test_client, key="race-001")
    original_lookup = main.repository.get_by_idempotency_key

    def lookup_after_the_race(key: str) -> WorkflowRun | None:
        # The competing writer commits between this lookup and our own insert.
        main.repository.get_by_idempotency_key = original_lookup
        return None

    def racing_save(_run: WorkflowRun) -> WorkflowRun:
        raise DuplicateIdempotencyKeyError("race-001")

    main.repository.get_by_idempotency_key = lookup_after_the_race
    main.repository.save = racing_save
    response = test_client.post("/runs", json={
        "requester": "demo", "title": "Exposure commentary",
        "raw_request": "Automate monthly exposure commentary generation",
        "idempotency_key": "race-001",
    })
    assert response.status_code == 201
    assert response.json()["run"]["run_id"] == existing_id
    assert response.json()["approval_token"] is None


def test_create_run_returns_503_when_the_duplicate_cannot_be_read_back(client):
    test_client, main = client

    def duplicate_save(_run: WorkflowRun) -> WorkflowRun:
        raise DuplicateIdempotencyKeyError("phantom-001")

    main.repository.save = duplicate_save
    main.repository.get_by_idempotency_key = lambda _key: None
    response = test_client.post("/runs", json={
        "requester": "demo", "title": "Exposure commentary",
        "raw_request": "Automate monthly exposure commentary generation",
        "idempotency_key": "phantom-001",
    })
    assert response.status_code == 503


def test_create_run_returns_503_when_the_run_cannot_be_persisted(client):
    test_client, main = client

    def broken_save(_run: WorkflowRun) -> WorkflowRun:
        raise RepositoryError("disk full")

    main.repository.save = broken_save
    response = test_client.post("/runs", json={
        "requester": "demo", "title": "Exposure commentary",
        "raw_request": "Automate monthly exposure commentary generation",
        "idempotency_key": "persist-failure-001",
    })
    assert response.status_code == 503


def test_approve_returns_409_on_an_invalid_transition(client):
    test_client, main = client
    run_id, token = submit(test_client, key="approve-conflict-001")

    def rejecting_transition(*_args, **_kwargs) -> None:
        raise ValueError("Invalid workflow transition")

    main.repository.transition = rejecting_transition
    response = test_client.post(
        f"/runs/{run_id}/approve", json={"approved_by": "owner", "approval_token": token}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid workflow transition"


def test_approve_returns_503_when_the_decision_cannot_be_recorded(client):
    test_client, main = client
    run_id, token = submit(test_client, key="approve-storage-001")

    def broken_transition(*_args, **_kwargs) -> None:
        raise RepositoryError("database locked")

    main.repository.transition = broken_transition
    response = test_client.post(
        f"/runs/{run_id}/approve", json={"approved_by": "owner", "approval_token": token}
    )
    assert response.status_code == 503


def approve(test_client, key: str) -> tuple[str, str]:
    run_id, token = submit(test_client, key=key)
    test_client.post(
        f"/runs/{run_id}/approve", json={"approved_by": "owner", "approval_token": token}
    )
    return run_id, token


def test_execute_returns_409_on_an_invalid_transition(client, monkeypatch):
    test_client, _ = client
    run_id, token = approve(test_client, "execute-conflict-001")

    async def rejecting_execute(*_args, **_kwargs) -> None:
        raise ValueError("Invalid workflow transition: APPROVED -> COMPLETED")

    monkeypatch.setattr(routes_runs, "execute_approved_actions", rejecting_execute)
    response = test_client.post(f"/runs/{run_id}/execute", json={"approval_token": token})
    assert response.status_code == 409
    assert "Invalid workflow transition" in response.json()["detail"]


def test_execute_returns_503_when_storage_fails(client, monkeypatch):
    test_client, _ = client
    run_id, token = approve(test_client, "execute-storage-001")

    async def broken_execute(*_args, **_kwargs) -> None:
        raise RepositoryError("database locked")

    monkeypatch.setattr(routes_runs, "execute_approved_actions", broken_execute)
    response = test_client.post(f"/runs/{run_id}/execute", json={"approval_token": token})
    assert response.status_code == 503


def test_execute_returns_502_on_an_unexpected_connector_error(client, monkeypatch):
    test_client, _ = client
    run_id, token = approve(test_client, "execute-unexpected-001")

    async def exploding_execute(*_args, **_kwargs) -> None:
        raise RuntimeError("github unreachable")

    monkeypatch.setattr(routes_runs, "execute_approved_actions", exploding_execute)
    response = test_client.post(f"/runs/{run_id}/execute", json={"approval_token": token})
    assert response.status_code == 502
    assert "github unreachable" in response.json()["detail"]
