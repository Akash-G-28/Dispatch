import json
import sqlite3

import pytest

from app.state.repository import RepositoryError, SQLiteRunRepository


def drop(repository: SQLiteRunRepository, table: str) -> None:
    with repository._session("test setup", write=True) as db:
        db.execute(f"DROP TABLE {table}")


def test_unreachable_database_file_raises_repository_error(tmp_path):
    with pytest.raises(RepositoryError, match="Cannot open workflow database"):
        SQLiteRunRepository(f"sqlite:///{tmp_path / 'missing-dir' / 'runs.db'}")


def test_non_database_file_fails_schema_initialization(tmp_path):
    path = tmp_path / "runs.db"
    path.write_text("this is not a sqlite database")
    with pytest.raises(RepositoryError, match="Failed to initialize workflow database"):
        SQLiteRunRepository(f"sqlite:///{path}")


def test_healthcheck_passes_on_a_reachable_database(repository):
    repository.healthcheck()


def test_healthcheck_reports_an_unreachable_database(repository):
    drop(repository, "runs")
    with pytest.raises(RepositoryError, match="not reachable"):
        repository.healthcheck()


def test_save_failure_raises_repository_error_and_restores_updated_at(repository, make_run):
    run = make_run()
    before = run.updated_at
    drop(repository, "runs")
    with pytest.raises(RepositoryError, match="Failed to persist run"):
        repository.save(run)
    assert run.updated_at == before


def test_lookup_failure_raises_repository_error(repository):
    drop(repository, "runs")
    with pytest.raises(RepositoryError, match="Failed to read run"):
        repository.get("demo-run")


def test_audit_failure_raises_repository_error(repository):
    drop(repository, "audit_events")
    with pytest.raises(RepositoryError, match="Failed to record audit event"):
        repository.audit("demo-run", "run_received", {})


def test_effect_ledger_failure_raises_repository_error(repository):
    drop(repository, "side_effects")
    with pytest.raises(RepositoryError, match="Failed to record side effect"):
        repository.effect("action", "demo-run", lambda: {"id": 1})


def test_corrupt_effect_result_raises_repository_error(repository):
    with repository._session("test corruption", write=True) as db:
        db.execute("INSERT INTO side_effects VALUES (?, ?, ?)", ("action", "run", "not-json"))
    with pytest.raises(RepositoryError, match="Stored side-effect result is corrupt"):
        repository.effect("action", "run", lambda: {"id": 1})


def test_read_session_propagates_errors_without_rolling_back(repository):
    with pytest.raises(RuntimeError, match="read failed"), repository._session("read", write=False):
        raise RuntimeError("read failed")


def test_rollback_failure_is_logged_and_the_original_error_wins(caplog):
    class UnrollbackableConnection(sqlite3.Connection):
        def rollback(self):
            raise sqlite3.OperationalError("rollback unavailable")

    repository = SQLiteRunRepository(":memory:")
    connection = sqlite3.connect(
        ":memory:", check_same_thread=False, factory=UnrollbackableConnection
    )
    connection.row_factory = sqlite3.Row
    repository._connection = connection
    repository._create_schema()

    def failing_operation() -> dict:
        raise RuntimeError("connector timeout")

    with pytest.raises(RuntimeError, match="connector timeout"):
        repository.effect("action", "run", failing_operation)
    assert "Rollback failed after effect ledger" in caplog.text


def test_effect_results_survive_json_roundtrip(repository):
    payload = {"number": 7, "nested": {"labels": ["a", "b"]}}
    stored, created = repository.effect("action", "run", lambda: payload)
    assert (stored, created) == (payload, True)
    with repository._session("read", write=False) as db:
        row = db.execute("SELECT result FROM side_effects WHERE action_key = 'action'").fetchone()
    assert json.loads(row["result"]) == payload
