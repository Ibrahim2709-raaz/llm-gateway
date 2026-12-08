from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from app.api.routes.portal_governance import (
    create_credential,
    disable_credential,
    get_policy,
    list_credentials,
    rotate_credential,
    update_policy,
)
from app.api.routes.portal_governance import (
    test_credential as call_connection_test,
)
from app.core.config import Settings
from app.core.errors import GatewayError
from app.db.models import OrganizationGovernancePolicy, OrganizationProviderCredential
from app.identity.authorization import Principal
from app.schemas.portal_governance import (
    CreateProviderCredentialRequest,
    GovernancePolicyRequest,
    RotateProviderCredentialRequest,
)
from app.security.secrets import SecretCipher

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def identity(organization_id: UUID, *, role: str = "owner") -> MagicMock:
    result = MagicMock()
    result.principal = Principal(
        actor_type="user",
        actor_id=uuid4(),
        organization_id=organization_id,
        organization_role=role,
    )
    result.authentication.user.id = result.principal.actor_id
    return result


@pytest.mark.anyio
async def test_owner_creates_and_lists_credential_without_returning_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id = uuid4()
    database = MagicMock()
    database.add = MagicMock()
    database.flush = AsyncMock()
    database.commit = AsyncMock()

    async def refresh(item: OrganizationProviderCredential) -> None:
        item.created_at = NOW
        item.updated_at = NOW

    database.refresh = AsyncMock(side_effect=refresh)
    monkeypatch.setattr(
        "app.api.routes.portal_governance.append_audit_event",
        AsyncMock(),
    )
    created = await create_credential(
        organization_id,
        CreateProviderCredentialRequest(
            provider="openai",
            label="production",
            api_key="sk-private-value",
        ),
        identity(organization_id),
        database,
        Settings(_env_file=None),
    )
    assert "private" not in created.model_dump_json()
    stored = database.add.call_args.args[0]
    assert "sk-private-value" not in stored.encrypted_api_key

    scalar_result = MagicMock()
    scalar_result.all.return_value = [stored]
    database.scalars = AsyncMock(return_value=scalar_result)
    listing = await list_credentials(organization_id, identity(organization_id), database)
    assert "encrypted_api_key" not in listing.model_dump_json()
    assert "private" not in listing.model_dump_json()


@pytest.mark.anyio
async def test_connection_test_returns_only_sanitized_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id = uuid4()
    credential_id = uuid4()
    settings = Settings(_env_file=None)
    cipher = SecretCipher.from_settings(settings)
    encrypted = cipher.encrypt(
        "sk-provider-secret",
        context=f"organization-provider:{organization_id}:{credential_id}",
    )
    stored = OrganizationProviderCredential(
        id=credential_id,
        organization_id=organization_id,
        provider="openai",
        label="production",
        encrypted_api_key=encrypted.ciphertext,
        encryption_key_version=encrypted.key_version,
        status="active",
        created_at=NOW,
        updated_at=NOW,
    )
    database = MagicMock()
    database.scalar = AsyncMock(return_value=stored)
    database.commit = AsyncMock()
    monkeypatch.setattr(
        "app.api.routes.portal_governance.append_audit_event",
        AsyncMock(),
    )
    tester = MagicMock()
    tester.test = AsyncMock(return_value=True)

    response = await call_connection_test(
        organization_id,
        credential_id,
        identity(organization_id),
        database,
        settings,
        tester,
    )
    tester.test.assert_awaited_once_with("openai", "sk-provider-secret")
    assert response.status == "passed"
    assert "secret" not in response.model_dump_json()


@pytest.mark.anyio
async def test_only_owner_can_manage_governance() -> None:
    organization_id = uuid4()
    with pytest.raises(GatewayError) as denied:
        await list_credentials(
            organization_id,
            identity(organization_id, role="developer"),
            MagicMock(),
        )
    assert denied.value.status_code == 403


@pytest.mark.anyio
async def test_policy_update_is_audited(monkeypatch: pytest.MonkeyPatch) -> None:
    organization_id = uuid4()
    database = MagicMock()
    database.scalar = AsyncMock(return_value=None)
    database.add = MagicMock()
    database.flush = AsyncMock()
    database.commit = AsyncMock()

    async def refresh(policy: OrganizationGovernancePolicy) -> None:
        policy.updated_at = NOW

    database.refresh = AsyncMock(side_effect=refresh)
    audit = AsyncMock()
    monkeypatch.setattr("app.api.routes.portal_governance.append_audit_event", audit)
    response = await update_policy(
        organization_id,
        GovernancePolicyRequest(
            allowed_providers=["openai"],
            allowed_models=["gpt-5"],
            allowed_regions=["ca"],
            minimum_quality=0.8,
            credential_mode="customer_preferred",
        ),
        identity(organization_id),
        database,
    )
    assert response.allowed_regions == ["ca"]
    assert response.prompt_retention_enabled is False
    audit.assert_awaited_once()


@pytest.mark.anyio
async def test_owner_rotates_and_disables_only_the_scoped_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id = uuid4()
    stored = OrganizationProviderCredential(
        id=uuid4(),
        organization_id=organization_id,
        provider="anthropic",
        label="primary",
        encrypted_api_key="development.nonce.ciphertext",
        encryption_key_version="development",
        status="active",
        created_at=NOW,
        updated_at=NOW,
    )
    database = MagicMock()
    database.scalar = AsyncMock(return_value=stored)
    database.commit = AsyncMock()
    database.refresh = AsyncMock()
    audit = AsyncMock()
    monkeypatch.setattr("app.api.routes.portal_governance.append_audit_event", audit)

    rotated = await rotate_credential(
        organization_id,
        stored.id,
        RotateProviderCredentialRequest(api_key="sk-ant-rotated-value"),
        identity(organization_id),
        database,
        Settings(_env_file=None),
    )
    assert rotated.status == "active"
    assert "sk-ant-rotated-value" not in stored.encrypted_api_key

    response = await disable_credential(
        organization_id,
        stored.id,
        identity(organization_id),
        database,
    )
    assert response.status_code == 204
    assert stored.status == "disabled"
    assert audit.await_count == 2


@pytest.mark.anyio
async def test_missing_policy_returns_privacy_safe_defaults() -> None:
    organization_id = uuid4()
    database = MagicMock()
    database.scalar = AsyncMock(return_value=None)
    policy = await get_policy(organization_id, identity(organization_id), database)
    assert policy.organization_id == organization_id
    assert policy.allowed_providers == []
    assert policy.prompt_retention_enabled is False
