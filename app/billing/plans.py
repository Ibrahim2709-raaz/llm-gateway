from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class BillingPlanSpec:
    code: str
    name: str
    monthly_price_usd: Decimal
    included_allowance_usd: Decimal
    included_requests: int
    overage_markup_rate: Decimal
    byok_only: bool


PLAN_CATALOG: dict[str, BillingPlanSpec] = {
    "explorer": BillingPlanSpec(
        code="explorer",
        name="Explorer",
        monthly_price_usd=Decimal("0.00000000"),
        included_allowance_usd=Decimal("0.00000000"),
        included_requests=2_000,
        overage_markup_rate=Decimal("0.00"),
        byok_only=True,
    ),
    "starter": BillingPlanSpec(
        code="starter",
        name="Starter",
        monthly_price_usd=Decimal("19.00000000"),
        included_allowance_usd=Decimal("5.00000000"),
        included_requests=25_000,
        overage_markup_rate=Decimal("0.30"),
        byok_only=False,
    ),
    "team": BillingPlanSpec(
        code="team",
        name="Team",
        monthly_price_usd=Decimal("49.00000000"),
        included_allowance_usd=Decimal("15.00000000"),
        included_requests=150_000,
        overage_markup_rate=Decimal("0.30"),
        byok_only=False,
    ),
    "business": BillingPlanSpec(
        code="business",
        name="Business",
        monthly_price_usd=Decimal("149.00000000"),
        included_allowance_usd=Decimal("50.00000000"),
        included_requests=1_000_000,
        overage_markup_rate=Decimal("0.30"),
        byok_only=False,
    ),
}


def get_plan_spec(plan_code: str) -> BillingPlanSpec:
    spec = PLAN_CATALOG.get(plan_code)
    if spec is None:
        raise ValueError(f"Unsupported billing plan: {plan_code}")
    return spec


def list_plan_specs() -> tuple[BillingPlanSpec, ...]:
    return tuple(PLAN_CATALOG.values())
