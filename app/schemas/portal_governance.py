from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class GovernanceSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateProviderCredentialRequest(GovernanceSchema):
    provider: Literal["openai", "anthropic"]
    label: str = Field(min_length=1, max_length=100)
    api_key: SecretStr = Field(min_length=8, max_length=512)


class RotateProviderCredentialRequest(GovernanceSchema):
    api_key: SecretStr = Field(min_length=8, max_length=512)


class ProviderCredentialResponse(GovernanceSchema):
    id: UUID
    provider: Literal["openai", "anthropic"]
    label: str
    status: Literal["active", "disabled"]
    last_test_status: Literal["passed", "failed"] | None
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProviderCredentialListResponse(GovernanceSchema):
    data: list[ProviderCredentialResponse]


class ProviderConnectionTestResponse(GovernanceSchema):
    credential_id: UUID
    status: Literal["passed", "failed"]


class GovernancePolicyRequest(GovernanceSchema):
    allowed_providers: list[Literal["openai", "anthropic", "local", "mock"]] = Field(
        default_factory=list
    )
    allowed_models: list[str] = Field(default_factory=list)
    allowed_regions: list[str] = Field(default_factory=list)
    minimum_quality: float = Field(default=0, ge=0, le=1)
    metadata_retention_days: int = Field(default=90, ge=1, le=3650)
    prompt_retention_enabled: Literal[False] = False
    credential_mode: Literal["platform_only", "customer_preferred", "customer_only"] = (
        "platform_only"
    )

    @field_validator("allowed_providers", "allowed_models", "allowed_regions")
    @classmethod
    def values_must_be_unique(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("Governance allowlists must contain unique values")
        return values


class GovernancePolicyResponse(GovernancePolicyRequest):
    organization_id: UUID
    updated_at: datetime | None = None
