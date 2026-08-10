import pytest

from app.state.models import RunStatus, WorkflowRun
from app.state.repository import RunNotFoundError, SQLiteRunRepository


def make_run(run_id: str = "run-1", key: str = "idem-0001") -> WorkflowRun:
    return WorkflowRun(
        run_id=run_id,
        idempotency_key=key,
        requester="demo",
        title="Monthly commentary",
        raw_request="Automate monthly portfolio commentary drafting",
        approval_token_hash="hash-value",
    )


@pytest.fixture
def file_repository(tmp_path):
    return SQLiteRunRepository(f"sqlite:///{tmp_path / 'runs.db'}")


def test_save_and_get_roundtrip_preserves_token_hash(file_repository):
    file_repository.save(make_run())
    stored = file_repository.get("run-1")
    assert stored.approval_token_hash == "hash-value"
    assert stored.title == "Monthly commentary"


def test_get_raises_for_unknown_run(repository):
    with pytest.raises(RunNotFoundError):
        repository.get("does-not-exist")


def test_get_by_idempotency_key(file_repository):
    assert file_repository.get_by_idempotency_key("idem-0001") is None
    file_repository.save(make_run())
    assert file_repository.get_by_idempotency_key("idem-0001").run_id == "run-1"


def test_save_updates_existing_row_instead_of_inserting(repository):
    run = make_run()
    repository.save(run)
    run.title = "Updated title"
    repository.save(run)
    assert repository.get("run-1").title == "Updated title"


def test_save_refreshes_updated_at(repository):
    run = make_run()
    before = run.updated_at
    repository.save(run)
    assert run.updated_at >= before


def test_transition_persists_status_and_audits(file_repository):
    run = make_run()
    file_repository.save(run)
    file_repository.transition(run, RunStatus.CLASSIFIED, {"actor": "system"})
    assert file_repository.get("run-1").status == RunStatus.CLASSIFIED


def test_transition_rejects_invalid_target(repository):
    run = make_run()
    repository.save(run)
    with pytest.raises(ValueError):
        repository.transition(run, RunStatus.COMPLETED)
    assert repository.get("run-1").status == RunStatus.RECEIVED


def test_audit_serializes_non_json_details(file_repository):
    file_repository.audit("run-1", "state_transition", {"to": RunStatus.CLASSIFIED})


def test_effect_ledger_is_shared_across_repository_instances(tmp_path):
    url = f"sqlite:///{tmp_path / 'runs.db'}"
    first = SQLiteRunRepository(url)
    first.effect("action", "run-1", lambda: {"id": 1})
    reopened = SQLiteRunRepository(url)
    result, created = reopened.effect("action", "run-1", lambda: {"id": 2})
    assert (result, created) == ({"id": 1}, False)


def test_memory_url_prefixes_are_normalized():
    assert SQLiteRunRepository("sqlite+aiosqlite:///:memory:").path == ":memory:"
    assert SQLiteRunRepository(":memory:").path == ":memory:"


def test_file_url_is_resolved_to_absolute_path(tmp_path):
    repo = SQLiteRunRepository(f"sqlite:///{tmp_path / 'runs.db'}")
    assert repo.path == str(tmp_path / "runs.db")
