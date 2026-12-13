from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.routes.portal_billing import (
    get_billing_subscription,
    get_invoice_preview,
    get_invoices,
    list_billing_plans,
    post_finalize_invoice,
    post_issue_credit,
    post_issue_refund,
    update_billing_subscription,
)
from app.billing.plans import get_plan_spec
from app.billing.service import InvoiceLinePreview, InvoicePreview
from app.core.errors import GatewayError
from app.db.models import (
    BillingInvoice,
    BillingInvoiceLine,
    BrowserSession,
    FinancialLedgerEntry,
    Organization,
    OrganizationBillingSubscription,
    OrganizationMembership,
    User,
)
from app.identity.authorization import Principal
from app.identity.dependencies import BrowserIdentity
from app.identity.sessions import AuthenticatedBrowserSession
from app.main import create_app
from app.schemas.portal_billing import (
    IssueCreditRequest,
    IssueRefundRequest,
    UpdateSubscriptionRequest,
)

NOW = datetime(2026, 12, 12, 12, tzinfo=UTC)


def _identity(role: str = "owner") -> BrowserIdentity:
    user = User(
        id=uuid4(),
        email_normalized="owner@example.com",
        display_name="Owner",
        status="active",
        email_verified_at=NOW,
    )
    organization = Organization(
        id=uuid4(),
        client_id=uuid4(),
        slug="example-team",
        name="Example Team",
        status="active",
    )
    membership = OrganizationMembership(
        id=uuid4(),
        organization_id=organization.id,
        user_id=user.id,
        role=role,
        status="active",
    )
    stored = BrowserSession(
        id=uuid4(),
        user_id=user.id,
        active_organization_id=organization.id,
        token_prefix="prefix",
        token_hash="hash",
        csrf_token_hash="csrf",
        created_at=NOW,
        expires_at=NOW + timedelta(days=1),
    )
    return BrowserIdentity(
        authentication=AuthenticatedBrowserSession(stored, user),
        organization=organization,
        membership=membership,
        principal=Principal(
            actor_type="user",
            actor_id=user.id,
            organization_id=organization.id,
            organization_role=role,
        ),
    )


def test_portal_billing_routes_in_openapi() -> None:
    with TestClient(create_app()) as client:
        paths = client.get("/openapi.json").json()["paths"]
    base = "/v1/portal/organizations/{organization_id}/billing"
    assert f"{base}/plans" in paths
    assert f"{base}/subscription" in paths
    assert f"{base}/invoice-preview" in paths
    assert f"{base}/invoices/finalize" in paths
    assert f"{base}/invoices" in paths
    assert f"{base}/credits" in paths
    assert f"{base}/refunds" in paths


@pytest.mark.anyio
async def test_billing_viewer_reads_and_cannot_mutate(monkeypatch: pytest.MonkeyPatch) -> None:
    identity = _identity(role="billing_viewer")
    db = AsyncMock()

    plans = await list_billing_plans(identity.organization.id, identity)
    assert len(plans.plans) == 4

    monkeypatch.setattr(
        "app.api.routes.portal_billing.get_organization_subscription",
        AsyncMock(return_value=None),
    )
    sub = await get_billing_subscription(identity.organization.id, identity, db)
    assert sub.plan_code == "explorer"

    preview_obj = InvoicePreview(
        organization_id=identity.organization.id,
        client_id=identity.organization.client_id,
        period="2026-12",
        plan=get_plan_spec("explorer"),
        base_plan_usd=Decimal("0"),
        included_allowance_usd=Decimal("0"),
        allowance_used_usd=Decimal("0"),
        overage_provider_cost_usd=Decimal("0"),
        overage_markup_usd=Decimal("0"),
        credits_applied_usd=Decimal("0"),
        refunds_usd=Decimal("0"),
        reconciliation_adjustment_usd=Decimal("0"),
        total_due_usd=Decimal("0"),
        monthly_overage_cap_usd=None,
        overage_cap_exceeded=False,
        lines=(
            InvoiceLinePreview(
                ledger_entry_id=None,
                line_type="subscription_base",
                description="Explorer",
                amount_usd=Decimal("0"),
                line_metadata={},
            ),
        ),
    )
    monkeypatch.setattr(
        "app.api.routes.portal_billing.build_invoice_preview",
        AsyncMock(return_value=preview_obj),
    )
    preview = await get_invoice_preview(identity.organization.id, "2026-12", identity, db)
    assert preview.plan_code == "explorer"
    assert len(preview.lines) == 1

    with pytest.raises(GatewayError) as exc:
        await update_billing_subscription(
            identity.organization.id,
            UpdateSubscriptionRequest(plan_code="starter"),
            identity,
            db,
        )
    assert exc.value.status_code == 403

    with pytest.raises(GatewayError) as cross_exc:
        await get_billing_subscription(uuid4(), identity, db)
    assert cross_exc.value.status_code == 404


