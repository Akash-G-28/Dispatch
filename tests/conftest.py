import os
import secrets
from collections.abc import Callable

import pytest

# Keep the module-level repository in app.main off the filesystem during tests.
os.environ.setdefault("DATABASE_URL", ":memory:")

from app.connectors import demo_connectors
from app.core.security import token_hash
from app.state.models import WorkflowRun
from app.state.repository import SQLiteRunRepository


@pytest.fixture
def repository():
    return SQLiteRunRepository(":memory:")


@pytest.fixture
def connectors():
    return demo_connectors()


@pytest.fixture
def make_run(repository) -> Callable[..., WorkflowRun]:
    """Persist a workflow run with a hashed one-time approval token."""

    def factory(**overrides) -> WorkflowRun:
        defaults = {
            "run_id": "demo-run",
            "idempotency_key": "demo-key-123",
            "requester": "business-owner",
            "title": "Exposure commentary automation",
            "raw_request": "Can AI help automate monthly exposure commentary generation?",
            "approval_token_hash": token_hash(secrets.token_urlsafe(32)),
        }
        run = WorkflowRun(**{**defaults, **overrides})
        repository.save(run)
        return run

    return factory
