import hashlib
import hmac
import time
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.plans import get_plan_spec
from app.billing.service import issue_refund
from app.core.config import Settings
from app.core.errors import GatewayError

STRIPE_API_BASE = "https://api.stripe.com/v1"


def verify_stripe_signature(
    payload: bytes,
    signature_header: str,
    webhook_secret: str,
    *,
    tolerance_seconds: int = 300,
    now_timestamp: int | None = None,
) -> None:
    parts: dict[str, list[str]] = {}
    for item in signature_header.split(","):
        key, sep, value = item.strip().partition("=")
        if sep and key and value:
            parts.setdefault(key, []).append(value)

    timestamps = parts.get("t", [])
    signatures = parts.get("v1", [])
    if not timestamps or not signatures:
        raise GatewayError(
            "Invalid Stripe signature header.",
            code="invalid_stripe_signature",
            error_type="authentication_error",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    try:
        timestamp = int(timestamps[0])
    except ValueError as exc:
        raise GatewayError(
            "Invalid Stripe signature timestamp.",
            code="invalid_stripe_signature",
            error_type="authentication_error",
            status_code=status.HTTP_400_BAD_REQUEST,
        ) from exc

    current_ts = int(time.time()) if now_timestamp is None else now_timestamp
    if abs(current_ts - timestamp) > tolerance_seconds:
        raise GatewayError(
            "Stripe webhook timestamp is outside the allowed tolerance.",
            code="expired_stripe_signature",
            error_type="authentication_error",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    signed_payload = f"{timestamp}.".encode() + payload
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()
    if not any(hmac.compare_digest(expected, sig) for sig in signatures):
        raise GatewayError(
            "Stripe webhook signature verification failed.",
            code="invalid_stripe_signature",
            error_type="authentication_error",
            status_code=status.HTTP_400_BAD_REQUEST,
        )


async def create_checkout_session(
    *,
    settings: Settings,
    organization_id: UUID,
    plan_code: str,
    customer_email: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, str]:
    if not settings.stripe_billing_enabled:
        raise GatewayError(
            "Stripe billing is currently disabled.",
            code="stripe_billing_disabled",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if settings.stripe_secret_key is None:
        raise GatewayError(
            "Stripe secret key is not configured.",
            code="stripe_not_configured",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    plan = get_plan_spec(plan_code)
    if plan.monthly_price_usd <= 0:
        raise GatewayError(
            "Free plans do not require Stripe checkout.",
            code="invalid_checkout_plan",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    unit_amount_cents = int((plan.monthly_price_usd * 100).to_integral_value())
    form_data: dict[str, str] = {
        "mode": "subscription",
        "success_url": settings.stripe_checkout_success_url,
        "cancel_url": settings.stripe_checkout_cancel_url,
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": str(unit_amount_cents),
        "line_items[0][price_data][recurring][interval]": "month",
        "line_items[0][price_data][product_data][name]": f"InferDispatch {plan.name}",
        "line_items[0][quantity]": "1",
        "metadata[organization_id]": str(organization_id),
        "metadata[plan_code]": plan.code,
    }
    if customer_email:
        form_data["customer_email"] = customer_email

    async with httpx.AsyncClient(
        base_url=STRIPE_API_BASE,
        timeout=15.0,
        transport=transport,
    ) as client:
        response = await client.post(
            "/checkout/sessions",
            data=form_data,
            headers={"Authorization": f"Bearer {settings.stripe_secret_key.get_secret_value()}"},
        )
    if response.status_code >= 400:
        raise GatewayError(
            "Failed to create Stripe checkout session.",
            code="stripe_checkout_failed",
            status_code=status.HTTP_502_BAD_GATEWAY,
        )
    body = response.json()
    return {"id": str(body["id"]), "url": str(body["url"])}


async def handle_stripe_event(
    session: AsyncSession,
    event: dict[str, Any],
) -> dict[str, Any]:
    event_id = str(event.get("id", ""))
    event_type = str(event.get("type", ""))
    data_object = event.get("data", {}).get("object", {})
    metadata = data_object.get("metadata", {}) if isinstance(data_object, dict) else {}

    if event_type == "charge.refunded":
        client_id_raw = metadata.get("client_id")
        amount_refunded_cents = int(data_object.get("amount_refunded", 0))
        if client_id_raw and amount_refunded_cents > 0:
            amount_usd = Decimal(amount_refunded_cents) / Decimal("100")
            entry = await issue_refund(
                session,
                client_id=UUID(str(client_id_raw)),
                amount_usd=amount_usd,
                reason=f"Stripe refund ({event_id})",
                idempotency_key=f"stripe:{event_id}",
            )
            return {
                "status": "processed",
                "event_type": event_type,
                "ledger_entry_id": str(entry.id),
            }
        return {"status": "ignored", "event_type": event_type}

    if event_type in {"invoice.paid", "invoice.payment_failed", "charge.dispute.created"}:
        return {"status": "acknowledged", "event_type": event_type, "event_id": event_id}

    return {"status": "ignored", "event_type": event_type}