@pytest.mark.anyio
async def test_owner_subscription_finalize_credit_refund_and_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = _identity(role="owner")
    db = AsyncMock()
    audit_mock = AsyncMock()
    monkeypatch.setattr("app.api.routes.portal_billing.append_audit_event", audit_mock)

    sub = OrganizationBillingSubscription(
        id=uuid4(),
        organization_id=identity.organization.id,
        plan_code="starter",
        status="active",
        monthly_overage_cap_usd=Decimal("20"),
        billing_email="finance@example.com",
    )
    monkeypatch.setattr(
        "app.api.routes.portal_billing.assign_organization_plan",
        AsyncMock(return_value=sub),
    )
    updated = await update_billing_subscription(
        identity.organization.id,
        UpdateSubscriptionRequest(
            plan_code="starter",
            monthly_overage_cap_usd=Decimal("20"),
            billing_email="finance@example.com",
        ),
        identity,
        db,
    )
    assert updated.plan_code == "starter"
    assert db.commit.await_count == 1

    inv = BillingInvoice(
        id=uuid4(),
        organization_id=identity.organization.id,
        client_id=identity.organization.client_id,
        period="2026-12",
        plan_code="starter",
        status="finalized",
        idempotency_key="k",
        base_plan_usd=Decimal("19"),
        included_allowance_usd=Decimal("5"),
        allowance_used_usd=Decimal("0"),
        overage_provider_cost_usd=Decimal("0"),
        overage_markup_usd=Decimal("0"),
        credits_applied_usd=Decimal("0"),
        refunds_usd=Decimal("0"),
        total_due_usd=Decimal("19"),
        currency="USD",
        finalized_at=NOW,
    )
    inv_line = BillingInvoiceLine(
        id=uuid4(),
        invoice_id=inv.id,
        ledger_entry_id=None,
        line_type="subscription_base",
        description="Starter",
        amount_usd=Decimal("19"),
        line_metadata={},
    )
    monkeypatch.setattr(
        "app.api.routes.portal_billing.finalize_invoice",
        AsyncMock(return_value=(inv, (inv_line,))),
    )
    finalized = await post_finalize_invoice(identity.organization.id, "2026-12", identity, db)
    assert finalized.total_due_usd == Decimal("19")
    assert len(finalized.lines) == 1

    monkeypatch.setattr(
        "app.api.routes.portal_billing.list_invoices",
        AsyncMock(return_value=(inv,)),
    )
    scalars_res = MagicMock()
    scalars_res.all.return_value = [inv_line]
    db.scalars.return_value = scalars_res
    listed = await get_invoices(identity.organization.id, identity, db)
    assert len(listed.invoices) == 1

    credit_entry = FinancialLedgerEntry(
        id=uuid4(),
        client_id=identity.organization.client_id,
        idempotency_key="billing-credit:c1",
        entry_type="credit",
        direction="credit",
        amount_usd=Decimal("5"),
        currency="USD",
        source="billing_credit",
        external_reference="c1",
        entry_metadata={"reason": "Promo"},
        created_at=NOW,
    )
    monkeypatch.setattr(
        "app.api.routes.portal_billing.issue_credit",
        AsyncMock(return_value=credit_entry),
    )
    cred_resp = await post_issue_credit(
        identity.organization.id,
        IssueCreditRequest(amount_usd=Decimal("5"), reason="Promo", idempotency_key="c1"),
        identity,
        db,
    )
    assert cred_resp.entry_type == "credit"

    refund_entry = FinancialLedgerEntry(
        id=uuid4(),
        client_id=identity.organization.client_id,
        idempotency_key="billing-refund:r1",
        entry_type="refund",
        direction="credit",
        amount_usd=Decimal("3"),
        currency="USD",
        source="billing_refund",
        external_reference="r1",
        entry_metadata={"reason": "Refund"},
        created_at=NOW,
    )
    monkeypatch.setattr(
        "app.api.routes.portal_billing.issue_refund",
        AsyncMock(return_value=refund_entry),
    )
    ref_resp = await post_issue_refund(
        identity.organization.id,
        IssueRefundRequest(amount_usd=Decimal("3"), reason="Refund", idempotency_key="r1"),
        identity,
        db,
    )
    assert ref_resp.entry_type == "refund"
    assert audit_mock.await_count == 4
