from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.routes import health
from app.db.models import EvaluationRun
from app.evaluations.jobs import cancel_evaluation_run, requeue_failed_evaluation_run
from app.observability.slo import evaluate_slo_status
from app.observability.tracing import gateway_span, parse_or_create_trace_context


def test_trace_context_and_gateway_span() -> None:
    generated = parse_or_create_trace_context(None)
    assert len(generated.trace_id) == 32
    assert len(generated.span_id) == 16
    assert generated.traceparent.startswith("00-")

    parsed = parse_or_create_trace_context(generated.traceparent)
    assert parsed.trace_id == generated.trace_id
    assert parsed.span_id == generated.span_id

    with gateway_span("test.span", attributes={"provider": "mock"}) as (span, start):
        assert span is not None
        assert start > 0


def test_slo_status_helper_and_endpoint(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    healthy = evaluate_slo_status(database_ok=True, redis_ok=True)
    assert healthy["status"] == "healthy"
    degraded = evaluate_slo_status(database_ok=True, redis_ok=False)
    assert degraded["status"] == "degraded"

    async def available(*_: object) -> bool:
        return True

    monkeypatch.setattr(health, "database_is_available", available)
    monkeypatch.setattr(health, "redis_is_available", available)
    resp = client.get("/health/slo")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"
    assert len(resp.json()["slos"]) == 3


@pytest.mark.anyio
async def test_evaluation_job_cancel_and_requeue() -> None:
    session = AsyncMock()
    run_id = uuid4()

    session.scalar.return_value = None
    with pytest.raises(ValueError, match="not found"):
        await cancel_evaluation_run(session, run_id=run_id)
    with pytest.raises(ValueError, match="not found"):
        await requeue_failed_evaluation_run(session, run_id=run_id)

    run = EvaluationRun(
        id=run_id,
        dataset_id=uuid4(),
        provider="mock",
        model="mock-1",
        status="running",
    )
    session.scalar.return_value = run
    canceled = await cancel_evaluation_run(session, run_id=run_id, reason="timeout")
    assert canceled.status == "canceled"

    # Idempotent cancel
    assert (await cancel_evaluation_run(session, run_id=run_id)).status == "canceled"

    requeued = await requeue_failed_evaluation_run(session, run_id=run_id)
    assert requeued.status == "pending"

    run.status = "completed"
    with pytest.raises(ValueError, match="Completed"):
        await requeue_failed_evaluation_run(session, run_id=run_id)
