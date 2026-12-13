import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WebhookDelivery, WebhookEndpoint
from app.security.secrets import SecretCipher

WEBHOOK_EVENT_TYPES = frozenset(
    {
        "budget.threshold_reached",
        "budget.limit_reached",
        "provider.health_changed",
        "evaluation.completed",
        "evaluation.failed",
        "rollout.changed",
    }
)
MAX_DELIVERY_ATTEMPTS = 5


class WebhookResponse(Protocol):
    status_code: int


class WebhookHttpClient(Protocol):
    async def post(
        self,
        url: str,
        *,
        content: bytes,
        headers: Mapping[str, str],
    ) -> WebhookResponse: ...


def issue_webhook_secret() -> str:
    return f"whsec_{secrets.token_urlsafe(32)}"


def canonical_webhook_body(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


def sign_webhook(*, secret: str, timestamp: int, body: bytes) -> str:
    signed = str(timestamp).encode("ascii") + b"." + body
    return "v1=" + hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()


def verify_webhook_signature(
    *,
    secret: str,
    timestamp: int,
    body: bytes,
    signature: str,
    now: datetime | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    current = now or datetime.now(UTC)
    if abs(int(current.timestamp()) - timestamp) > tolerance_seconds:
        return False
    expected = sign_webhook(secret=secret, timestamp=timestamp, body=body)
    return hmac.compare_digest(expected, signature)


def create_webhook_endpoint(
    *,
    organization_id: UUID,
    url: str,
    event_types: list[str],
    created_by_user_id: UUID,
    cipher: SecretCipher,
) -> tuple[WebhookEndpoint, str]:
    invalid = set(event_types) - WEBHOOK_EVENT_TYPES
    if invalid or not event_types or len(event_types) != len(set(event_types)):
        raise ValueError("Webhook event types must be unique supported values")
    endpoint_id = uuid4()
    secret = issue_webhook_secret()
    encrypted = cipher.encrypt(secret, context=f"webhook:{endpoint_id}")
    return (
        WebhookEndpoint(
            id=endpoint_id,
            organization_id=organization_id,
            url=url,
            event_types=event_types,
            encrypted_signing_secret=encrypted.ciphertext,
            encryption_key_version=encrypted.key_version,
            created_by_user_id=created_by_user_id,
        ),
        secret,
    )


def rotate_webhook_secret(
    endpoint: WebhookEndpoint,
    *,
    cipher: SecretCipher,
) -> str:
    secret = issue_webhook_secret()
    encrypted = cipher.encrypt(secret, context=f"webhook:{endpoint.id}")
    endpoint.encrypted_signing_secret = encrypted.ciphertext
    endpoint.encryption_key_version = encrypted.key_version
    return secret


async def enqueue_webhook_event(
    session: AsyncSession,
    *,
    organization_id: UUID | None,
    event_type: str,
    data: Mapping[str, Any],
    occurred_at: datetime | None = None,
) -> UUID:
    if event_type not in WEBHOOK_EVENT_TYPES:
        raise ValueError("Unsupported webhook event type")
    now = occurred_at or datetime.now(UTC)
    event_id = uuid4()
    payload = {
        "id": str(event_id),
        "type": event_type,
        "created": int(now.timestamp()),
        "data": dict(data),
    }
    endpoint_statement = select(WebhookEndpoint).where(WebhookEndpoint.enabled.is_(True))
    if organization_id is not None:
        endpoint_statement = endpoint_statement.where(
            WebhookEndpoint.organization_id == organization_id
        )
    endpoints = (await session.scalars(endpoint_statement)).all()
    for endpoint in endpoints:
        if event_type in endpoint.event_types:
            session.add(
                WebhookDelivery(
                    endpoint_id=endpoint.id,
                    event_id=event_id,
                    event_type=event_type,
                    payload=payload,
                    next_attempt_at=now,
                )
            )
    return event_id


class WebhookDispatcher:
    def __init__(
        self,
        cipher: SecretCipher,
        *,
        client: WebhookHttpClient | None = None,
        max_attempts: int = MAX_DELIVERY_ATTEMPTS,
    ) -> None:
        self.cipher = cipher
        self.client = client
        self.max_attempts = max_attempts

    async def deliver(
        self,
        delivery: WebhookDelivery,
        endpoint: WebhookEndpoint,
        *,
        now: datetime | None = None,
    ) -> None:
        attempted_at = now or datetime.now(UTC)
        body = canonical_webhook_body(delivery.payload)
        timestamp = int(attempted_at.timestamp())
        secret = self.cipher.decrypt(
            endpoint.encrypted_signing_secret,
            context=f"webhook:{endpoint.id}",
        )
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "inferdispatch-webhooks/1.0",
            "X-Gateway-Event-Id": str(delivery.event_id),
            "X-Gateway-Timestamp": str(timestamp),
            "X-Gateway-Signature": sign_webhook(
                secret=secret,
                timestamp=timestamp,
                body=body,
            ),
        }
        delivery.attempt_count += 1
        try:
            response: WebhookResponse
            if self.client is None:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    response = await client.post(endpoint.url, content=body, headers=headers)
            else:
                response = await self.client.post(endpoint.url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            self._schedule_retry(delivery, attempted_at, type(exc).__name__)
            return
        delivery.response_status = response.status_code
        if 200 <= response.status_code < 300:
            delivery.status = "delivered"
            delivery.delivered_at = attempted_at
            delivery.next_attempt_at = attempted_at
            delivery.last_error = None
        elif response.status_code in {408, 429} or response.status_code >= 500:
            self._schedule_retry(delivery, attempted_at, f"http_{response.status_code}")
        else:
            delivery.status = "failed"
            delivery.next_attempt_at = attempted_at
            delivery.last_error = f"http_{response.status_code}"

    def _schedule_retry(
        self,
        delivery: WebhookDelivery,
        attempted_at: datetime,
        error: str,
    ) -> None:
        delivery.last_error = error[:200]
        if delivery.attempt_count >= self.max_attempts:
            delivery.status = "failed"
            delivery.next_attempt_at = attempted_at
            return
        delivery.status = "retrying"
        delay_seconds = min(3600, 2 ** (delivery.attempt_count - 1) * 30)
        delivery.next_attempt_at = attempted_at + timedelta(seconds=delay_seconds)


async def dispatch_due_webhooks(
    session: AsyncSession,
    dispatcher: WebhookDispatcher,
    *,
    limit: int = 100,
    now: datetime | None = None,
) -> int:
    current = now or datetime.now(UTC)
    statement = (
        select(WebhookDelivery, WebhookEndpoint)
        .join(WebhookEndpoint, WebhookEndpoint.id == WebhookDelivery.endpoint_id)
        .where(
            WebhookDelivery.status.in_(("pending", "retrying")),
            WebhookDelivery.next_attempt_at <= current,
            WebhookEndpoint.enabled.is_(True),
        )
        .order_by(WebhookDelivery.next_attempt_at, WebhookDelivery.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    rows = (await session.execute(statement)).all()
    for delivery, endpoint in rows:
        await dispatcher.deliver(delivery, endpoint, now=current)
    await session.commit()
    return len(rows)
