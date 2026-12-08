from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.providers.base import ModelRoutingProfile, ProviderResult
from app.providers.byok import CustomerCredentialProvider
from app.schemas.chat import ChatCompletionRequest, ChatMessage


def provider(name: str) -> CustomerCredentialProvider:
    return CustomerCredentialProvider(
        provider=name,
        model="customer-model",
        api_key="provider-secret",
        account_id=uuid4(),
        routing_profile=ModelRoutingProfile(
            input_cost_per_million_usd=Decimal("2"),
            output_cost_per_million_usd=Decimal("4"),
            estimated_latency_ms=123,
            quality_score=0.91,
        ),
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("provider_name", "client_name", "adapter_name"),
    [
        ("openai", "AsyncOpenAI", "OpenAIProvider"),
        ("anthropic", "AsyncAnthropic", "AnthropicProvider"),
    ],
)
async def test_customer_provider_uses_and_closes_request_scoped_client(
    monkeypatch: pytest.MonkeyPatch,
    provider_name: str,
    client_name: str,
    adapter_name: str,
) -> None:
    client = MagicMock()
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=client)
    context.__aexit__ = AsyncMock(return_value=False)
    client_factory = MagicMock(return_value=context)
    monkeypatch.setattr(f"app.providers.byok.{client_name}", client_factory)
    expected = ProviderResult(
        content="customer result",
        model="customer-model",
        prompt_tokens=2,
        completion_tokens=3,
        finish_reason="stop",
        cost_usd=Decimal("0.01"),
    )
    delegate = MagicMock()
    delegate.complete = AsyncMock(return_value=expected)
    adapter = MagicMock(return_value=delegate)
    monkeypatch.setattr(f"app.providers.byok.{adapter_name}", adapter)

    result = await provider(provider_name).complete(
        ChatCompletionRequest(messages=[ChatMessage(role="user", content="hello")])
    )

    assert result == expected
    client_factory.assert_called_once_with(api_key="provider-secret", max_retries=0)
    context.__aexit__.assert_awaited_once()
    adapter.assert_called_once()
