from datetime import UTC, datetime
from typing import Annotated, NoReturn, Protocol
from uuid import UUID

from anthropic import AsyncAnthropic
from fastapi import APIRouter, Depends, Response, status
from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import GatewayError
from app.db.models import OrganizationGovernancePolicy, OrganizationProviderCredential
from app.db.session import get_database_session
from app.governance.service import (
    create_provider_credential,
    credential_context,
    rotate_provider_credential,
)
from app.identity.audit import append_audit_event
from app.identity.authorization import (
    GOVERNANCE_MANAGE,
    AuthorizationError,
    require_organization_permission,
)
from app.identity.dependencies import (
    BrowserIdentity,
    authenticate_portal_session,
    require_portal_csrf,
)
from app.schemas.portal_governance import (
    CreateProviderCredentialRequest,
    GovernancePolicyRequest,
    GovernancePolicyResponse,
    ProviderConnectionTestResponse,
    ProviderCredentialListResponse,
    ProviderCredentialResponse,
    RotateProviderCredentialRequest,
)
from app.security.secrets import SecretCipher

router = APIRouter(
    prefix="/v1/portal/organizations/{organization_id}/governance",
    tags=["Portal governance"],
)


class ProviderConnectionTester(Protocol):
    async def test(self, provider: str, api_key: str) -> bool: ...


class OfficialProviderConnectionTester:
    async def test(self, provider: str, api_key: str) -> bool:
        try:
            if provider == "openai":
                async with AsyncOpenAI(api_key=api_key, timeout=10, max_retries=0) as client:
                    await client.models.list()
            else:
                async with AsyncAnthropic(api_key=api_key, timeout=10, max_retries=0) as client:
                    await client.models.list(limit=1)
        except Exception:
            return False
        return True


def get_provider_connection_tester() -> ProviderConnectionTester:
    return OfficialProviderConnectionTester()


def _authorize(identity: BrowserIdentity, organization_id: UUID) -> None:
    try:
        require_organization_permission(
            identity.principal,
            organization_id=organization_id,
            permission=GOVERNANCE_MANAGE,
        )
    except AuthorizationError as exc:
        _raise_authorization_error(exc)


def _raise_authorization_error(error: AuthorizationError) -> NoReturn:
    if error.code == "cross_organization_access":
        raise GatewayError(
            "The organization is unavailable.",
            code="organization_unavailable",
            status_code=status.HTTP_404_NOT_FOUND,
        ) from error
    raise GatewayError(
        "Owner permission is required to manage governance.",
        code=error.code,
        error_type="authorization_error",
        status_code=status.HTTP_403_FORBIDDEN,
    ) from error


