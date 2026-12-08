from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import FinancialLedgerEntry, UsageRecord
from app.usage.service import normalize_actual_cost, period_bounds


@dataclass(frozen=True, slots=True)
class FinancialSummary:
    period: str
    provider_cost_usd: Decimal
    allowance_debit_usd: Decimal
    customer_charge_usd: Decimal
    credits_usd: Decimal
    refunds_usd: Decimal
    reconciliation_adjustment_usd: Decimal


async def record_usage_settlement(
    session: AsyncSession,
    *,
    record: UsageRecord,
) -> tuple[FinancialLedgerEntry, ...]:
    keys = (
        f"usage:{record.request_id}:provider_cost",
        f"usage:{record.request_id}:allowance_debit",
    )
    existing = set(
        (
            await session.scalars(
                select(FinancialLedgerEntry.idempotency_key).where(
                    FinancialLedgerEntry.idempotency_key.in_(keys)
                )
            )
        ).all()
    )
    entries: list[FinancialLedgerEntry] = []
    metadata = {
        "provider": record.provider,
        "model": record.model,
        "credential_source": record.credential_source,
    }
    for entry_type, key in zip(("provider_cost", "allowance_debit"), keys, strict=True):
        if key in existing:
            continue
        entries.append(
            FinancialLedgerEntry(
                client_id=record.client_id,
                usage_record_id=record.id,
                idempotency_key=key,
                entry_type=entry_type,
                direction="debit",
                amount_usd=normalize_actual_cost(record.cost_usd),
                currency="USD",
                source="gateway_usage",
                external_reference=str(record.request_id),
                entry_metadata=metadata,
            )
        )
    session.add_all(entries)
    return tuple(entries)


async def reconcile_provider_statement(
    session: AsyncSession,
    *,
    client_id: UUID,
    provider: str,
    statement_reference: str,
    estimated_cost_usd: Decimal,
    actual_cost_usd: Decimal,
    period: str,
) -> FinancialLedgerEntry:
    period_bounds(period)
    estimated = normalize_actual_cost(estimated_cost_usd)
    actual = normalize_actual_cost(actual_cost_usd)
    key = f"provider-statement:{provider}:{statement_reference}"
    existing = await session.scalar(
        select(FinancialLedgerEntry).where(FinancialLedgerEntry.idempotency_key == key)
    )
    if existing is not None:
        return existing
    difference = actual - estimated
    entry = FinancialLedgerEntry(
        client_id=client_id,
        usage_record_id=None,
        idempotency_key=key,
        entry_type="reconciliation_adjustment",
        direction="debit" if difference >= 0 else "credit",
        amount_usd=abs(difference),
        currency="USD",
        source="provider_statement",
        external_reference=statement_reference,
        entry_metadata={
            "provider": provider,
            "period": period,
            "estimated_cost_usd": str(estimated),
            "actual_cost_usd": str(actual),
        },
        created_at=datetime.now(UTC),
    )
    session.add(entry)
    await session.flush()
    return entry


async def financial_summary(
    session: AsyncSession,
    *,
    client_id: UUID,
    period: str,
) -> FinancialSummary:
    start, end = period_bounds(period)
    rows = (
        await session.execute(
            select(
                FinancialLedgerEntry.entry_type,
                FinancialLedgerEntry.direction,
                func.coalesce(func.sum(FinancialLedgerEntry.amount_usd), 0),
            )
            .where(
                FinancialLedgerEntry.client_id == client_id,
                FinancialLedgerEntry.created_at >= start,
                FinancialLedgerEntry.created_at < end,
            )
            .group_by(FinancialLedgerEntry.entry_type, FinancialLedgerEntry.direction)
        )
    ).all()
    totals: dict[str, Decimal] = {}
    for entry_type, direction, amount in rows:
        signed = Decimal(amount) if direction == "debit" else -Decimal(amount)
        totals[str(entry_type)] = totals.get(str(entry_type), Decimal("0")) + signed
    return FinancialSummary(
        period=period,
        provider_cost_usd=totals.get("provider_cost", Decimal("0")),
        allowance_debit_usd=totals.get("allowance_debit", Decimal("0")),
        customer_charge_usd=totals.get("customer_charge", Decimal("0")),
        credits_usd=abs(totals.get("credit", Decimal("0"))),
        refunds_usd=abs(totals.get("refund", Decimal("0"))),
        reconciliation_adjustment_usd=totals.get(
            "reconciliation_adjustment", Decimal("0")
        ),
    )
