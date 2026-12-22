from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import EvaluationRun


async def cancel_evaluation_run(
    session: AsyncSession,
    *,
    run_id: UUID,
    reason: str = "operator_requested",
) -> EvaluationRun:
    run = await session.scalar(select(EvaluationRun).where(EvaluationRun.id == run_id))
    if run is None:
        raise ValueError(f"Evaluation run {run_id} not found.")
    if run.status in {"completed", "canceled"}:
        return run
    run.status = "canceled"
    run.completed_at = datetime.now(UTC)
    await session.flush()
    return run


async def requeue_failed_evaluation_run(
    session: AsyncSession,
    *,
    run_id: UUID,
) -> EvaluationRun:
    run = await session.scalar(select(EvaluationRun).where(EvaluationRun.id == run_id))
    if run is None:
        raise ValueError(f"Evaluation run {run_id} not found.")
    if run.status == "completed":
        raise ValueError("Completed evaluation runs cannot be requeued.")
    run.status = "pending"
    run.completed_at = None
    await session.flush()
    return run
