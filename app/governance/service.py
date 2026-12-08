from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Organization,
    OrganizationGovernancePolicy,
    OrganizationProviderCredential,
)
from app.providers.base import ChatProvider
from app.providers.byok import CustomerCredentialProvider
from app.schemas.chat import ChatCompletionRequest
from app.security.secrets import SecretCipher


def credential_context(organization_id: UUID, credential_id: UUID) -> str:
    return f"organization-provider:{organization_id}:{credential_id}"


def create_provider_credential(
    *,
    organization_id: UUID,
    provider: str,
    label: str,
    api_key: str,
    created_by_user_id: UUID,
    cipher: SecretCipher,
) -> OrganizationProviderCredential:
    credential_id = uuid4()
    encrypted = cipher.encrypt(
        api_key,
        context=credential_context(organization_id, credential_id),
    )
    return OrganizationProviderCredential(
        id=credential_id,
        organization_id=organization_id,
        provider=provider,
        label=label,
        encrypted_api_key=encrypted.ciphertext,
        encryption_key_version=encrypted.key_version,
        status="active",
        created_by_user_id=created_by_user_id,
    )


def rotate_provider_credential(
    credential: OrganizationProviderCredential,
    *,
    api_key: str,
    cipher: SecretCipher,
) -> None:
    encrypted = cipher.encrypt(
        api_key,
        context=credential_context(credential.organization_id, credential.id),
    )
    credential.encrypted_api_key = encrypted.ciphertext
    credential.encryption_key_version = encrypted.key_version
    credential.status = "active"
    credential.last_test_status = None
    credential.last_tested_at = None


class DatabaseGovernanceResolver:
    def __init__(self, database: AsyncSession) -> None:
        self.database = database

    async def apply(self, client_id: UUID, request: ChatCompletionRequest) -> ChatCompletionRequest:
        policy = await self.database.scalar(
            select(OrganizationGovernancePolicy)
            .join(Organization, Organization.id == OrganizationGovernancePolicy.organization_id)
            .where(Organization.client_id == client_id, Organization.status == "active")
        )
        if policy is None:
            return request
        routing = request.routing
        providers = _intersection(routing.allowed_providers, policy.allowed_providers)
        models = _intersection(routing.allowed_models, policy.allowed_models)
        regions = _intersection(routing.allowed_regions, policy.allowed_regions)
        minimum_quality = max(
            Decimal(str(routing.minimum_quality or 0)),
            policy.minimum_quality,
        )
        effective = routing.model_copy(
            update={
                "allowed_providers": providers,
                "allowed_models": models,
                "allowed_regions": regions,
                "minimum_quality": float(minimum_quality),
            }
        )
        return request.model_copy(update={"routing": effective})


class OrganizationProviderResolver:
    def __init__(self, database: AsyncSession, cipher: SecretCipher) -> None:
        self.database = database
        self.cipher = cipher

    async def resolve(
        self,
        client_id: UUID,
        platform_providers: tuple[ChatProvider, ...],
    ) -> tuple[ChatProvider, ...]:
        organization_id = await self.database.scalar(
            select(Organization.id).where(
                Organization.client_id == client_id,
                Organization.status == "active",
            )
        )
        if organization_id is None:
            return platform_providers
        policy = await self.database.scalar(
            select(OrganizationGovernancePolicy).where(
                OrganizationGovernancePolicy.organization_id == organization_id
            )
        )
        mode = policy.credential_mode if policy is not None else "platform_only"
        if mode == "platform_only":
            return platform_providers
        credentials = (
            await self.database.scalars(
                select(OrganizationProviderCredential).where(
                    OrganizationProviderCredential.organization_id == organization_id,
                    OrganizationProviderCredential.status == "active",
                )
            )
        ).all()
        customer_providers: list[ChatProvider] = []
        for credential in credentials:
            template = next(
                (item for item in platform_providers if item.name == credential.provider),
                None,
            )
            if template is None:
                continue
            api_key = self.cipher.decrypt(
                credential.encrypted_api_key,
                context=credential_context(organization_id, credential.id),
            )
            customer_providers.append(
                CustomerCredentialProvider(
                    provider=credential.provider,
                    model=template.model,
                    api_key=api_key,
                    account_id=credential.id,
                    routing_profile=template.routing_profile,
                )
            )
        if mode == "customer_only":
            return tuple(customer_providers)
        replaced = {provider.name for provider in customer_providers}
        return tuple(
            item for item in platform_providers if item.name not in replaced
        ) + tuple(customer_providers)


def _intersection(requested: list[str] | None, governed: list[str]) -> list[str] | None:
    if not governed:
        return requested
    if requested is None:
        return list(governed)
    return [value for value in requested if value in governed]
