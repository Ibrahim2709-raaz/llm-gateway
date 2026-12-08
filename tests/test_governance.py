from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OrganizationGovernancePolicy, OrganizationProviderCredential
from app.governance.service import (
    DatabaseGovernanceResolver,
    OrganizationProviderResolver,
    create_provider_credential,
    credential_context,
    rotate_provider_credential,
)
from app.providers.base import ModelRoutingProfile, ProviderResult
from app.providers.byok import CustomerCredentialProvider
from app.routing.service import ProviderRouter
from app.schemas.chat import ChatCompletionRequest, ChatMessage, RoutingOptions
from app.schemas.portal_governance import GovernancePolicyRequest
from app.security.secrets import SecretCipher, SecretEncryptionError


class GovernedProvider:
    def __init__(self, name: str, model: str, quality: float, region: str) -> None:
        self.name = name
        self.model = model
        self.routing_profile = ModelRoutingProfile(
            input_cost_per_million_usd=Decimal("1"),
            output_cost_per_million_usd=Decimal("1"),
            estimated_latency_ms=100,
            quality_score=quality,
            region=region,
        )

    async def complete(self, request: ChatCompletionRequest) -> ProviderResult:
        return ProviderResult(
            content="ok",
            model=self.model,
            prompt_tokens=1,
            completion_tokens=1,
            finish_reason="stop",
        )


def test_provider_keys_are_encrypted_and_rotation_is_tenant_bound() -> None:
    cipher = SecretCipher({"v1": b"a" * 32}, active_version="v1")
    first_org = uuid4()
    second_org = uuid4()
    credential = create_provider_credential(
        organization_id=first_org,
        provider="openai",
        label="primary",
        api_key="sk-private-original",
        created_by_user_id=uuid4(),
        cipher=cipher,
    )
    assert "sk-private-original" not in credential.encrypted_api_key
    assert cipher.decrypt(
        credential.encrypted_api_key,
        context=credential_context(first_org, credential.id),
    ) == "sk-private-original"
    with pytest.raises(SecretEncryptionError):
        cipher.decrypt(
            credential.encrypted_api_key,
            context=credential_context(second_org, credential.id),
        )

    rotate_provider_credential(credential, api_key="sk-private-rotated", cipher=cipher)
    assert cipher.decrypt(
        credential.encrypted_api_key,
        context=credential_context(first_org, credential.id),
    ) == "sk-private-rotated"


@pytest.mark.anyio
async def test_governance_policy_intersects_request_and_blocks_ineligible_routes() -> None:
    database = AsyncMock(spec=AsyncSession)
    database.scalar.return_value = OrganizationGovernancePolicy(
        organization_id=uuid4(),
        allowed_providers=["openai"],
        allowed_models=["gpt-governed"],
        allowed_regions=["ca"],
        minimum_quality=Decimal("0.8"),
        metadata_retention_days=30,
        prompt_retention_enabled=False,
        credential_mode="platform_only",
    )
    request = ChatCompletionRequest(
        messages=[ChatMessage(role="user", content="hello")],
        routing=RoutingOptions(allowed_providers=["openai", "anthropic"]),
    )
    effective = await DatabaseGovernanceResolver(database).apply(uuid4(), request)
    assert effective.routing.allowed_providers == ["openai"]
    assert effective.routing.allowed_models == ["gpt-governed"]
    assert effective.routing.allowed_regions == ["ca"]
    assert effective.routing.minimum_quality == 0.8

    providers = (
        GovernedProvider("openai", "gpt-governed", 0.9, "ca"),
        GovernedProvider("openai", "wrong-model", 0.99, "ca"),
        GovernedProvider("openai", "gpt-governed", 0.99, "us"),
        GovernedProvider("anthropic", "gpt-governed", 0.99, "ca"),
    )
    plan = ProviderRouter(providers).plan(effective)
    assert len(plan.candidates) == 1
    assert plan.candidates[0].provider.name == "openai"
    assert plan.candidates[0].provider.routing_profile.region == "ca"


def test_prompt_retention_cannot_be_enabled() -> None:
    with pytest.raises(ValidationError):
        GovernancePolicyRequest(prompt_retention_enabled=True)


def test_governance_models_have_safe_defaults() -> None:
    policy = GovernancePolicyRequest()
    assert policy.prompt_retention_enabled is False
    assert policy.credential_mode == "platform_only"


@pytest.mark.anyio
async def test_customer_preferred_credentials_replace_only_matching_platform_provider() -> None:
    cipher = SecretCipher({"v1": b"a" * 32}, active_version="v1")
    organization_id = uuid4()
    account_id = uuid4()
    encrypted = cipher.encrypt(
        "sk-customer-provider",
        context=credential_context(organization_id, account_id),
    )
    account = OrganizationProviderCredential(
        id=account_id,
        organization_id=organization_id,
        provider="openai",
        label="primary",
        encrypted_api_key=encrypted.ciphertext,
        encryption_key_version="v1",
        status="active",
    )
    policy = OrganizationGovernancePolicy(
        organization_id=organization_id,
        credential_mode="customer_preferred",
    )
    database = AsyncMock(spec=AsyncSession)
    database.scalar.side_effect = [organization_id, policy]
    result = MagicMock()
    result.all.return_value = [account]
    database.scalars.return_value = result
    openai = GovernedProvider("openai", "gpt-governed", 0.9, "ca")
    anthropic = GovernedProvider("anthropic", "claude-governed", 0.9, "ca")

    resolved = await OrganizationProviderResolver(database, cipher).resolve(
        uuid4(),
        (openai, anthropic),
    )
    assert [item.name for item in resolved] == ["anthropic", "openai"]
    assert isinstance(resolved[1], CustomerCredentialProvider)
    assert resolved[1].credential_source == "customer"
    assert resolved[1].provider_account_id == account_id
