import hashlib
import hmac
import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.routes.portal_billing import post_create_checkout_session
from app.api.routes.stripe_webhooks import receive_stripe_webhook
from app.billing.guardrails import enforce_billing_guardrails
from app.billing.plans import get_plan_spec
from app.billing.service import InvoicePreview
from app.billing.stripe import (
    create_checkout_session,
    handle_stripe_event,
    verify_stripe_signature,
)
from app.core.config import Settings
from app.core.errors import GatewayError
from app.db.models import FinancialLedgerEntry, OrganizationBillingSubscription
from app.main import create_app
from app.schemas.portal_billing import CheckoutSessionRequest
from tests.test_portal_billing_api import _identity

NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)


def _sign_stripe_payload(payload: bytes, secret: str, timestamp: int = 1_700_000_000) -> str:
    signed = f"{timestamp}.".encode() + payload
    sig = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={sig}"


@pytest.mark.anyio
async def test_enforce_billing_guardrails(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AsyncMock()
    org_id = uuid4()
    client_id = uuid4()

    monkeypatch.setattr(
        "app.billing.guardrails.get_organization_subscription",
        AsyncMock(return_value=None),
    )
    with pytest.raises(GatewayError) as exc:
        await enforce_billing_guardrails(
            session,
            organization_id=org_id,
            client_id=client_id,
            period="2026-12",
            using_byok=False,
        )
    assert exc.value.code == "plan_byok_required"

    await enforce_billing_guardrails(
        session,
        organization_id=org_id,
        client_id=client_id,
        period="2026-12",
        using_byok=True,
    )

    sub = OrganizationBillingSubscription(
        id=uuid4(),
        organization_id=org_id,
        plan_code="starter",
        status="active",
        monthly_overage_cap_usd=Decimal("5.00"),
    )
    monkeypatch.setattr(
        "app.billing.guardrails.get_organization_subscription",
        AsyncMock(return_value=sub),
    )
    preview = InvoicePreview(
        organization_id=org_id,
        client_id=client_id,
        period="2026-12",
        plan=get_plan_spec("starter"),
        base_plan_usd=Decimal("19"),
        included_allowance_usd=Decimal("5"),
        allowance_used_usd=Decimal("5"),
        overage_provider_cost_usd=Decimal("5"),
        overage_markup_usd=Decimal("1.5"),
        credits_applied_usd=Decimal("0"),
        refunds_usd=Decimal("0"),
        reconciliation_adjustment_usd=Decimal("0"),
        total_due_usd=Decimal("25.5"),
        monthly_overage_cap_usd=Decimal("5"),
        overage_cap_exceeded=True,
        lines=(),
    )
    monkeypatch.setattr(
        "app.billing.guardrails.build_invoice_preview",
        AsyncMock(return_value=preview),
    )
    with pytest.raises(GatewayError) as cap_exc:
        await enforce_billing_guardrails(
            session,
            organization_id=org_id,
            client_id=client_id,
            period="2026-12",
            using_byok=False,
        )
    assert cap_exc.value.code == "overage_cap_exceeded"
    assert cap_exc.value.status_code == 402


def test_verify_stripe_signature_cases() -> None:
    payload = b'{"id":"evt_1","type":"invoice.paid"}'
    secret = "whsec_test_123"
    header = _sign_stripe_payload(payload, secret, timestamp=1_700_000_000)
    verify_stripe_signature(payload, header, secret, now_timestamp=1_700_000_010)

    for bad_header in ("", "t=abc,v1=deadbeef", "t=1700000000,v1=wrong"):
        with pytest.raises(GatewayError):
            verify_stripe_signature(payload, bad_header, secret, now_timestamp=1_700_000_010)

    with pytest.raises(GatewayError) as expired:
        verify_stripe_signature(payload, header, secret, now_timestamp=1_700_001_000)
    assert expired.value.code == "expired_stripe_signature"


@pytest.mark.anyio
async def test_create_checkout_session_cases() -> None:
    org_id = uuid4()
    disabled = Settings(app_env="test", stripe_billing_enabled=False)
    with pytest.raises(GatewayError) as exc1:
        await create_checkout_session(
            settings=disabled, organization_id=org_id, plan_code="starter"
        )
    assert exc1.value.status_code == 503

    missing_key = Settings(app_env="test", stripe_billing_enabled=True, stripe_secret_key=None)
    with pytest.raises(GatewayError) as exc2:
        await create_checkout_session(
            settings=missing_key, organization_id=org_id, plan_code="starter"
        )
    assert exc2.value.code == "stripe_not_configured"

    enabled = Settings(
        app_env="test",
        stripe_billing_enabled=True,
        stripe_secret_key=SecretStr("sk_test_123"),
    )
    with pytest.raises(GatewayError) as exc3:
        await create_checkout_session(
            settings=enabled, organization_id=org_id, plan_code="explorer"
        )
    assert exc3.value.status_code == 422

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"id": "cs_test_1", "url": "https://checkout.stripe.com/c/pay/cs_test_1"}
        )
    )
    session_data = await create_checkout_session(
        settings=enabled,
        organization_id=org_id,
        plan_code="starter",
        customer_email="owner@example.com",
        transport=transport,
    )
    assert session_data["id"] == "cs_test_1"

    fail_transport = httpx.MockTransport(lambda request: httpx.Response(500, json={"error": "bad"}))
    with pytest.raises(GatewayError) as exc4:
        await create_checkout_session(
            settings=enabled,
            organization_id=org_id,
            plan_code="starter",
            transport=fail_transport,
        )
    assert exc4.value.status_code == 502


