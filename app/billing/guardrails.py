from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import get_plan_spec
from app.billing.service import build_invoice_preview, get_organization_subscription
from app.core.errors import GatewayError


async def enforce_billing_guardrails(
    session: AsyncSession,
    *,
    organization_id: UUID,
    client_id: UUID,
    period: str,
    using_byok: bool,
) -> None:
    sub = await get_organization_subscription(session, organization_id=organization_id)
    plan = get_plan_spec(sub.plan_code if sub is not None else "explorer")
    if plan.byok_only and not using_byok:
        raise GatewayError(
            "The Explorer plan requires customer-managed (BYOK) provider credentials.",
            code="plan_byok_required",
            error_type="authorization_error",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    if sub is not None and sub.monthly_overage_cap_usd is not None:
        preview = await build_invoice_preview(
            session,
            organization_id=organization_id,
            client_id=client_id,
            period=period,
        )
        if preview.overage_cap_exceeded:
            raise GatewayError(
                "Monthly billing overage cap exceeded.",
                code="overage_cap_exceeded",
                error_type="rate_limit_error",
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
            )
