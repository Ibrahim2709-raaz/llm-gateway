from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SloTarget:
    name: str
    objective_percent: float
    target_description: str


DEFAULT_SLOS: tuple[SloTarget, ...] = (
    SloTarget(
        name="gateway_availability",
        objective_percent=99.9,
        target_description="Successful non-5xx gateway responses over 30d window",
    ),
    SloTarget(
        name="gateway_p95_latency_ms",
        objective_percent=95.0,
        target_description="Gateway overhead <= 2000ms at p95",
    ),
    SloTarget(
        name="cost_ledger_accuracy",
        objective_percent=99.99,
        target_description="Settled usage matched to immutable ledger entries without drift",
    ),
)


def evaluate_slo_status(*, database_ok: bool, redis_ok: bool) -> dict[str, object]:
    overall = "healthy" if (database_ok and redis_ok) else "degraded"
    return {
        "status": overall,
        "dependencies": {
            "postgresql": "ok" if database_ok else "unavailable",
            "redis": "ok" if redis_ok else "unavailable",
        },
        "slos": [
            {
                "name": slo.name,
                "objective_percent": slo.objective_percent,
                "target_description": slo.target_description,
            }
            for slo in DEFAULT_SLOS
        ],
    }
