import secrets
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.routes_runs import get_connectors, get_repository
from app.core.config import Settings, get_settings
from app.core.security import token_hash
from app.main import app
from app.state.models import RunStatus, WorkflowRun, utcnow

RUN_PAYLOAD = {
    "requester": "business-owner",
    "title": "Exposure commentary automation",
    "raw_request": "Can AI help automate monthly exposure commentary generation?",
    "idempotency_key": "security-test-key-1",
}


@pytest.fixture
def client(repository, connectors, monkeypatch):
    monkeypatch.setenv("API_KEY", "test-api-key")
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_connectors] = lambda: connectors
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def test_runs_routes_reject_unauthenticated_requests(client):
    assert client.post("/runs", json=RUN_PAYLOAD).status_code == 401
    assert client.get("/runs/does-not-exist").status_code == 401
    assert client.post("/runs/x/approve", json={"approved_by": "a", "approval_token": "t" * 20}).status_code == 401


def test_runs_routes_reject_wrong_api_key(client):
    response = client.post("/runs", json=RUN_PAYLOAD, headers={"X-API-Key": "wrong"})
    assert response.status_code == 401


def test_authenticated_flow_accepts_bearer_token(client):
    created = client.post("/runs", json=RUN_PAYLOAD, headers={"Authorization": "Bearer test-api-key"})
    assert created.status_code == 201
    body = created.json()
    assert "approval_token_hash" not in body["run"]
    run_id = body["run"]["run_id"]
    token = body["approval_token"]
    approved = client.post(
        f"/runs/{run_id}/approve",
        json={"approved_by": "control-owner", "approval_token": token},
        headers={"X-API-Key": "test-api-key"},
    )
    assert approved.status_code == 200
    executed = client.post(
        f"/runs/{run_id}/execute",
        json={"approval_token": token},
        headers={"X-API-Key": "test-api-key"},
    )
    assert executed.status_code == 200
    assert executed.json()["status"] == RunStatus.COMPLETED


def test_expired_approval_token_is_rejected(client, repository):
    token = secrets.token_urlsafe(32)
    run = WorkflowRun(
        run_id="expired-run",
        idempotency_key="expired-run-key",
        requester="business-owner",
        title="Expired token run",
        raw_request="Can AI help automate monthly exposure commentary generation?",
        status=RunStatus.PENDING_APPROVAL,
        approval_token_hash=token_hash(token),
        approval_token_expires_at=utcnow() - timedelta(minutes=1),
    )
    repository.save(run)
    response = client.post(
        f"/runs/{run.run_id}/approve",
        json={"approved_by": "control-owner", "approval_token": token},
        headers={"X-API-Key": "test-api-key"},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Approval token expired"


def test_docs_visibility_follows_environment():
    assert Settings(app_env="local").docs_visible is True
    assert Settings(app_env="production").docs_visible is False
    assert Settings(app_env="production", enable_docs=True).docs_visible is True


def test_oversized_raw_request_is_rejected(client):
    payload = RUN_PAYLOAD | {"raw_request": "x" * 8001, "idempotency_key": "oversized-key-1"}
    response = client.post("/runs", json=payload, headers={"X-API-Key": "test-api-key"})
    assert response.status_code == 422
