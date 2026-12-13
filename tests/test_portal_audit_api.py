from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.routes.portal_audit import export_audit_events
from app.db.models import AuditEvent
from app.main import create_app


def test_portal_audit_feed_is_in_openapi_contract() -> None:
    with TestClient(create_app()) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/portal/organizations/{organization_id}/audit-events" in paths
    assert "/v1/portal/organizations/{organization_id}/audit-events/export.csv" in paths


@pytest.mark.anyio
async def test_audit_export_is_tenant_scoped_csv(monkeypatch: pytest.MonkeyPatch) -> None:
    organization_id = uuid4()
    event = AuditEvent(
        id=uuid4(),
        organization_id=organization_id,
        actor_type="user",
        actor_id=uuid4(),
        action="governance.policy_updated",
        resource_type="organization_governance_policy",
        resource_id=str(uuid4()),
        request_id=uuid4(),
        event_data={"allowed_regions": ["ca"]},
        created_at=datetime(2026, 12, 7, tzinfo=UTC),
    )
    listing = AsyncMock(return_value=[event])
    monkeypatch.setattr(
        "app.api.routes.portal_audit.list_organization_audit_events",
        listing,
    )
    identity = MagicMock()
    response = await export_audit_events(
        organization_id,
        identity,
        AsyncMock(),
    )
    chunks = [chunk async for chunk in response.body_iterator]
    body = b"".join(
        chunk.encode("utf-8") if isinstance(chunk, str) else chunk for chunk in chunks
    ).decode("utf-8")
    assert "governance.policy_updated" in body
    assert '""allowed_regions"": [""ca""]' not in body
    assert "allowed_regions" in body
    listing.assert_awaited_once()