@pytest.mark.anyio
async def test_handle_stripe_event_and_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AsyncMock()
    client_id = uuid4()
    refund_entry = FinancialLedgerEntry(
        id=uuid4(),
        client_id=client_id,
        idempotency_key="billing-refund:stripe:evt_ref",
        entry_type="refund",
        direction="credit",
        amount_usd=Decimal("4.50"),
        currency="USD",
        source="billing_refund",
        external_reference="evt_ref",
        entry_metadata={"reason": "Stripe refund (evt_ref)"},
        created_at=NOW,
    )
    monkeypatch.setattr("app.billing.stripe.issue_refund", AsyncMock(return_value=refund_entry))

    res = await handle_stripe_event(
        session,
        {
            "id": "evt_ref",
            "type": "charge.refunded",
            "data": {"object": {"amount_refunded": 450, "metadata": {"client_id": str(client_id)}}},
        },
    )
    assert res["status"] == "processed"
    assert res["ledger_entry_id"] == str(refund_entry.id)

    ignored_ref = await handle_stripe_event(
        session,
        {"id": "evt_ref2", "type": "charge.refunded", "data": {"object": {"amount_refunded": 0}}},
    )
    assert ignored_ref["status"] == "ignored"

    ack = await handle_stripe_event(session, {"id": "evt_paid", "type": "invoice.paid", "data": {}})
    assert ack["status"] == "acknowledged"

    other = await handle_stripe_event(session, {"id": "evt_x", "type": "customer.created"})
    assert other["status"] == "ignored"

    with TestClient(create_app()) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/webhooks/stripe" in paths
    assert "/v1/portal/organizations/{organization_id}/billing/checkout" in paths

    identity = _identity(role="owner")
    monkeypatch.setattr(
        "app.api.routes.portal_billing.create_checkout_session",
        AsyncMock(return_value={"id": "cs_1", "url": "https://checkout.stripe.com/cs_1"}),
    )
    checkout = await post_create_checkout_session(
        identity.organization.id,
        CheckoutSessionRequest(plan_code="starter"),
        identity,
    )
    assert checkout.checkout_session_id == "cs_1"


@pytest.mark.anyio
async def test_receive_stripe_webhook_route(monkeypatch: pytest.MonkeyPatch) -> None:
    db = AsyncMock()
    req = AsyncMock()
    payload = json.dumps({"id": "evt_1", "type": "invoice.paid", "data": {}}).encode("utf-8")
    req.body = AsyncMock(return_value=payload)
    req.json = AsyncMock(return_value={"id": "evt_1", "type": "invoice.paid", "data": {}})

    monkeypatch.setattr(
        "app.api.routes.stripe_webhooks.get_settings",
        lambda: Settings(app_env="test", stripe_billing_enabled=False),
    )
    with pytest.raises(GatewayError) as exc1:
        await receive_stripe_webhook(req, db, stripe_signature="t=1,v1=a")
    assert exc1.value.status_code == 503

    secret = "whsec_route_test"
    monkeypatch.setattr(
        "app.api.routes.stripe_webhooks.get_settings",
        lambda: Settings(
            app_env="test",
            stripe_billing_enabled=True,
            stripe_webhook_secret=SecretStr(secret),
        ),
    )
    with pytest.raises(GatewayError) as exc2:
        await receive_stripe_webhook(req, db, stripe_signature=None)
    assert exc2.value.code == "missing_stripe_signature"

    monkeypatch.setattr("app.api.routes.stripe_webhooks.verify_stripe_signature", lambda *a: None)
    resp = await receive_stripe_webhook(req, db, stripe_signature="t=1,v1=ok")
    assert resp.status == "acknowledged"
    assert db.commit.await_count == 1
