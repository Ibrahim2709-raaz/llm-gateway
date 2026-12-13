from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import get_plan_spec, list_plan_specs
from app.billing.service import (
    assign_organization_plan,
    build_invoice_preview,
    finalize_invoice,
    issue_credit,
    issue_refund,
    list_invoices,
)
from app.db.models import (
    BillingInvoice,
    BillingInvoiceLine,
    FinancialLedgerEntry,
    OrganizationBillingSubscription,
)

NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)


def _scalars_result(items: list[object]) -> MagicMock:
    result = MagicMock()
    result.all.return_value = items
    return result


def test_plan_catalog_specs() -> None:
    specs = list_plan_specs()
    assert [s.code for s in specs] == ["explorer", "starter", "team", "business"]
    starter = get_plan_spec("starter")
    assert starter.monthly_price_usd == Decimal("19.00000000")
    assert starter.included_allowance_usd == Decimal("5.00000000")
    assert starter.overage_markup_rate == Decimal("0.30")
    with pytest.raises(ValueError, match="Unsupported billing plan"):
        get_plan_spec("enterprise-unknown")


@pytest.mark.anyio
async def test_assign_organization_plan_create_and_update() -> None:
    session = AsyncMock(spec=AsyncSession)
    org_id = uuid4()

    session.scalar.return_value = None
    created = await assign_organization_plan(
        session,
        organization_id=org_id,
        plan_code="starter",
        monthly_overage_cap_usd=Decimal("25"),
        billing_email="billing@example.com",
    )
    assert created.plan_code == "starter"
    assert created.monthly_overage_cap_usd == Decimal("25.00000000")
    assert created.billing_email == "billing@example.com"
    session.add.assert_called_once_with(created)

    session.scalar.return_value = created
    updated = await assign_organization_plan(
        session,
        organization_id=org_id,
        plan_code="team",
        monthly_overage_cap_usd=Decimal("100"),
    )
    assert updated is created
    assert updated.plan_code == "team"
    assert updated.monthly_overage_cap_usd == Decimal("100.00000000")

    with pytest.raises(ValueError, match="non-negative"):
        await assign_organization_plan(
            session,
            organization_id=org_id,
            plan_code="team",
            monthly_overage_cap_usd=Decimal("-1"),
        )


@pytest.mark.anyio
async def test_issue_credit_and_refund_are_idempotent() -> None:
    session = AsyncMock(spec=AsyncSession)
    client_id = uuid4()

    session.scalar.return_value = None
    credit = await issue_credit(
        session,
        client_id=client_id,
        amount_usd=Decimal("10.00"),
        reason="Beta welcome credit",
        idempotency_key="cred-1",
    )
    assert credit.entry_type == "credit"
    assert credit.direction == "credit"
    assert credit.idempotency_key == "billing-credit:cred-1"

    session.scalar.return_value = credit
    replayed_credit = await issue_credit(
        session,
        client_id=client_id,
        amount_usd=Decimal("10.00"),
        reason="Beta welcome credit",
        idempotency_key="cred-1",
    )
    assert replayed_credit is credit

    session.scalar.return_value = None
    ref_id = uuid4()
    refund = await issue_refund(
        session,
        client_id=client_id,
        amount_usd=Decimal("2.50"),
        reason="Duplicate charge adjustment",
        idempotency_key="ref-1",
        reference_entry_id=ref_id,
    )
    assert refund.entry_type == "refund"
    assert refund.external_reference == str(ref_id)

    session.scalar.return_value = refund
    assert (
        await issue_refund(
            session,
            client_id=client_id,
            amount_usd=Decimal("2.50"),
            reason="Duplicate charge adjustment",
            idempotency_key="ref-1",
            reference_entry_id=ref_id,
        )
        is refund
    )

    with pytest.raises(ValueError, match="Credit amount"):
        await issue_credit(
            session, client_id=client_id, amount_usd=Decimal("0"), reason="bad", idempotency_key="x"
        )
    with pytest.raises(ValueError, match="Refund amount"):
        await issue_refund(
            session,
            client_id=client_id,
            amount_usd=Decimal("-1"),
            reason="bad",
            idempotency_key="y",
        )


