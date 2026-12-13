import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

SDK_ROOT = Path(__file__).resolve().parents[1] / "sdks" / "python"
sys.path.insert(0, str(SDK_ROOT))

from inferdispatch import GatewayClient as InferDispatchClient  # noqa: E402
from llm_gateway import AsyncGatewayClient, GatewayClient, GatewayError  # noqa: E402


def test_inferdispatch_namespace_preserves_sdk_compatibility() -> None:
    assert InferDispatchClient is GatewayClient


def completion() -> dict[str, object]:
    return {
        "id": "chatcmpl_test",
        "object": "chat.completion",
        "created": 1,
        "model": "mock-1",
        "choices": [],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "gateway": {
            "request_id": "00000000-0000-0000-0000-000000000001",
            "provider": "mock",
            "cost_usd": 0,
            "cached": False,
        },
    }


def test_python_sdk_non_streaming_and_idempotency() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer gw_live_test"
        assert request.headers["idempotency-key"] == "request-1"
        return httpx.Response(200, json=completion())

    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport, base_url="https://gateway.test")
    client = GatewayClient(api_key="gw_live_test", http_client=http_client)

    result = client.chat.completions.create(
        {"messages": [{"role": "user", "content": "Hello"}]},
        idempotency_key="request-1",
    )

    assert not hasattr(result, "__next__")
    assert result["model"] == "mock-1"


def test_python_sdk_streams_sse_until_done() -> None:
    chunk = {
        "id": "chatcmpl_test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "mock-1",
        "choices": [{"index": 0, "delta": {"content": "Hello"}}],
    }
    body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=body))
    http_client = httpx.Client(transport=transport, base_url="https://gateway.test")
    client = GatewayClient(api_key="gw_live_test", http_client=http_client)

    stream = client.chat.completions.create(
        {"messages": [{"role": "user", "content": "Hello"}], "stream": True}
    )

    assert list(stream) == [chunk]


def test_python_sdk_raises_sanitized_gateway_error() -> None:
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(
            429,
            headers={"X-Request-ID": "request-id"},
            json={"error": {"code": "rate_limit_exceeded", "message": "Slow down."}},
        )
    )
    client = GatewayClient(
        api_key="gw_live_test",
        http_client=httpx.Client(transport=transport, base_url="https://gateway.test"),
    )

    with pytest.raises(GatewayError) as error:
        client.chat.completions.create({"messages": [{"role": "user", "content": "Hello"}]})
    assert error.value.code == "rate_limit_exceeded"
    assert error.value.request_id == "request-id"


def test_python_async_sdk_creates_completion() -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json=completion()))
    http_client = httpx.AsyncClient(transport=transport, base_url="https://gateway.test")

    async def run() -> None:
        client = AsyncGatewayClient(api_key="gw_live_test", http_client=http_client)
        result = await client.chat.completions.create(
            {"messages": [{"role": "user", "content": "Hello"}]}
        )
        assert not hasattr(result, "__aiter__")
        assert result["model"] == "mock-1"
        await http_client.aclose()

    asyncio.run(run())
