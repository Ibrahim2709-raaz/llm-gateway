from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing.stripe import handle_stripe_event, verify_stripe_signature
from app.core.config import get_settings
from app.core.errors import GatewayError
from app.db.session import get_database_session

router = APIRouter(prefix="/v1/webhooks", tags=["Stripe webhooks"])


class StripeWebhookResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    event_type: str
    event_id: str | None = None
    ledger_entry_id: str | None = None


@router.post(
    "/stripe",
    response_model=StripeWebhookResponse,
    operation_id="receiveStripeWebhook",
)
async def receive_stripe_webhook(
    request: Request,
    database: Annotated[AsyncSession, Depends(get_database_session)],
    stripe_signature: Annotated[str | None, Header(alias="Stripe-Signature")] = None,
) -> StripeWebhookResponse:
    settings = get_settings()
    if not settings.stripe_billing_enabled or settings.stripe_webhook_secret is None:
        raise GatewayError(
            "Stripe webhook handling is disabled.",
            code="stripe_billing_disabled",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if not stripe_signature:
        raise GatewayError(
            "Missing Stripe-Signature header.",
            code="missing_stripe_signature",
            error_type="authentication_error",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    payload = await request.body()
    verify_stripe_signature(
        payload,
        stripe_signature,
        settings.stripe_webhook_secret.get_secret_value(),
    )
    event = await request.json()
    result = await handle_stripe_event(database, event)
    await database.commit()
    return StripeWebhookResponse(**result)
