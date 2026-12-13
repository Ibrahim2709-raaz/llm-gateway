from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PortalBillingSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BillingPlanResponse(PortalBillingSchema):
    code: str
    name: str
    monthly_price_usd: Decimal
    included_allowance_usd: Decimal
    included_requests: int
    overage_markup_rate: Decimal
    byok_only: bool


class BillingPlanListResponse(PortalBillingSchema):
    plans: list[BillingPlanResponse]


class UpdateSubscriptionRequest(PortalBillingSchema):
    plan_code: str = Field(pattern=r"^(explorer|starter|team|business)$")
    monthly_overage_cap_usd: Decimal | None = Field(
        default=None, ge=0, max_digits=18, decimal_places=8
    )
    billing_email: str | None = Field(default=None, max_length=320)


class SubscriptionResponse(PortalBillingSchema):
    organization_id: UUID
    plan_code: str
    plan_name: str
    status: str
    monthly_price_usd: Decimal
    included_allowance_usd: Decimal
    included_requests: int
    overage_markup_rate: Decimal
    byok_only: bool
    monthly_overage_cap_usd: Decimal | None
    billing_email: str | None


class InvoiceLineResponse(PortalBillingSchema):
    ledger_entry_id: UUID | None
    line_type: str
    description: str
    amount_usd: Decimal
    line_metadata: dict[str, Any]


class InvoicePreviewResponse(PortalBillingSchema):
    organization_id: UUID
    client_id: UUID
    period: str
    plan_code: str
    base_plan_usd: Decimal
    included_allowance_usd: Decimal
    allowance_used_usd: Decimal
    overage_provider_cost_usd: Decimal
    overage_markup_usd: Decimal
    credits_applied_usd: Decimal
    refunds_usd: Decimal
    reconciliation_adjustment_usd: Decimal
    total_due_usd: Decimal
    monthly_overage_cap_usd: Decimal | None
    overage_cap_exceeded: bool
    lines: list[InvoiceLineResponse]


class FinalizedInvoiceResponse(PortalBillingSchema):
    id: UUID
    organization_id: UUID
    client_id: UUID
    period: str
    plan_code: str
    status: str
    base_plan_usd: Decimal
    included_allowance_usd: Decimal
    allowance_used_usd: Decimal
    overage_provider_cost_usd: Decimal
    overage_markup_usd: Decimal
    credits_applied_usd: Decimal
    refunds_usd: Decimal
    total_due_usd: Decimal
    currency: str
    finalized_at: datetime | None
    lines: list[InvoiceLineResponse]


class InvoiceListResponse(PortalBillingSchema):
    invoices: list[FinalizedInvoiceResponse]


class IssueCreditRequest(PortalBillingSchema):
    amount_usd: Decimal = Field(gt=0, max_digits=18, decimal_places=8)
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=128)


class IssueRefundRequest(PortalBillingSchema):
    amount_usd: Decimal = Field(gt=0, max_digits=18, decimal_places=8)
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=128)
    reference_entry_id: UUID | None = None


class LedgerAdjustmentResponse(PortalBillingSchema):
    id: UUID
    entry_type: str
    direction: str
    amount_usd: Decimal
    currency: str
    idempotency_key: str
    external_reference: str | None
    created_at: datetime


class CheckoutSessionRequest(PortalBillingSchema):
    plan_code: str = Field(pattern=r"^(starter|team|business)$")
    customer_email: str | None = Field(default=None, max_length=320)


class CheckoutSessionResponse(PortalBillingSchema):
    checkout_session_id: str
    checkout_url: str
