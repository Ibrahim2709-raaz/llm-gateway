import ipaddress
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator

WebhookEventType = Literal[
    "budget.threshold_reached",
    "budget.limit_reached",
    "provider.health_changed",
    "evaluation.completed",
    "evaluation.failed",
    "rollout.changed",
]


class WebhookSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateWebhookEndpointRequest(WebhookSchema):
    url: AnyHttpUrl
    event_types: list[WebhookEventType] = Field(min_length=1, max_length=6)

    @field_validator("url")
    @classmethod
    def require_public_https(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.scheme != "https":
            raise ValueError("Webhook endpoints must use HTTPS")
        host = value.host or ""
        if host.lower() == "localhost" or host.lower().endswith(".local"):
            raise ValueError("Webhook endpoints cannot target local hosts")
        try:
            address = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            return value
        if not address.is_global:
            raise ValueError("Webhook endpoints must use a public address")
        return value

    @field_validator("event_types")
    @classmethod
    def event_types_must_be_unique(cls, value: list[WebhookEventType]) -> list[WebhookEventType]:
        if len(value) != len(set(value)):
            raise ValueError("Webhook event types must be unique")
        return value


class WebhookEndpointResponse(WebhookSchema):
    id: UUID
    url: str
    event_types: list[WebhookEventType]
    enabled: bool
    created_at: datetime
    updated_at: datetime


class CreatedWebhookEndpointResponse(WebhookEndpointResponse):
    signing_secret: str


class WebhookEndpointListResponse(WebhookSchema):
    data: list[WebhookEndpointResponse]


class RotatedWebhookSecretResponse(WebhookSchema):
    endpoint_id: UUID
    signing_secret: str


class WebhookDeliveryResponse(WebhookSchema):
    id: UUID
    event_id: UUID
    event_type: WebhookEventType
    status: Literal["pending", "delivered", "retrying", "failed"]
    attempt_count: int = Field(ge=0)
    response_status: int | None
    last_error: str | None
    next_attempt_at: datetime
    delivered_at: datetime | None
    created_at: datetime


class WebhookDeliveryListResponse(WebhookSchema):
    data: list[WebhookDeliveryResponse]
