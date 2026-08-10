from app.orchestration.failures import mark_failed
from app.state.models import RunStatus
from app.state.repository import RepositoryError


def test_failure_is_recorded_as_a_state_transition(repository, make_run):
    run = make_run()
    mark_failed(run, repository, RuntimeError("github unreachable"))
    stored = repository.get(run.run_id)
    assert stored.status == RunStatus.FAILED
    assert stored.error == "github unreachable"


def test_terminal_run_keeps_its_status_and_records_the_error(repository, make_run, caplog):
    run = make_run()
    run.status = RunStatus.COMPLETED
    repository.save(run)
    mark_failed(run, repository, RuntimeError("slack unreachable"))
    stored = repository.get(run.run_id)
    assert stored.status == RunStatus.COMPLETED
    assert stored.error == "slack unreachable"
    assert "Could not transition run" in caplog.text


def test_unpersistable_failure_is_logged_rather_than_raised(repository, make_run, caplog):
    run = make_run()
    run.status = RunStatus.COMPLETED

    def broken_save(_run):
        raise RepositoryError("database locked")

    repository.save = broken_save
    mark_failed(run, repository, RuntimeError("slack unreachable"))
    assert run.error == "slack unreachable"
    assert "Could not persist failure for run" in caplog.text
