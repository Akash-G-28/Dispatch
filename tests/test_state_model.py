import pytest

from app.state.models import ApprovalRecord, RunStatus, WorkflowRun, utcnow
from app.state.transitions import ALLOWED_TRANSITIONS, validate_transition


def test_new_runs_start_in_received_with_empty_artifacts():
    run = WorkflowRun(
        run_id="run-1",
        idempotency_key="idem-0001",
        requester="demo",
        title="Title",
        raw_request="Automate something",
    )
    assert run.status == RunStatus.RECEIVED
    assert (run.classification, run.artifacts, run.pending_write_actions) == ({}, {}, [])
    assert run.approval is None


def test_token_hash_is_excluded_from_serialization():
    run = WorkflowRun(
        run_id="run-1",
        idempotency_key="idem-0001",
        requester="demo",
        title="Title",
        raw_request="Automate something",
        approval_token_hash="secret-hash",
    )
    assert "approval_token_hash" not in run.model_dump()


def test_approval_record_defaults_to_approved_now():
    before = utcnow()
    record = ApprovalRecord(approved_by="owner")
    assert record.decision == "approved"
    assert record.reason is None
    assert record.approved_at >= before


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (RunStatus.RECEIVED, RunStatus.CLASSIFIED),
        (RunStatus.PENDING_APPROVAL, RunStatus.APPROVED),
        (RunStatus.APPROVED, RunStatus.EXECUTING),
        (RunStatus.EXECUTING, RunStatus.COMPLETED),
        (RunStatus.FAILED, RunStatus.EXECUTING),
    ],
)
def test_allowed_transitions_pass(current, target):
    validate_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (RunStatus.RECEIVED, RunStatus.APPROVED),
        (RunStatus.PENDING_APPROVAL, RunStatus.EXECUTING),
        (RunStatus.COMPLETED, RunStatus.EXECUTING),
        (RunStatus.CANCELLED, RunStatus.CLASSIFIED),
    ],
)
def test_invalid_transitions_raise(current, target):
    with pytest.raises(ValueError, match="Invalid workflow transition"):
        validate_transition(current, target)


def test_every_status_has_a_transition_rule():
    assert set(ALLOWED_TRANSITIONS) == set(RunStatus)
