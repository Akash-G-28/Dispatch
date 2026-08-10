from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_repository, load_run, require_approval_token
from app.api.schemas import ApprovalRequest
from app.core.security import require_api_key
from app.state.models import ApprovalRecord, RunStatus, WorkflowRun
from app.state.repository import SQLiteRunRepository

router = APIRouter(prefix="/runs", dependencies=[Depends(require_api_key)])


@router.post(
    "/{run_id}/approve",
    response_model=WorkflowRun,
    tags=["2. Human Approval"],
    summary="Approve the proposed delivery plan",
    description=(
        "Records the named approver and reason after verifying the one-time token returned when "
        "the run was created. This moves the workflow from `PENDING_APPROVAL` to `APPROVED`; it "
        "does not execute external actions yet."
    ),
    operation_id="approve_delivery_plan",
)
async def approve_run(
    request: ApprovalRequest,
    run: WorkflowRun = Depends(load_run),
    repository: SQLiteRunRepository = Depends(get_repository),
) -> WorkflowRun:
    if run.status != RunStatus.PENDING_APPROVAL:
        raise HTTPException(status_code=409, detail="Run is not pending approval")
    require_approval_token(run, request.approval_token)
    run.approval = ApprovalRecord(approved_by=request.approved_by, reason=request.reason)
    repository.transition(run, RunStatus.APPROVED, {"approved_by": request.approved_by})
    return run
