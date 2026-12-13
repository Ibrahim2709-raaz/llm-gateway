from uuid import UUID

from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from app.providers.anthropic import AnthropicProvider
from app.providers.base import ChatProvider, ModelRoutingProfile, ProviderResult
from app.providers.openai import OpenAIProvider
from app.schemas.chat import ChatCompletionRequest


class CustomerCredentialProvider:
    """A request-scoped provider that closes its customer-authenticated client."""

    credential_source = "customer"

    def __init__(
        self,
        *,
        provider: str,
        model: str,
        api_key: str,
        account_id: UUID,
        routing_profile: ModelRoutingProfile,
    ) -> None:
        self.name = provider
        self.model = model
        self.api_key = api_key
        self.provider_account_id = account_id
        self.routing_profile = routing_profile

    async def complete(self, request: ChatCompletionRequest) -> ProviderResult:
        profile = self.routing_profile
        if self.name == "openai":
            async with AsyncOpenAI(api_key=self.api_key, max_retries=0) as client:
                provider: ChatProvider = OpenAIProvider(
                    client,
                    model=self.model,
                    input_cost_per_million_usd=float(profile.input_cost_per_million_usd),
                    output_cost_per_million_usd=float(profile.output_cost_per_million_usd),
                    estimated_latency_ms=profile.estimated_latency_ms,
                    quality_score=profile.quality_score,
                )
                return await provider.complete(request)
        async with AsyncAnthropic(api_key=self.api_key, max_retries=0) as client:
            provider = AnthropicProvider(
                client,
                model=self.model,
                input_cost_per_million_usd=float(profile.input_cost_per_million_usd),
                output_cost_per_million_usd=float(profile.output_cost_per_million_usd),
                estimated_latency_ms=profile.estimated_latency_ms,
                quality_score=profile.quality_score,
            )
            return await provider.complete(request)
