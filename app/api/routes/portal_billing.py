from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import get_plan_spec, list_plan_specs
from app.billing.service import (
    assign_organization_plan,
    build_invoice_preview,
    finalize_invoice,
    get_organization_subscription,
    issue_credit,
    issue_refund,
    list_invoices,
)
from app.billing.stripe import create_checkout_session
from app.core.config import get_settings
from app.core.errors import GatewayError
from app.db.models import BillingInvoiceLine
from app.db.session import get_database_session
from app.identity.audit import append_audit_event
from app.identity.authorization import (
    BUDGETS_MANAGE,
    USAGE_READ,
    AuthorizationError,
    require_organization_permission,
)
from app.identity.dependencies import (
    BrowserIdentity,
    authenticate_portal_session,
    require_portal_csrf,
)
from app.schemas.portal_billing import (
    BillingPlanListResponse,
    BillingPlanResponse,
    CheckoutSessionRequest,
    CheckoutSessionResponse,
    FinalizedInvoiceResponse,
    InvoiceLineResponse,
    InvoiceListResponse,
    InvoicePreviewResponse,
    IssueCreditRequest,
    IssueRefundRequest,
    LedgerAdjustmentResponse,
    SubscriptionResponse,
    UpdateSubscriptionRequest,
)

router = APIRouter(
    prefix="/v1/portal/organizations/{organization_id}/billing",
    tags=["Portal billing"],
)

