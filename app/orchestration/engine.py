import logging

from app.connectors import Connectors
from app.orchestration.drafter import draft_solution_brief
from app.orchestration.failures import mark_failed
from app.orchestration.planner import Classifier
from app.state.models import RunStatus, WorkflowRun
from app.state.repository import SQLiteRunRepository

logger = logging.getLogger(__name__)


class WorkflowPreparationError(RuntimeError):
    """Raised when classification, standards retrieval, or drafting fails."""


async def prepare_workflow(
    run: WorkflowRun, connectors: Connectors, classifier: Classifier, repository: SQLiteRunRepository
) -> WorkflowRun:
    try:
        repository.transition(run, RunStatus.CLASSIFIED)
        classification = await classifier.classify(run.raw_request)
        run.classification = classification.model_dump()
        run.pending_write_actions = classification.write_actions
        repository.save(run)

        standards = await connectors.notion.get_relevant_standards(classification.use_case_type)
        repository.transition(run, RunStatus.DRAFTED)
        run.artifacts["standards"] = standards
        run.artifacts["solution_brief"] = await draft_solution_brief(run, classification, standards)
        repository.save(run)
        repository.transition(run, RunStatus.PENDING_APPROVAL)
    except Exception as exc:
        logger.exception("Workflow preparation failed for run %s", run.run_id)
        mark_failed(run, repository, exc)
        raise WorkflowPreparationError(f"Preparation failed for run {run.run_id}: {exc}") from exc
    return run
