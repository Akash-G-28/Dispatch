import logging
import secrets
from datetime import timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import (
    get_connectors,
    get_repository,
    load_run,
    require_approval_token,
    storage_unavailable,
)
from app.api.schemas import CreateRunRequest, CreateRunResponse, ExecuteRequest
from app.connectors import Connectors
from app.core.config import get_settings
from app.core.security import require_api_key, token_hash
from app.orchestration.engine import WorkflowPreparationError, prepare_workflow
from app.orchestration.executor import execute_approved_actions
from app.orchestration.planner import RuleBasedClassifier
from app.state.models import RunStatus, WorkflowRun, utcnow
from app.state.repository import (
    DuplicateIdempotencyKeyError,
    RepositoryError,
    SQLiteRunRepository,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runs", dependencies=[Depends(require_api_key)])


@router.post(
    "",
    response_model=CreateRunResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["1. Request Intake"],
    summary="Submit and analyze an AI request",
    description=(
        "Creates a durable workflow run, classifies the business request, retrieves applicable "
        "demo standards, drafts a solution brief, and pauses at the human approval gate. Save the "
        "returned `run_id` and approval token for the next steps."
    ),
    operation_id="submit_ai_request",
)
async def create_run(
    request: CreateRunRequest,
    response: Response,
    repository: SQLiteRunRepository = Depends(get_repository),
    connectors: Connectors = Depends(get_connectors),
) -> CreateRunResponse:
    try:
        existing = repository.get_by_idempotency_key(request.idempotency_key)
    except RepositoryError as exc:
        raise storage_unavailable(exc) from exc
    if existing:
        response.status_code = status.HTTP_200_OK
        return CreateRunResponse(run=existing)
    approval_token = secrets.token_urlsafe(32)
    ttl_minutes = get_settings().approval_token_ttl_minutes
    run = WorkflowRun(
        run_id=str(uuid4()),
        approval_token_hash=token_hash(approval_token),
        approval_token_expires_at=utcnow() + timedelta(minutes=ttl_minutes),
        **request.model_dump(),
    )
    try:
        repository.save(run)
        repository.audit(run.run_id, "run_received", {"requester": run.requester})
    except DuplicateIdempotencyKeyError as exc:
        # Concurrent submissions with the same key: return the run that won the race.
        concurrent = repository.get_by_idempotency_key(request.idempotency_key)
        if concurrent is None:
            raise storage_unavailable(exc) from exc
        response.status_code = status.HTTP_200_OK
        return CreateRunResponse(run=concurrent)
    except RepositoryError as exc:
        raise storage_unavailable(exc) from exc
    try:
        await prepare_workflow(run, connectors, RuleBasedClassifier(), repository)
    except WorkflowPreparationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Run {run.run_id} was recorded but preparation failed: {exc}",
        ) from exc
    return CreateRunResponse(run=run, approval_token=approval_token)


@router.get(
    "/{run_id}",
    response_model=WorkflowRun,
    tags=["1. Request Intake"],
    summary="Inspect workflow status and artifacts",
    description=(
        "Returns the current state, classification, approval record, solution brief, and any "
        "delivery artifacts generated for a workflow run."
    ),
    operation_id="get_workflow_run",
)
async def get_run(run: WorkflowRun = Depends(load_run)) -> WorkflowRun:
    return run


@router.post(
    "/{run_id}/execute",
    response_model=WorkflowRun,
    tags=["3. Approved Execution"],
    summary="Execute the approved delivery plan",
    description=(
        "Verifies the approval token and persisted approval record, then performs idempotent demo "
        "GitHub actions and publishes a demo Slack completion update. A run that has not been "
        "approved is rejected."
    ),
    operation_id="execute_approved_plan",
)
async def execute_run(
    request: ExecuteRequest,
    run: WorkflowRun = Depends(load_run),
    repository: SQLiteRunRepository = Depends(get_repository),
    connectors: Connectors = Depends(get_connectors),
) -> WorkflowRun:
    require_approval_token(run, request.approval_token)
    if run.status == RunStatus.COMPLETED:
        return run
    try:
        return await execute_approved_actions(run, connectors, repository)
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        # Invalid state transition, for example a cancelled or already executing run.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RepositoryError as exc:
        raise storage_unavailable(exc) from exc
    except Exception as exc:
        logger.exception("Execution failed for run %s", run.run_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Execution failed for run {run.run_id}: {exc}",
        ) from exc
