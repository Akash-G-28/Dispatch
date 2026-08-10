import importlib

import pytest
from fastapi.testclient import TestClient

from app.api.routes_runs import get_connectors, get_repository, token_hash
from app.core.config import get_settings
from app.state.models import RunStatus

CREATE_PAYLOAD = {
    "requester": "business-owner",
    "title": "Monthly exposure commentary",
    "raw_request": "Can AI help automate monthly exposure commentary generation?",
    "idempotency_key": "exposure-commentary-test-001",
}


@pytest.fixture
def client(repository, connectors, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'api.db'}")
    get_settings.cache_clear()
    main = importlib.reload(importlib.import_module("app.main"))
    main.app.dependency_overrides[get_repository] = lambda: repository
    main.app.dependency_overrides[get_connectors] = lambda: connectors
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()
    get_settings.cache_clear()


def create_run(client) -> tuple[str, str]:
    response = client.post("/runs", json=CREATE_PAYLOAD)
    assert response.status_code == 201
    body = response.json()
    return body["run"]["run_id"], body["approval_token"]


def test_health_reports_version_and_connector_mode(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["connector_mode"] == "demo"
    assert body["service"] == "ai-delivery-control-plane"


def test_create_run_classifies_and_pauses_for_approval(client):
    body = client.post("/runs", json=CREATE_PAYLOAD).json()
    assert body["run"]["status"] == RunStatus.PENDING_APPROVAL
    assert body["run"]["classification"]["data_sensitivity"] == "HIGH"
    assert "Solution Brief" in body["run"]["artifacts"]["solution_brief"]
    assert len(body["approval_token"]) >= 20
    assert "approval_token_hash" not in body["run"]


def test_create_run_replays_existing_run_without_new_token(client):
    run_id, _ = create_run(client)
    replay = client.post("/runs", json=CREATE_PAYLOAD)
    assert replay.status_code == 201
    assert replay.json()["run"]["run_id"] == run_id
    assert replay.json()["approval_token"] is None


def test_create_run_rejects_short_idempotency_key(client):
    response = client.post("/runs", json={**CREATE_PAYLOAD, "idempotency_key": "short"})
    assert response.status_code == 422


def test_get_run_returns_current_state(client):
    run_id, _ = create_run(client)
    body = client.get(f"/runs/{run_id}").json()
    assert body["run_id"] == run_id
    assert body["status"] == RunStatus.PENDING_APPROVAL


def test_get_run_returns_404_for_unknown_run(client):
    assert client.get("/runs/missing").status_code == 404


def test_approve_records_named_decision(client):
    run_id, token = create_run(client)
    body = client.post(
        f"/runs/{run_id}/approve",
        json={"approved_by": "control-owner", "approval_token": token, "reason": "Demo run"},
    ).json()
    assert body["status"] == RunStatus.APPROVED
    assert body["approval"]["approved_by"] == "control-owner"
    assert body["approval"]["reason"] == "Demo run"


def test_approve_rejects_wrong_token(client):
    run_id, _ = create_run(client)
    response = client.post(
        f"/runs/{run_id}/approve",
        json={"approved_by": "control-owner", "approval_token": "x" * 43},
    )
    assert response.status_code == 403


def test_approve_rejects_unknown_run(client):
    response = client.post(
        "/runs/missing/approve",
        json={"approved_by": "control-owner", "approval_token": "x" * 43},
    )
    assert response.status_code == 404


def test_approve_twice_conflicts(client):
    run_id, token = create_run(client)
    approval = {"approved_by": "control-owner", "approval_token": token}
    assert client.post(f"/runs/{run_id}/approve", json=approval).status_code == 200
    second = client.post(f"/runs/{run_id}/approve", json=approval)
    assert second.status_code == 409
    assert second.json()["detail"] == "Run is not pending approval"


def test_execute_creates_artifacts_after_approval(client):
    run_id, token = create_run(client)
    client.post(
        f"/runs/{run_id}/approve", json={"approved_by": "control-owner", "approval_token": token}
    )
    body = client.post(f"/runs/{run_id}/execute", json={"approval_token": token}).json()
    assert body["status"] == RunStatus.COMPLETED
    assert body["artifacts"]["repository"]["url"].startswith("https://github.com/demo-org/")
    assert len(body["artifacts"]["issues"]) == 3
    assert body["artifacts"]["slack_update"]["channel"] == "demo-ai-delivery"


def test_execute_replay_returns_completed_run_unchanged(client):
    run_id, token = create_run(client)
    client.post(
        f"/runs/{run_id}/approve", json={"approved_by": "control-owner", "approval_token": token}
    )
    first = client.post(f"/runs/{run_id}/execute", json={"approval_token": token}).json()
    second = client.post(f"/runs/{run_id}/execute", json={"approval_token": token}).json()
    assert first["artifacts"] == second["artifacts"]


def test_execute_without_approval_conflicts(client):
    run_id, token = create_run(client)
    response = client.post(f"/runs/{run_id}/execute", json={"approval_token": token})
    assert response.status_code == 409
    assert "approval" in response.json()["detail"]


def test_execute_rejects_wrong_token(client):
    run_id, _ = create_run(client)
    response = client.post(f"/runs/{run_id}/execute", json={"approval_token": "x" * 43})
    assert response.status_code == 403


def test_execute_rejects_unknown_run(client):
    response = client.post("/runs/missing/execute", json={"approval_token": "x" * 43})
    assert response.status_code == 404


def test_default_dependencies_resolve_application_singletons(client):
    main = importlib.import_module("app.main")
    assert get_repository() is main.repository
    assert get_connectors() is main.connectors


def test_token_hash_is_stable_and_not_the_raw_token():
    digest = token_hash("token-value")
    assert digest == token_hash("token-value")
    assert digest != "token-value"
    assert len(digest) == 64
