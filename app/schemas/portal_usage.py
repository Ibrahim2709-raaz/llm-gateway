from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.usage import UsageSummaryResponse


class PortalUsageSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UpdateBudgetRequest(PortalUsageSchema):
    limit_usd: Decimal = Field(gt=0, max_digits=18, decimal_places=8)
    alert_threshold_percent: int = Field(default=80, ge=1, le=100)


class BudgetResponse(PortalUsageSchema):
    period: str
    limit_usd: Decimal
    alert_threshold_percent: int


class PortalUsageSummaryResponse(UsageSummaryResponse):
    budget_alert_threshold_percent: int | None = Field(default=None, ge=1, le=100)
    budget_utilization_percent: float | None = Field(default=None, ge=0)
    budget_alert_state: str


class FinancialSummaryResponse(PortalUsageSchema):
    period: str
    provider_cost_usd: Decimal = Field(ge=0)
    allowance_debit_usd: Decimal = Field(ge=0)
    customer_charge_usd: Decimal = Field(ge=0)
    credits_usd: Decimal = Field(ge=0)
    refunds_usd: Decimal = Field(ge=0)
    reconciliation_adjustment_usd: Decimal
