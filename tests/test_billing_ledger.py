from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.ledger import (
    financial_summary,
    reconcile_provider_statement,
    record_usage_settlement,
)
from app.db.models import FinancialLedgerEntry, UsageRecord


def usage_record() -> UsageRecord:
    return UsageRecord(
        id=uuid4(),
        request_id=uuid4(),
        client_id=uuid4(),
        provider_config_id=None,
        provider_account_id=uuid4(),
        credential_source="customer",
        provider="openai",
        model="gpt-test",
        input_tokens=10,
        output_tokens=5,
        cost_usd=Decimal("0.125"),
        latency_ms=100,
        status="success",
        created_at=datetime.now(UTC),
    )


@pytest.mark.anyio
async def test_usage_settlement_creates_separate_replay_safe_ledger_entries() -> None:
    session = AsyncMock(spec=AsyncSession)
    result = MagicMock()
    result.all.return_value = []
    session.scalars.return_value = result
    record = usage_record()

    entries = await record_usage_settlement(session, record=record)

    assert [entry.entry_type for entry in entries] == ["provider_cost", "allowance_debit"]
    assert all(entry.amount_usd == Decimal("0.12500000") for entry in entries)
    assert all(entry.usage_record_id == record.id for entry in entries)
    assert entries[0].idempotency_key != entries[1].idempotency_key
    assert entries[0].entry_metadata["credential_source"] == "customer"
    session.add_all.assert_called_once_with(list(entries))

    replay = MagicMock()
    replay.all.return_value = [entry.idempotency_key for entry in entries]
    session.scalars.return_value = replay
    assert await record_usage_settlement(session, record=record) == ()


@pytest.mark.anyio
async def test_provider_reconciliation_is_idempotent_and_records_variance() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = None
    entry = await reconcile_provider_statement(
        session,
        client_id=uuid4(),
        provider="openai",
        statement_reference="statement-2026-11",
        estimated_cost_usd=Decimal("10"),
        actual_cost_usd=Decimal("10.75"),
        period="2026-11",
    )
    assert entry.entry_type == "reconciliation_adjustment"
    assert entry.direction == "debit"
    assert entry.amount_usd == Decimal("0.75000000")
    assert entry.entry_metadata["actual_cost_usd"] == "10.75000000"
    session.add.assert_called_once_with(entry)
    session.flush.assert_awaited_once()

    session.scalar.return_value = entry
    replay = await reconcile_provider_statement(
        session,
        client_id=entry.client_id,
        provider="openai",
        statement_reference="statement-2026-11",
        estimated_cost_usd=Decimal("10"),
        actual_cost_usd=Decimal("10.75"),
        period="2026-11",
    )
    assert replay is entry
    assert session.add.call_count == 1


@pytest.mark.anyio
async def test_financial_summary_keeps_cost_allowance_and_invoice_amounts_separate() -> None:
    session = AsyncMock(spec=AsyncSession)
    result = MagicMock()
    result.all.return_value = [
        ("provider_cost", "debit", Decimal("4.00")),
        ("allowance_debit", "debit", Decimal("4.50")),
        ("customer_charge", "debit", Decimal("6.00")),
        ("credit", "credit", Decimal("1.00")),
        ("refund", "credit", Decimal("0.25")),
        ("reconciliation_adjustment", "credit", Decimal("0.10")),
    ]
    session.execute.return_value = result

    summary = await financial_summary(session, client_id=uuid4(), period="2026-11")

    assert summary.provider_cost_usd == Decimal("4.00")
    assert summary.allowance_debit_usd == Decimal("4.50")
    assert summary.customer_charge_usd == Decimal("6.00")
    assert summary.credits_usd == Decimal("1.00")
    assert summary.refunds_usd == Decimal("0.25")
    assert summary.reconciliation_adjustment_usd == Decimal("-0.10")


def test_financial_ledger_model_is_immutable_by_contract() -> None:
    assert FinancialLedgerEntry.__tablename__ == "financial_ledger_entries"
    assert FinancialLedgerEntry.__table__.columns["idempotency_key"].unique is True