@pytest.mark.anyio
async def test_build_invoice_preview_calculates_allowance_overage_and_adjustments() -> None:
    session = AsyncMock(spec=AsyncSession)
    org_id = uuid4()
    client_id = uuid4()
    sub = OrganizationBillingSubscription(
        id=uuid4(),
        organization_id=org_id,
        plan_code="starter",
        status="active",
        monthly_overage_cap_usd=Decimal("5.00000000"),
    )
    entries = [
        FinancialLedgerEntry(
            id=uuid4(),
            client_id=client_id,
            idempotency_key="u1",
            entry_type="allowance_debit",
            direction="debit",
            amount_usd=Decimal("3.00000000"),
            currency="USD",
            source="gateway_usage",
            entry_metadata={"provider": "openai", "model": "gpt-4o-mini"},
            created_at=NOW,
        ),
        FinancialLedgerEntry(
            id=uuid4(),
            client_id=client_id,
            idempotency_key="u2",
            entry_type="allowance_debit",
            direction="debit",
            amount_usd=Decimal("7.00000000"),
            currency="USD",
            source="gateway_usage",
            entry_metadata={"provider": "anthropic", "model": "claude-3-5-sonnet"},
            created_at=NOW,
        ),
        FinancialLedgerEntry(
            id=uuid4(),
            client_id=client_id,
            idempotency_key="c1",
            entry_type="credit",
            direction="credit",
            amount_usd=Decimal("2.00000000"),
            currency="USD",
            source="billing_credit",
            entry_metadata={"reason": "Promo"},
            created_at=NOW,
        ),
        FinancialLedgerEntry(
            id=uuid4(),
            client_id=client_id,
            idempotency_key="r1",
            entry_type="refund",
            direction="credit",
            amount_usd=Decimal("1.00000000"),
            currency="USD",
            source="billing_refund",
            entry_metadata={"reason": "SLA refund"},
            created_at=NOW,
        ),
        FinancialLedgerEntry(
            id=uuid4(),
            client_id=client_id,
            idempotency_key="rec1",
            entry_type="reconciliation_adjustment",
            direction="debit",
            amount_usd=Decimal("0.50000000"),
            currency="USD",
            source="provider_statement",
            external_reference="stmt-1",
            entry_metadata={"provider": "openai"},
            created_at=NOW,
        ),
    ]
    session.scalar.return_value = sub
    session.scalars.return_value = _scalars_result(entries)

    preview = await build_invoice_preview(
        session, organization_id=org_id, client_id=client_id, period="2026-12"
    )

    # Starter: $19 base, $5 allowance. Total usage = $10 -> $5 allowance, $5 overage + 30% = $6.50.
    # Plus $0.50 reconciliation debit - $2 credit - $1 refund = $23.00.
    assert preview.base_plan_usd == Decimal("19.00000000")
    assert preview.allowance_used_usd == Decimal("5.00000000")
    assert preview.overage_provider_cost_usd == Decimal("5.00000000")
    assert preview.overage_markup_usd == Decimal("1.50000000")
    assert preview.credits_applied_usd == Decimal("2.00000000")
    assert preview.refunds_usd == Decimal("1.00000000")
    assert preview.reconciliation_adjustment_usd == Decimal("0.50000000")
    assert preview.total_due_usd == Decimal("23.00000000")
    assert preview.overage_cap_exceeded is True
    assert any(
        line.ledger_entry_id == entries[1].id and line.line_type == "overage_charge"
        for line in preview.lines
    )


