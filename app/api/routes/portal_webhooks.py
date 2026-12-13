from typing import Annotated, Literal, NoReturn, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import GatewayError
from app.db.models import WebhookDelivery, WebhookEndpoint
from app.db.session import get_database_session
from app.identity.audit import append_audit_event
from app.identity.authorization import (
    WEBHOOKS_MANAGE,
    AuthorizationError,
    require_organization_permission,
)
from app.identity.dependencies import (
    BrowserIdentity,
    authenticate_portal_session,
    require_portal_csrf,
)
from app.schemas.portal_webhooks import (
    CreatedWebhookEndpointResponse,
    CreateWebhookEndpointRequest,
    RotatedWebhookSecretResponse,
    WebhookDeliveryListResponse,
    WebhookDeliveryResponse,
    WebhookEndpointListResponse,
    WebhookEndpointResponse,
    WebhookEventType,
)
from app.security.secrets import SecretCipher
from app.webhooks.service import create_webhook_endpoint, rotate_webhook_secret

router = APIRouter(
    prefix="/v1/portal/organizations/{organization_id}/webhooks",
    tags=["Portal webhooks"],
)


def _authorize(identity: BrowserIdentity, organization_id: UUID) -> None:
    try:
        require_organization_permission(
            identity.principal,
            organization_id=organization_id,
            permission=WEBHOOKS_MANAGE,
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
        "Owner permission is required to manage webhooks.",
        code=error.code,
        error_type="authorization_error",
        status_code=status.HTTP_403_FORBIDDEN,
    ) from error


def _endpoint_response(endpoint: WebhookEndpoint) -> WebhookEndpointResponse:
    return WebhookEndpointResponse(
        id=endpoint.id,
        url=endpoint.url,
        event_types=cast(list[WebhookEventType], endpoint.event_types),
        enabled=endpoint.enabled,
        created_at=endpoint.created_at,
        updated_at=endpoint.updated_at,
    )


@router.post(
    "",
    response_model=CreatedWebhookEndpointResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="createPortalWebhookEndpoint",
)
async def create_endpoint(
    organization_id: UUID,
    payload: CreateWebhookEndpointRequest,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CreatedWebhookEndpointResponse:
    _authorize(identity, organization_id)
    endpoint, secret = create_webhook_endpoint(
        organization_id=organization_id,
        url=str(payload.url),
        event_types=list(payload.event_types),
        created_by_user_id=identity.authentication.user.id,
        cipher=SecretCipher.from_settings(settings),
    )
    database.add(endpoint)
    await database.flush()
    await append_audit_event(
        database,
        principal=identity.principal,
        action="webhook.endpoint_created",
        resource_type="webhook_endpoint",
        organization_id=organization_id,
        resource_id=str(endpoint.id),
        event_data={"url": endpoint.url, "event_types": endpoint.event_types},
    )
    await database.commit()
    await database.refresh(endpoint)
    return CreatedWebhookEndpointResponse(
        **_endpoint_response(endpoint).model_dump(),
        signing_secret=secret,
    )


@router.get(
    "",
    response_model=WebhookEndpointListResponse,
    operation_id="listPortalWebhookEndpoints",
)
async def list_endpoints(
    organization_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> WebhookEndpointListResponse:
    _authorize(identity, organization_id)
    endpoints = (
        await database.scalars(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.organization_id == organization_id)
            .order_by(WebhookEndpoint.created_at.desc())
        )
    ).all()
    return WebhookEndpointListResponse(data=[_endpoint_response(item) for item in endpoints])


async def _load_endpoint(
    database: AsyncSession,
    *,
    organization_id: UUID,
    endpoint_id: UUID,
    for_update: bool = False,
) -> WebhookEndpoint:
    statement = select(WebhookEndpoint).where(
        WebhookEndpoint.id == endpoint_id,
        WebhookEndpoint.organization_id == organization_id,
    )
    if for_update:
        statement = statement.with_for_update()
    endpoint = await database.scalar(statement)
    if endpoint is None:
        raise GatewayError(
            "The webhook endpoint was not found.",
            code="webhook_endpoint_not_found",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return endpoint


@router.post(
    "/{endpoint_id}/rotate-secret",
    response_model=RotatedWebhookSecretResponse,
    operation_id="rotatePortalWebhookSecret",
)
async def rotate_secret(
    organization_id: UUID,
    endpoint_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RotatedWebhookSecretResponse:
    _authorize(identity, organization_id)
    endpoint = await _load_endpoint(
        database,
        organization_id=organization_id,
        endpoint_id=endpoint_id,
        for_update=True,
    )
    secret = rotate_webhook_secret(endpoint, cipher=SecretCipher.from_settings(settings))
    await append_audit_event(
        database,
        principal=identity.principal,
        action="webhook.secret_rotated",
        resource_type="webhook_endpoint",
        organization_id=organization_id,
        resource_id=str(endpoint.id),
    )
    await database.commit()
    return RotatedWebhookSecretResponse(endpoint_id=endpoint.id, signing_secret=secret)


@router.delete(
    "/{endpoint_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="disablePortalWebhookEndpoint",
)
async def disable_endpoint(
    organization_id: UUID,
    endpoint_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(require_portal_csrf)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
) -> Response:
    _authorize(identity, organization_id)
    endpoint = await _load_endpoint(
        database,
        organization_id=organization_id,
        endpoint_id=endpoint_id,
        for_update=True,
    )
    endpoint.enabled = False
    await append_audit_event(
        database,
        principal=identity.principal,
        action="webhook.endpoint_disabled",
        resource_type="webhook_endpoint",
        organization_id=organization_id,
        resource_id=str(endpoint.id),
    )
    await database.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{endpoint_id}/deliveries",
    response_model=WebhookDeliveryListResponse,
    operation_id="listPortalWebhookDeliveries",
)
async def list_deliveries(
    organization_id: UUID,
    endpoint_id: UUID,
    identity: Annotated[BrowserIdentity, Depends(authenticate_portal_session)],
    database: Annotated[AsyncSession, Depends(get_database_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> WebhookDeliveryListResponse:
    _authorize(identity, organization_id)
    await _load_endpoint(
        database,
        organization_id=organization_id,
        endpoint_id=endpoint_id,
    )
    deliveries = (
        await database.scalars(
            select(WebhookDelivery)
            .where(WebhookDelivery.endpoint_id == endpoint_id)
            .order_by(WebhookDelivery.created_at.desc())
            .limit(limit)
        )
    ).all()
    return WebhookDeliveryListResponse(
        data=[
            WebhookDeliveryResponse(
                id=item.id,
                event_id=item.event_id,
                event_type=cast(WebhookEventType, item.event_type),
                status=cast(Literal["pending", "delivered", "retrying", "failed"], item.status),
                attempt_count=item.attempt_count,
                response_status=item.response_status,
                last_error=item.last_error,
                next_attempt_at=item.next_attempt_at,
                delivered_at=item.delivered_at,
                created_at=item.created_at,
            )
            for item in deliveries
        ]
    )