PeriodQuery = Annotated[str, Query(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")]


def _raise_authorization_error(error: AuthorizationError) -> NoReturn:
    if error.code == "cross_organization_access":
        raise GatewayError(
            "The organization is unavailable.",
            code="organization_unavailable",
            status_code=status.HTTP_404_NOT_FOUND,
        ) from error
    raise GatewayError(
        "Permission to access organization billing is required.",
        code=error.code,
        error_type="authorization_error",
        status_code=status.HTTP_403_FORBIDDEN,
    ) from error


def _authorize(identity: BrowserIdentity, organization_id: UUID, permission: str) -> None:
    try:
        require_organization_permission(
            identity.principal,
            organization_id=organization_id,
            permission=permission,
        )
    except AuthorizationError as exc:
        _raise_authorization_error(exc)


@router.get(
    "/plans",
    response_model=BillingPlanListResponse,
    operation_id="listPortalBillingPlans",
)
async def list_billing_plans(
    organization_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
) -> BillingPlanListResponse:
    _authorize(identity, organization_id, USAGE_READ)
    return BillingPlanListResponse(
        plans=[
            BillingPlanResponse(
                code=plan.code,
                name=plan.name,
                monthly_price_usd=plan.monthly_price_usd,
                included_allowance_usd=plan.included_allowance_usd,
                included_requests=plan.included_requests,
                overage_markup_rate=plan.overage_markup_rate,
                byok_only=plan.byok_only,
            )
            for plan in list_plan_specs()
        ]
    )


@router.get(
    "/subscription",
    response_model=SubscriptionResponse,
    operation_id="getPortalBillingSubscription",
)
async def get_billing_subscription(
    organization_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> SubscriptionResponse:
    _authorize(identity, organization_id, USAGE_READ)
    sub = await get_organization_subscription(database, organization_id=organization_id)
    plan = get_plan_spec(sub.plan_code if sub is not None else "explorer")
    return SubscriptionResponse(
        organization_id=organization_id,
        plan_code=plan.code,
        plan_name=plan.name,
        status=sub.status if sub is not None else "active",
        monthly_price_usd=plan.monthly_price_usd,
        included_allowance_usd=plan.included_allowance_usd,
        included_requests=plan.included_requests,
        overage_markup_rate=plan.overage_markup_rate,
        byok_only=plan.byok_only,
        monthly_overage_cap_usd=sub.monthly_overage_cap_usd if sub is not None else None,
        billing_email=sub.billing_email if sub is not None else None,
    )


@router.put(
    "/subscription",
    response_model=SubscriptionResponse,
    operation_id="updatePortalBillingSubscription",
)
async def update_billing_subscription(
    organization_id: UUID,
    payload: UpdateSubscriptionRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> SubscriptionResponse:
    _authorize(identity, organization_id, BUDGETS_MANAGE)
    sub = await assign_organization_plan(
        database,
        organization_id=organization_id,
        plan_code=payload.plan_code,
        monthly_overage_cap_usd=payload.monthly_overage_cap_usd,
        billing_email=payload.billing_email,
    )
    plan = get_plan_spec(sub.plan_code)
    await append_audit_event(
        database,
        principal=identity.principal,
        action="billing.subscription_updated",
        resource_type="billing_subscription",
        organization_id=organization_id,
        resource_id=str(sub.id),
        event_data={
            "plan_code": sub.plan_code,
            "monthly_overage_cap_usd": (
                str(sub.monthly_overage_cap_usd)
                if sub.monthly_overage_cap_usd is not None
                else None
            ),
        },
    )
    await database.commit()
    return SubscriptionResponse(
        organization_id=organization_id,
        plan_code=plan.code,
        plan_name=plan.name,
        status=sub.status,
        monthly_price_usd=plan.monthly_price_usd,
        included_allowance_usd=plan.included_allowance_usd,
        included_requests=plan.included_requests,
        overage_markup_rate=plan.overage_markup_rate,
        byok_only=plan.byok_only,
        monthly_overage_cap_usd=sub.monthly_overage_cap_usd,
        billing_email=sub.billing_email,
    )


@router.get(
    "/invoice-preview",
    response_model=InvoicePreviewResponse,
    operation_id="getPortalBillingInvoicePreview",
)
async def get_invoice_preview(
    organization_id: UUID,
    period: PeriodQuery,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> InvoicePreviewResponse:
    _authorize(identity, organization_id, USAGE_READ)
    preview = await build_invoice_preview(
        database,
        organization_id=organization_id,
        client_id=identity.organization.client_id,
        period=period,
    )
    return InvoicePreviewResponse(
        organization_id=preview.organization_id,
        client_id=preview.client_id,
        period=preview.period,
        plan_code=preview.plan.code,
        base_plan_usd=preview.base_plan_usd,
        included_allowance_usd=preview.included_allowance_usd,
        allowance_used_usd=preview.allowance_used_usd,
        overage_provider_cost_usd=preview.overage_provider_cost_usd,
        overage_markup_usd=preview.overage_markup_usd,
        credits_applied_usd=preview.credits_applied_usd,
        refunds_usd=preview.refunds_usd,
        reconciliation_adjustment_usd=preview.reconciliation_adjustment_usd,
        total_due_usd=preview.total_due_usd,
        monthly_overage_cap_usd=preview.monthly_overage_cap_usd,
        overage_cap_exceeded=preview.overage_cap_exceeded,
        lines=[
            InvoiceLineResponse(
                ledger_entry_id=line.ledger_entry_id,
                line_type=line.line_type,
                description=line.description,
                amount_usd=line.amount_usd,
                line_metadata=line.line_metadata,
            )
            for line in preview.lines
        ],
    )


@router.post(
    "/invoices/finalize",
    response_model=FinalizedInvoiceResponse,
    operation_id="finalizePortalBillingInvoice",
)
async def post_finalize_invoice(
    organization_id: UUID,
    period: PeriodQuery,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> FinalizedInvoiceResponse:
    _authorize(identity, organization_id, BUDGETS_MANAGE)
    invoice, lines = await finalize_invoice(
        database,
        organization_id=organization_id,
        client_id=identity.organization.client_id,
        period=period,
    )
    await append_audit_event(
        database,
        principal=identity.principal,
        action="billing.invoice_finalized",
        resource_type="billing_invoice",
        organization_id=organization_id,
        resource_id=str(invoice.id),
        event_data={
            "period": period,
            "plan_code": invoice.plan_code,
            "total_due_usd": str(invoice.total_due_usd),
        },
    )
    await database.commit()
    return FinalizedInvoiceResponse(
        id=invoice.id,
        organization_id=invoice.organization_id,
        client_id=invoice.client_id,
        period=invoice.period,
        plan_code=invoice.plan_code,
        status=invoice.status,
        base_plan_usd=invoice.base_plan_usd,
        included_allowance_usd=invoice.included_allowance_usd,
        allowance_used_usd=invoice.allowance_used_usd,
        overage_provider_cost_usd=invoice.overage_provider_cost_usd,
        overage_markup_usd=invoice.overage_markup_usd,
        credits_applied_usd=invoice.credits_applied_usd,
        refunds_usd=invoice.refunds_usd,
        total_due_usd=invoice.total_due_usd,
        currency=invoice.currency,
        finalized_at=invoice.finalized_at,
        lines=[
            InvoiceLineResponse(
                ledger_entry_id=line.ledger_entry_id,
                line_type=line.line_type,
                description=line.description,
                amount_usd=line.amount_usd,
                line_metadata=line.line_metadata,
            )
            for line in lines
        ],
    )


@router.get(
    "/invoices",
    response_model=InvoiceListResponse,
    operation_id="listPortalBillingInvoices",
)
async def get_invoices(
    organization_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> InvoiceListResponse:
    _authorize(identity, organization_id, USAGE_READ)
    invoices = await list_invoices(database, organization_id=organization_id)
    results: list[FinalizedInvoiceResponse] = []
    for inv in invoices:
        lines = (
            await database.scalars(
                select(BillingInvoiceLine)
                .where(BillingInvoiceLine.invoice_id == inv.id)
                .order_by(BillingInvoiceLine.created_at.asc(), BillingInvoiceLine.id.asc())
            )
        ).all()
        results.append(
            FinalizedInvoiceResponse(
                id=inv.id,
                organization_id=inv.organization_id,
                client_id=inv.client_id,
                period=inv.period,
                plan_code=inv.plan_code,
                status=inv.status,
                base_plan_usd=inv.base_plan_usd,
                included_allowance_usd=inv.included_allowance_usd,
                allowance_used_usd=inv.allowance_used_usd,
                overage_provider_cost_usd=inv.overage_provider_cost_usd,
                overage_markup_usd=inv.overage_markup_usd,
                credits_applied_usd=inv.credits_applied_usd,
                refunds_usd=inv.refunds_usd,
                total_due_usd=inv.total_due_usd,
                currency=inv.currency,
                finalized_at=inv.finalized_at,
                lines=[
                    InvoiceLineResponse(
                        ledger_entry_id=line.ledger_entry_id,
                        line_type=line.line_type,
                        description=line.description,
                        amount_usd=line.amount_usd,
                        line_metadata=line.line_metadata,
                    )
                    for line in lines
                ],
            )
        )
    return InvoiceListResponse(invoices=results)


@router.post(
    "/credits",
    response_model=LedgerAdjustmentResponse,
    operation_id="issuePortalBillingCredit",
)
async def post_issue_credit(
    organization_id: UUID,
    payload: IssueCreditRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> LedgerAdjustmentResponse:
    _authorize(identity, organization_id, BUDGETS_MANAGE)
    entry = await issue_credit(
        database,
        client_id=identity.organization.client_id,
        amount_usd=payload.amount_usd,
        reason=payload.reason,
        idempotency_key=payload.idempotency_key,
    )
    await append_audit_event(
        database,
        principal=identity.principal,
        action="billing.credit_issued",
        resource_type="financial_ledger_entry",
        organization_id=organization_id,
        resource_id=str(entry.id),
        event_data={"amount_usd": str(entry.amount_usd), "reason": payload.reason},
    )
    await database.commit()
    return LedgerAdjustmentResponse(
        id=entry.id,
        entry_type=entry.entry_type,
        direction=entry.direction,
        amount_usd=entry.amount_usd,
        currency=entry.currency,
        idempotency_key=entry.idempotency_key,
        external_reference=entry.external_reference,
        created_at=entry.created_at,
    )


@router.post(
    "/refunds",
    response_model=LedgerAdjustmentResponse,
    operation_id="issuePortalBillingRefund",
)
async def post_issue_refund(
    organization_id: UUID,
    payload: IssueRefundRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> LedgerAdjustmentResponse:
    _authorize(identity, organization_id, BUDGETS_MANAGE)
    entry = await issue_refund(
        database,
        client_id=identity.organization.client_id,
        amount_usd=payload.amount_usd,
        reason=payload.reason,
        idempotency_key=payload.idempotency_key,
        reference_entry_id=payload.reference_entry_id,
    )
    await append_audit_event(
        database,
        principal=identity.principal,
        action="billing.refund_issued",
        resource_type="financial_ledger_entry",
        organization_id=organization_id,
        resource_id=str(entry.id),
        event_data={"amount_usd": str(entry.amount_usd), "reason": payload.reason},
    )
    await database.commit()
    return LedgerAdjustmentResponse(
        id=entry.id,
        entry_type=entry.entry_type,
        direction=entry.direction,
        amount_usd=entry.amount_usd,
        currency=entry.currency,
        idempotency_key=entry.idempotency_key,
        external_reference=entry.external_reference,
        created_at=entry.created_at,
    )


@router.post(
    "/checkout",
    response_model=CheckoutSessionResponse,
    operation_id="createPortalBillingCheckoutSession",
)
async def post_create_checkout_session(
    organization_id: UUID,
    payload: CheckoutSessionRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
) -> CheckoutSessionResponse:
    _authorize(identity, organization_id, BUDGETS_MANAGE)
    session_data = await create_checkout_session(
        settings=get_settings(),
        organization_id=organization_id,
        plan_code=payload.plan_code,
        customer_email=payload.customer_email,
    )
    return CheckoutSessionResponse(
        checkout_session_id=session_data["id"],
        checkout_url=session_data["url"],
    )