@pytest.mark.anyio
async def test_finalize_invoice_is_idempotent_and_lists_invoices() -> None:
    session = AsyncMock(spec=AsyncSession)
    org_id = uuid4()
    client_id = uuid4()

    # 1st scalar: existing invoice check -> None
    # 2nd scalar: subscription -> None (defaults to explorer $0)
    session.scalar.side_effect = [None, None]
    session.scalars.return_value = _scalars_result([])

    invoice, lines = await finalize_invoice(
        session, organization_id=org_id, client_id=client_id, period="2026-12"
    )
    assert invoice.plan_code == "explorer"
    assert invoice.total_due_usd == Decimal("0.00000000")
    assert lines == ()

    # Replay returns existing invoice & lines
    existing_line = BillingInvoiceLine(
        id=uuid4(),
        invoice_id=invoice.id,
        ledger_entry_id=None,
        line_type="subscription_base",
        description="Base",
        amount_usd=Decimal("0"),
        line_metadata={},
    )
    session.scalar.side_effect = [invoice]
    session.scalars.return_value = _scalars_result([existing_line])
    replayed_inv, replayed_lines = await finalize_invoice(
        session, organization_id=org_id, client_id=client_id, period="2026-12"
    )
    assert replayed_inv is invoice
    assert replayed_lines == (existing_line,)

    session.scalars.return_value = _scalars_result([invoice])
    listed = await list_invoices(session, organization_id=org_id)
    assert listed == (invoice,)


@pytest.mark.anyio
async def test_finalize_invoice_records_customer_charge_when_positive() -> None:
    session = AsyncMock(spec=AsyncSession)
    org_id = uuid4()
    client_id = uuid4()
    sub = OrganizationBillingSubscription(
        id=uuid4(),
        organization_id=org_id,
        plan_code="starter",
        status="active",
    )
    # 1st scalar: existing invoice -> None
    # 2nd scalar: subscription -> starter ($19)
    # 3rd scalar: existing charge ledger entry -> None
    session.scalar.side_effect = [None, sub, None]
    session.scalars.return_value = _scalars_result([])

    invoice, lines = await finalize_invoice(
        session, organization_id=org_id, client_id=client_id, period="2026-12"
    )
    assert invoice.total_due_usd == Decimal("19.00000000")
    assert len(lines) == 1
    assert lines[0].line_type == "subscription_base"
    assert isinstance(
        next(
            call.args[0]
            for call in session.add.call_args_list
            if isinstance(call.args[0], FinancialLedgerEntry)
        ),
        FinancialLedgerEntry,
    )
    assert isinstance(invoice, BillingInvoice)


@pytest.mark.anyio
async def test_build_invoice_preview_skips_zero_usage_and_handles_credit_reconciliation() -> None:
    session = AsyncMock(spec=AsyncSession)
    org_id = uuid4()
    client_id = uuid4()
    entries = [
        FinancialLedgerEntry(
            id=uuid4(),
            client_id=client_id,
            idempotency_key="u0",
            entry_type="allowance_debit",
            direction="debit",
            amount_usd=Decimal("0"),
            currency="USD",
            source="gateway_usage",
            entry_metadata={"provider": "mock", "model": "mock-1"},
            created_at=NOW,
        ),
        FinancialLedgerEntry(
            id=uuid4(),
            client_id=client_id,
            idempotency_key="rec-credit",
            entry_type="reconciliation_adjustment",
            direction="credit",
            amount_usd=Decimal("1.25000000"),
            currency="USD",
            source="provider_statement",
            external_reference="stmt-2",
            entry_metadata={"provider": "openai"},
            created_at=NOW,
        ),
    ]
    session.scalar.return_value = None
    session.scalars.return_value = _scalars_result(entries)

    preview = await build_invoice_preview(
        session, organization_id=org_id, client_id=client_id, period="2026-12"
    )
    assert preview.reconciliation_adjustment_usd == Decimal("-1.25000000")
    assert preview.total_due_usd == Decimal("0.00000000")
    assert len(preview.lines) == 1
    assert preview.lines[0].line_type == "reconciliation_adjustment"
