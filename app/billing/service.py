from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import BillingPlanSpec, get_plan_spec
from app.db.models import (
    BillingInvoice,
    BillingInvoiceLine,
    FinancialLedgerEntry,
    OrganizationBillingSubscription,
)
from app.usage.service import normalize_actual_cost, period_bounds

ZERO = Decimal("0.00000000")
QUANT = Decimal("0.00000001")


def _q(value: Decimal) -> Decimal:
    return value.quantize(QUANT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class InvoiceLinePreview:
    ledger_entry_id: UUID | None
    line_type: str
    description: str
    amount_usd: Decimal
    line_metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class InvoicePreview:
    organization_id: UUID
    client_id: UUID
    period: str
    plan: BillingPlanSpec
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
    lines: tuple[InvoiceLinePreview, ...]


async def get_organization_subscription(
    session: AsyncSession,
    *,
    organization_id: UUID,
) -> OrganizationBillingSubscription | None:
    return await session.scalar(
        select(OrganizationBillingSubscription).where(
            OrganizationBillingSubscription.organization_id == organization_id
        )
    )


async def assign_organization_plan(
    session: AsyncSession,
    *,
    organization_id: UUID,
    plan_code: str,
    monthly_overage_cap_usd: Decimal | None = None,
    billing_email: str | None = None,
) -> OrganizationBillingSubscription:
    get_plan_spec(plan_code)
    normalized_cap = (
        normalize_actual_cost(monthly_overage_cap_usd)
        if monthly_overage_cap_usd is not None
        else None
    )
    if normalized_cap is not None and normalized_cap < 0:
        raise ValueError("Monthly overage cap must be non-negative.")

    existing = await get_organization_subscription(session, organization_id=organization_id)
    if existing is None:
        subscription = OrganizationBillingSubscription(
            organization_id=organization_id,
            plan_code=plan_code,
            status="active",
            monthly_overage_cap_usd=normalized_cap,
            billing_email=billing_email,
        )
        session.add(subscription)
        await session.flush()
        return subscription

    existing.plan_code = plan_code
    existing.status = "active"
    existing.monthly_overage_cap_usd = normalized_cap
    existing.billing_email = billing_email
    await session.flush()
    return existing


async def issue_credit(
    session: AsyncSession,
    *,
    client_id: UUID,
    amount_usd: Decimal,
    reason: str,
    idempotency_key: str,
) -> FinancialLedgerEntry:
    normalized = normalize_actual_cost(amount_usd)
    if normalized <= 0:
        raise ValueError("Credit amount must be positive.")
    key = f"billing-credit:{idempotency_key}"
    existing = await session.scalar(
        select(FinancialLedgerEntry).where(FinancialLedgerEntry.idempotency_key == key)
    )
    if existing is not None:
        return existing
    entry = FinancialLedgerEntry(
        client_id=client_id,
        usage_record_id=None,
        idempotency_key=key,
        entry_type="credit",
        direction="credit",
        amount_usd=normalized,
        currency="USD",
        source="billing_credit",
        external_reference=idempotency_key,
        entry_metadata={"reason": reason},
        created_at=datetime.now(UTC),
    )
    session.add(entry)
    await session.flush()
    return entry


async def issue_refund(
    session: AsyncSession,
    *,
    client_id: UUID,
    amount_usd: Decimal,
    reason: str,
    idempotency_key: str,
    reference_entry_id: UUID | None = None,
) -> FinancialLedgerEntry:
    normalized = normalize_actual_cost(amount_usd)
    if normalized <= 0:
        raise ValueError("Refund amount must be positive.")
    key = f"billing-refund:{idempotency_key}"
    existing = await session.scalar(
        select(FinancialLedgerEntry).where(FinancialLedgerEntry.idempotency_key == key)
    )
    if existing is not None:
        return existing
    entry = FinancialLedgerEntry(
        client_id=client_id,
        usage_record_id=None,
        idempotency_key=key,
        entry_type="refund",
        direction="credit",
        amount_usd=normalized,
        currency="USD",
        source="billing_refund",
        external_reference=str(reference_entry_id) if reference_entry_id else idempotency_key,
        entry_metadata={
            "reason": reason,
            "reference_entry_id": str(reference_entry_id) if reference_entry_id else None,
        },
        created_at=datetime.now(UTC),
    )
    session.add(entry)
    await session.flush()
    return entry


def _build_usage_and_overage_lines(
    entries: list[FinancialLedgerEntry],
    *,
    plan: BillingPlanSpec,
) -> tuple[Decimal, Decimal, Decimal, list[InvoiceLinePreview]]:
    remaining_allowance = plan.included_allowance_usd
    allowance_used = ZERO
    overage_cost = ZERO
    overage_markup = ZERO
    lines: list[InvoiceLinePreview] = []

    for entry in entries:
        amount = normalize_actual_cost(entry.amount_usd)
        if amount <= 0:
            continue
        provider = str(entry.entry_metadata.get("provider", "provider"))
        model = str(entry.entry_metadata.get("model", "model"))

        if remaining_allowance >= amount:
            remaining_allowance -= amount
            allowance_used += amount
            lines.append(
                InvoiceLinePreview(
                    ledger_entry_id=entry.id,
                    line_type="allowance_usage",
                    description=f"Included allowance usage ({provider}/{model})",
                    amount_usd=ZERO,
                    line_metadata={"covered_usd": str(amount), **entry.entry_metadata},
                )
            )
            continue

        covered = remaining_allowance
        remaining_allowance = ZERO
        allowance_used += covered
        if covered > 0:
            lines.append(
                InvoiceLinePreview(
                    ledger_entry_id=entry.id,
                    line_type="allowance_usage",
                    description=f"Partial included allowance usage ({provider}/{model})",
                    amount_usd=ZERO,
                    line_metadata={"covered_usd": str(covered), **entry.entry_metadata},
                )
            )

        uncovered = amount - covered
        markup = _q(uncovered * plan.overage_markup_rate)
        overage_cost += uncovered
        overage_markup += markup
        lines.append(
            InvoiceLinePreview(
                ledger_entry_id=entry.id,
                line_type="overage_charge",
                description=f"Usage overage ({provider}/{model})",
                amount_usd=_q(uncovered + markup),
                line_metadata={
                    "provider_cost_usd": str(uncovered),
                    "markup_usd": str(markup),
                    "markup_rate": str(plan.overage_markup_rate),
                    **entry.entry_metadata,
                },
            )
        )

    return _q(allowance_used), _q(overage_cost), _q(overage_markup), lines


async def build_invoice_preview(
    session: AsyncSession,
    *,
    organization_id: UUID,
    client_id: UUID,
    period: str,
) -> InvoicePreview:
    start, end = period_bounds(period)
    subscription = await get_organization_subscription(session, organization_id=organization_id)
    plan = get_plan_spec(subscription.plan_code if subscription is not None else "explorer")
    overage_cap = (
        normalize_actual_cost(subscription.monthly_overage_cap_usd)
        if subscription is not None and subscription.monthly_overage_cap_usd is not None
        else None
    )

    ledger_entries = list(
        (
            await session.scalars(
                select(FinancialLedgerEntry)
                .where(
                    FinancialLedgerEntry.client_id == client_id,
                    FinancialLedgerEntry.created_at >= start,
                    FinancialLedgerEntry.created_at < end,
                    FinancialLedgerEntry.entry_type.in_(
                        ("allowance_debit", "credit", "refund", "reconciliation_adjustment")
                    ),
                )
                .order_by(FinancialLedgerEntry.created_at.asc(), FinancialLedgerEntry.id.asc())
            )
        ).all()
    )

    allowance_entries = [e for e in ledger_entries if e.entry_type == "allowance_debit"]
    allowance_used, overage_cost, overage_markup, usage_lines = _build_usage_and_overage_lines(
        allowance_entries, plan=plan
    )

    lines: list[InvoiceLinePreview] = []
    if plan.monthly_price_usd > 0:
        lines.append(
            InvoiceLinePreview(
                ledger_entry_id=None,
                line_type="subscription_base",
                description=f"{plan.name} plan monthly subscription ({period})",
                amount_usd=plan.monthly_price_usd,
                line_metadata={"plan_code": plan.code, "period": period},
            )
        )
    lines.extend(usage_lines)

    credits_total = ZERO
    refunds_total = ZERO
    reconciliation_total = ZERO
    for entry in ledger_entries:
        amount = normalize_actual_cost(entry.amount_usd)
        if entry.entry_type == "credit":
            credits_total += amount
            lines.append(
                InvoiceLinePreview(
                    ledger_entry_id=entry.id,
                    line_type="credit",
                    description=str(entry.entry_metadata.get("reason", "Account credit")),
                    amount_usd=-amount,
                    line_metadata=dict(entry.entry_metadata),
                )
            )
        elif entry.entry_type == "refund":
            refunds_total += amount
            lines.append(
                InvoiceLinePreview(
                    ledger_entry_id=entry.id,
                    line_type="refund",
                    description=str(entry.entry_metadata.get("reason", "Account refund")),
                    amount_usd=-amount,
                    line_metadata=dict(entry.entry_metadata),
                )
            )
        elif entry.entry_type == "reconciliation_adjustment":
            signed = amount if entry.direction == "debit" else -amount
            reconciliation_total += signed
            lines.append(
                InvoiceLinePreview(
                    ledger_entry_id=entry.id,
                    line_type="reconciliation_adjustment",
                    description=f"Provider statement reconciliation ({entry.external_reference})",
                    amount_usd=signed,
                    line_metadata=dict(entry.entry_metadata),
                )
            )

    gross_overage = _q(overage_cost + overage_markup)
    overage_cap_exceeded = overage_cap is not None and gross_overage > overage_cap

    raw_total = (
        plan.monthly_price_usd
        + gross_overage
        + reconciliation_total
        - credits_total
        - refunds_total
    )
    total_due = _q(max(ZERO, raw_total))

    return InvoicePreview(
        organization_id=organization_id,
        client_id=client_id,
        period=period,
        plan=plan,
        base_plan_usd=plan.monthly_price_usd,
        included_allowance_usd=plan.included_allowance_usd,
        allowance_used_usd=allowance_used,
        overage_provider_cost_usd=overage_cost,
        overage_markup_usd=overage_markup,
        credits_applied_usd=_q(credits_total),
        refunds_usd=_q(refunds_total),
        reconciliation_adjustment_usd=_q(reconciliation_total),
        total_due_usd=total_due,
        monthly_overage_cap_usd=overage_cap,
        overage_cap_exceeded=overage_cap_exceeded,
        lines=tuple(lines),
    )


async def finalize_invoice(
    session: AsyncSession,
    *,
    organization_id: UUID,
    client_id: UUID,
    period: str,
) -> tuple[BillingInvoice, tuple[BillingInvoiceLine, ...]]:
    idempotency_key = f"invoice:{organization_id}:{period}"
    existing = await session.scalar(
        select(BillingInvoice).where(BillingInvoice.idempotency_key == idempotency_key)
    )
    if existing is not None:
        existing_lines = tuple(
            (
                await session.scalars(
                    select(BillingInvoiceLine)
                    .where(BillingInvoiceLine.invoice_id == existing.id)
                    .order_by(BillingInvoiceLine.created_at.asc(), BillingInvoiceLine.id.asc())
                )
            ).all()
        )
        return existing, existing_lines

    preview = await build_invoice_preview(
        session,
        organization_id=organization_id,
        client_id=client_id,
        period=period,
    )
    now = datetime.now(UTC)
    invoice = BillingInvoice(
        organization_id=organization_id,
        client_id=client_id,
        period=period,
        plan_code=preview.plan.code,
        status="finalized",
        idempotency_key=idempotency_key,
        base_plan_usd=preview.base_plan_usd,
        included_allowance_usd=preview.included_allowance_usd,
        allowance_used_usd=preview.allowance_used_usd,
        overage_provider_cost_usd=preview.overage_provider_cost_usd,
        overage_markup_usd=preview.overage_markup_usd,
        credits_applied_usd=preview.credits_applied_usd,
        refunds_usd=preview.refunds_usd,
        total_due_usd=preview.total_due_usd,
        currency="USD",
        finalized_at=now,
    )
    session.add(invoice)
    await session.flush()

    line_models = [
        BillingInvoiceLine(
            invoice_id=invoice.id,
            ledger_entry_id=line.ledger_entry_id,
            line_type=line.line_type,
            description=line.description,
            amount_usd=line.amount_usd,
            line_metadata=line.line_metadata,
        )
        for line in preview.lines
    ]
    session.add_all(line_models)

    charge_key = f"invoice-charge:{organization_id}:{period}"
    if preview.total_due_usd > 0:
        existing_charge = await session.scalar(
            select(FinancialLedgerEntry).where(FinancialLedgerEntry.idempotency_key == charge_key)
        )
        if existing_charge is None:
            session.add(
                FinancialLedgerEntry(
                    client_id=client_id,
                    usage_record_id=None,
                    idempotency_key=charge_key,
                    entry_type="customer_charge",
                    direction="debit",
                    amount_usd=preview.total_due_usd,
                    currency="USD",
                    source="billing_invoice",
                    external_reference=str(invoice.id),
                    entry_metadata={"period": period, "plan_code": preview.plan.code},
                    created_at=now,
                )
            )
    await session.flush()
    return invoice, tuple(line_models)


async def list_invoices(
    session: AsyncSession,
    *,
    organization_id: UUID,
) -> tuple[BillingInvoice, ...]:
    rows = (
        await session.scalars(
            select(BillingInvoice)
            .where(BillingInvoice.organization_id == organization_id)
            .order_by(BillingInvoice.period.desc())
        )
    ).all()
    return tuple(rows)