def _credential_response(item: OrganizationProviderCredential) -> ProviderCredentialResponse:
    return ProviderCredentialResponse(
        id=item.id,
        provider=item.provider,
        label=item.label,
        status=item.status,
        last_test_status=item.last_test_status,
        last_tested_at=item.last_tested_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


async def _load_credential(
    database: AsyncSession,
    *,
    organization_id: UUID,
    credential_id: UUID,
    for_update: bool = False,
) -> OrganizationProviderCredential:
    statement = select(OrganizationProviderCredential).where(
        OrganizationProviderCredential.id == credential_id,
        OrganizationProviderCredential.organization_id == organization_id,
    )
    if for_update:
        statement = statement.with_for_update()
    credential = await database.scalar(statement)
    if credential is None:
        raise GatewayError(
            "The provider credential was not found.",
            code="provider_credential_not_found",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return credential


@router.post(
    "/provider-credentials",
    response_model=ProviderCredentialResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="createPortalProviderCredential",
)
async def create_credential(
    organization_id: UUID,
    payload: CreateProviderCredentialRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProviderCredentialResponse:
    _authorize(identity, organization_id)
    credential = create_provider_credential(
        organization_id=organization_id,
        provider=payload.provider,
        label=payload.label,
        api_key=payload.api_key.get_secret_value(),
        created_by_user_id=identity.authentication.user.id,
        cipher=SecretCipher.from_settings(settings),
    )
    database.add(credential)
    await database.flush()
    await append_audit_event(
        database,
        principal=identity.principal,
        action="governance.provider_credential_created",
        resource_type="organization_provider_credential",
        organization_id=organization_id,
        resource_id=str(credential.id),
        event_data={"provider": credential.provider, "label": credential.label},
    )
    await database.commit()
    await database.refresh(credential)
    return _credential_response(credential)


@router.get(
    "/provider-credentials",
    response_model=ProviderCredentialListResponse,
    operation_id="listPortalProviderCredentials",
)
async def list_credentials(
    organization_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> ProviderCredentialListResponse:
    _authorize(identity, organization_id)
    items = (
        await database.scalars(
            select(OrganizationProviderCredential)
            .where(OrganizationProviderCredential.organization_id == organization_id)
            .order_by(OrganizationProviderCredential.created_at.desc())
        )
    ).all()
    return ProviderCredentialListResponse(data=[_credential_response(item) for item in items])


@router.post(
    "/provider-credentials/{credential_id}/rotate",
    response_model=ProviderCredentialResponse,
    operation_id="rotatePortalProviderCredential",
)
async def rotate_credential(
    organization_id: UUID,
    credential_id: UUID,
    payload: RotateProviderCredentialRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProviderCredentialResponse:
    _authorize(identity, organization_id)
    credential = await _load_credential(
        database, organization_id=organization_id, credential_id=credential_id, for_update=True
    )
    rotate_provider_credential(
        credential,
        api_key=payload.api_key.get_secret_value(),
        cipher=SecretCipher.from_settings(settings),
    )
    await append_audit_event(
        database,
        principal=identity.principal,
        action="governance.provider_credential_rotated",
        resource_type="organization_provider_credential",
        organization_id=organization_id,
        resource_id=str(credential.id),
        event_data={"provider": credential.provider},
    )
    await database.commit()
    await database.refresh(credential)
    return _credential_response(credential)


@router.post(
    "/provider-credentials/{credential_id}/test",
    response_model=ProviderConnectionTestResponse,
    operation_id="testPortalProviderCredential",
)
async def test_credential(
    organization_id: UUID,
    credential_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    tester: Annotated[ProviderConnectionTester, Depends(get_provider_connection_tester)],
) -> ProviderConnectionTestResponse:
    _authorize(identity, organization_id)
    credential = await _load_credential(
        database, organization_id=organization_id, credential_id=credential_id, for_update=True
    )
    key = SecretCipher.from_settings(settings).decrypt(
        credential.encrypted_api_key,
        context=credential_context(organization_id, credential.id),
    )
    passed = await tester.test(credential.provider, key)
    credential.last_test_status = "passed" if passed else "failed"
    credential.last_tested_at = datetime.now(UTC)
    await append_audit_event(
        database,
        principal=identity.principal,
        action="governance.provider_connection_tested",
        resource_type="organization_provider_credential",
        organization_id=organization_id,
        resource_id=str(credential.id),
        event_data={"provider": credential.provider, "status": credential.last_test_status},
    )
    await database.commit()
    return ProviderConnectionTestResponse(
        credential_id=credential.id,
        status=credential.last_test_status,
    )


@router.delete(
    "/provider-credentials/{credential_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="disablePortalProviderCredential",
)
async def disable_credential(
    organization_id: UUID,
    credential_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> Response:
    _authorize(identity, organization_id)
    credential = await _load_credential(
        database, organization_id=organization_id, credential_id=credential_id, for_update=True
    )
    credential.status = "disabled"
    await append_audit_event(
        database,
        principal=identity.principal,
        action="governance.provider_credential_disabled",
        resource_type="organization_provider_credential",
        organization_id=organization_id,
        resource_id=str(credential.id),
        event_data={"provider": credential.provider},
    )
    await database.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _policy_response(
    organization_id: UUID, policy: OrganizationGovernancePolicy | None
) -> GovernancePolicyResponse:
    if policy is None:
        return GovernancePolicyResponse(organization_id=organization_id)
    return GovernancePolicyResponse(
        organization_id=organization_id,
        allowed_providers=policy.allowed_providers,
        allowed_models=policy.allowed_models,
        allowed_regions=policy.allowed_regions,
        minimum_quality=float(policy.minimum_quality),
        metadata_retention_days=policy.metadata_retention_days,
        prompt_retention_enabled=False,
        credential_mode=policy.credential_mode,
        updated_at=policy.updated_at,
    )


@router.get(
    "/policy", response_model=GovernancePolicyResponse, operation_id="getPortalGovernancePolicy"
)
async def get_policy(
    organization_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> GovernancePolicyResponse:
    _authorize(identity, organization_id)
    policy = await database.scalar(
        select(OrganizationGovernancePolicy).where(
            OrganizationGovernancePolicy.organization_id == organization_id
        )
    )
    return _policy_response(organization_id, policy)


@router.put(
    "/policy", response_model=GovernancePolicyResponse, operation_id="updatePortalGovernancePolicy"
)
async def update_policy(
    organization_id: UUID,
    payload: GovernancePolicyRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> GovernancePolicyResponse:
    _authorize(identity, organization_id)
    policy = await database.scalar(
        select(OrganizationGovernancePolicy)
        .where(OrganizationGovernancePolicy.organization_id == organization_id)
        .with_for_update()
    )
    values = payload.model_dump()
    if policy is None:
        policy = OrganizationGovernancePolicy(
            organization_id=organization_id,
            updated_by_user_id=identity.authentication.user.id,
            **values,
        )
        database.add(policy)
    else:
        for key, value in values.items():
            setattr(policy, key, value)
        policy.updated_by_user_id = identity.authentication.user.id
    await database.flush()
    await append_audit_event(
        database,
        principal=identity.principal,
        action="governance.policy_updated",
        resource_type="organization_governance_policy",
        organization_id=organization_id,
        resource_id=str(policy.id),
        event_data={
            "allowed_providers": policy.allowed_providers,
            "allowed_models": policy.allowed_models,
            "allowed_regions": policy.allowed_regions,
            "minimum_quality": str(policy.minimum_quality),
            "metadata_retention_days": policy.metadata_retention_days,
            "credential_mode": policy.credential_mode,
        },
    )
    await database.commit()
    await database.refresh(policy)
    return _policy_response(organization_id, policy)
