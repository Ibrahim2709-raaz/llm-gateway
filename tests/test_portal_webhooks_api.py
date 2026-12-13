from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.api.routes.portal_webhooks import (
    create_endpoint,
    disable_endpoint,
    list_deliveries,
    list_endpoints,
    rotate_secret,
)
from app.core.config import Settings
from app.core.errors import GatewayError
from app.db.models import WebhookDelivery, WebhookEndpoint
from app.identity.authorization import Principal
from app.schemas.portal_webhooks import CreateWebhookEndpointRequest

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def identity(organization_id: UUID | None = None, *, role: str = "owner") -> MagicMock:
    organization = organization_id or uuid4()
    result = MagicMock()
    result.principal = Principal(
        actor_type="user",
        actor_id=uuid4(),
        organization_id=organization,
        organization_role=role,
    )
    result.authentication.user.id = result.principal.actor_id
    return result


def endpoint(organization_id: UUID) -> WebhookEndpoint:
    return WebhookEndpoint(
        id=uuid4(),
        organization_id=organization_id,
        url="https://events.example.test/hooks",
        event_types=["rollout.changed"],
        encrypted_signing_secret="v1.nonce.ciphertext",
        encryption_key_version="v1",
        enabled=True,
        created_by_user_id=uuid4(),
        created_at=NOW,
        updated_at=NOW,
    )


def test_webhook_endpoint_schema_rejects_unsafe_or_duplicate_targets() -> None:
    for url in (
        "http://events.example.test/hooks",
        "https://localhost/hooks",
        "https://127.0.0.1/hooks",
    ):
        with pytest.raises(ValidationError):
            CreateWebhookEndpointRequest(url=url, event_types=["rollout.changed"])
    with pytest.raises(ValidationError):
        CreateWebhookEndpointRequest(
            url="https://events.example.test/hooks",
            event_types=["rollout.changed", "rollout.changed"],
        )


@pytest.mark.anyio
async def test_owner_creates_and_lists_webhook_without_returning_ciphertext(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id = uuid4()
    owner = identity(organization_id)
    database = MagicMock()
    database.add = MagicMock()
    database.flush = AsyncMock()
    database.commit = AsyncMock()

    async def refresh(created_endpoint: WebhookEndpoint) -> None:
        created_endpoint.created_at = NOW
        created_endpoint.updated_at = NOW
        created_endpoint.enabled = True

    database.refresh = AsyncMock(side_effect=refresh)
    audit = AsyncMock()
    monkeypatch.setattr("app.api.routes.portal_webhooks.append_audit_event", audit)
    payload = CreateWebhookEndpointRequest(
        url="https://events.example.test/hooks",
        event_types=["rollout.changed"],
    )

    created = await create_endpoint(
        organization_id,
        payload,
        owner,
        database,
        Settings(_env_file=None),
    )

    assert created.signing_secret.startswith("whsec_")
    assert not hasattr(created, "encrypted_signing_secret")
    database.add.assert_called_once()
    audit.assert_awaited_once()

    stored = endpoint(organization_id)
    scalar_result = MagicMock()
    scalar_result.all.return_value = [stored]
    database.scalars = AsyncMock(return_value=scalar_result)
    listing = await list_endpoints(organization_id, owner, database)
    assert listing.data[0].id == stored.id
    assert "ciphertext" not in listing.model_dump_json()


@pytest.mark.anyio
async def test_owner_rotates_disables_and_inspects_webhook_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id = uuid4()
    owner = identity(organization_id)
    stored = endpoint(organization_id)
    database = MagicMock()
    database.scalar = AsyncMock(return_value=stored)
    database.commit = AsyncMock()
    audit = AsyncMock()
    monkeypatch.setattr("app.api.routes.portal_webhooks.append_audit_event", audit)

    rotated = await rotate_secret(
        organization_id,
        stored.id,
        owner,
        database,
        Settings(_env_file=None),
    )
    assert rotated.signing_secret.startswith("whsec_")
    assert audit.await_count == 1

    response = await disable_endpoint(organization_id, stored.id, owner, database)
    assert response.status_code == 204
    assert stored.enabled is False

    delivery = WebhookDelivery(
        id=uuid4(),
        endpoint_id=stored.id,
        event_id=uuid4(),
        event_type="rollout.changed",
        payload={},
        status="delivered",
        attempt_count=1,
        next_attempt_at=NOW,
        response_status=204,
        delivered_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )
    scalar_result = MagicMock()
    scalar_result.all.return_value = [delivery]
    database.scalars = AsyncMock(return_value=scalar_result)
    listing = await list_deliveries(organization_id, stored.id, owner, database, 50)
    assert listing.data[0].event_id == delivery.event_id
    assert listing.data[0].status == "delivered"


@pytest.mark.anyio
async def test_webhook_routes_hide_cross_tenant_and_missing_endpoints() -> None:
    organization_id = uuid4()
    database = MagicMock()
    database.scalar = AsyncMock(return_value=None)
    with pytest.raises(GatewayError) as cross_tenant:
        await list_endpoints(organization_id, identity(uuid4()), database)
    assert cross_tenant.value.status_code == 404

    with pytest.raises(GatewayError) as missing:
        await rotate_secret(
            organization_id,
            uuid4(),
            identity(organization_id),
            database,
            Settings(_env_file=None),
        )
    assert missing.value.status_code == 404


@pytest.mark.anyio
async def test_developer_cannot_manage_webhooks() -> None:
    organization_id = uuid4()
    with pytest.raises(GatewayError) as denied:
        await list_endpoints(
            organization_id, identity(organization_id, role="developer"), MagicMock()
        )
    assert denied.value.status_code == 403
