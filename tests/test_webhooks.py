import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

from app.db.models import WebhookDelivery, WebhookEndpoint
from app.security.secrets import SecretCipher
from app.webhooks.service import (
    WebhookDispatcher,
    canonical_webhook_body,
    create_webhook_endpoint,
    dispatch_due_webhooks,
    enqueue_webhook_event,
    sign_webhook,
    verify_webhook_signature,
)

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class Response:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class RecordingClient:
    def __init__(self, responses: list[int | Exception]) -> None:
        self.responses = responses
        self.requests: list[tuple[str, bytes, dict[str, str]]] = []

    async def post(self, url: str, *, content: bytes, headers: dict[str, str]) -> Response:
        self.requests.append((url, content, headers))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return Response(result)


def _endpoint_and_delivery() -> tuple[SecretCipher, WebhookEndpoint, str, WebhookDelivery]:
    cipher = SecretCipher({"v1": bytes([7]) * 32}, active_version="v1")
    endpoint, secret = create_webhook_endpoint(
        organization_id=uuid4(),
        url="https://events.example.test/gateway",
        event_types=["budget.threshold_reached", "rollout.changed"],
        created_by_user_id=uuid4(),
        cipher=cipher,
    )
    event_id = uuid4()
    delivery = WebhookDelivery(
        endpoint_id=endpoint.id,
        event_id=event_id,
        event_type="budget.threshold_reached",
        payload={
            "id": str(event_id),
            "type": "budget.threshold_reached",
            "created": int(NOW.timestamp()),
            "data": {"utilization_percent": 80},
        },
        status="pending",
        attempt_count=0,
        next_attempt_at=NOW,
    )
    return cipher, endpoint, secret, delivery


def test_webhook_signature_is_timestamped_context_bound_and_replay_limited() -> None:
    body = canonical_webhook_body({"id": "evt_1", "data": {"value": 1}})
    timestamp = int(NOW.timestamp())
    signature = sign_webhook(secret="whsec_test", timestamp=timestamp, body=body)

    assert verify_webhook_signature(
        secret="whsec_test",
        timestamp=timestamp,
        body=body,
        signature=signature,
        now=NOW,
    )
    assert not verify_webhook_signature(
        secret="whsec_test",
        timestamp=timestamp,
        body=body + b" ",
        signature=signature,
        now=NOW,
    )
    assert not verify_webhook_signature(
        secret="whsec_test",
        timestamp=timestamp,
        body=body,
        signature=signature,
        now=NOW + timedelta(minutes=6),
    )


def test_webhook_delivery_signs_request_and_records_success() -> None:
    cipher, endpoint, secret, delivery = _endpoint_and_delivery()
    client = RecordingClient([204])

    asyncio.run(WebhookDispatcher(cipher, client=client).deliver(delivery, endpoint, now=NOW))

    assert delivery.status == "delivered"
    assert delivery.attempt_count == 1
    assert delivery.delivered_at == NOW
    url, body, headers = client.requests[0]
    assert url == endpoint.url
    assert headers["X-Gateway-Event-Id"] == str(delivery.event_id)
    assert verify_webhook_signature(
        secret=secret,
        timestamp=int(headers["X-Gateway-Timestamp"]),
        body=body,
        signature=headers["X-Gateway-Signature"],
        now=NOW,
    )


def test_webhook_delivery_retries_transient_failures_then_stops() -> None:
    cipher, endpoint, _, delivery = _endpoint_and_delivery()
    request = httpx.Request("POST", endpoint.url)
    client = RecordingClient([httpx.ConnectError("offline", request=request), 503])
    dispatcher = WebhookDispatcher(cipher, client=client, max_attempts=2)

    asyncio.run(dispatcher.deliver(delivery, endpoint, now=NOW))

    assert delivery.status == "retrying"
    assert delivery.next_attempt_at == NOW + timedelta(seconds=30)
    asyncio.run(dispatcher.deliver(delivery, endpoint, now=delivery.next_attempt_at))
    assert delivery.status == "failed"
    assert delivery.attempt_count == 2
    assert delivery.last_error == "http_503"


def test_webhook_delivery_does_not_retry_permanent_client_error() -> None:
    cipher, endpoint, _, delivery = _endpoint_and_delivery()
    client = RecordingClient([410])

    asyncio.run(WebhookDispatcher(cipher, client=client).deliver(delivery, endpoint, now=NOW))

    assert delivery.status == "failed"
    assert delivery.attempt_count == 1
    assert delivery.last_error == "http_410"


def test_create_webhook_endpoint_rejects_invalid_event_types() -> None:
    cipher = SecretCipher({"v1": bytes([7]) * 32}, active_version="v1")
    with pytest.raises(ValueError):
        create_webhook_endpoint(
            organization_id=uuid4(),
            url="https://events.example.test/hooks",
            event_types=["unsupported"],
            created_by_user_id=uuid4(),
            cipher=cipher,
        )


def test_enqueue_webhook_event_creates_only_matching_durable_deliveries() -> None:
    organization_id = uuid4()
    matching = WebhookEndpoint(
        id=uuid4(),
        organization_id=organization_id,
        url="https://events.example.test/one",
        event_types=["rollout.changed"],
        encrypted_signing_secret="encrypted",
        encryption_key_version="v1",
        enabled=True,
    )
    other = WebhookEndpoint(
        id=uuid4(),
        organization_id=organization_id,
        url="https://events.example.test/two",
        event_types=["evaluation.completed"],
        encrypted_signing_secret="encrypted",
        encryption_key_version="v1",
        enabled=True,
    )
    result = MagicMock()
    result.all.return_value = [matching, other]
    session = MagicMock()
    session.scalars = AsyncMock(return_value=result)
    session.add = MagicMock()

    event_id = asyncio.run(
        enqueue_webhook_event(
            session,
            organization_id=organization_id,
            event_type="rollout.changed",
            data={"mode": "shadow"},
            occurred_at=NOW,
        )
    )

    session.add.assert_called_once()
    delivery = session.add.call_args.args[0]
    assert delivery.endpoint_id == matching.id
    assert delivery.event_id == event_id
    assert delivery.payload["data"] == {"mode": "shadow"}


def test_dispatch_due_webhooks_locks_delivers_and_commits() -> None:
    _, endpoint, _, delivery = _endpoint_and_delivery()
    result = MagicMock()
    result.all.return_value = [(delivery, endpoint)]
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()
    dispatcher = MagicMock()
    dispatcher.deliver = AsyncMock()

    count = asyncio.run(dispatch_due_webhooks(session, dispatcher, limit=10, now=NOW))

    assert count == 1
    dispatcher.deliver.assert_awaited_once_with(delivery, endpoint, now=NOW)
    session.commit.assert_awaited_once()
