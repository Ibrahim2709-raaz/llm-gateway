import json
from collections.abc import AsyncIterator, Iterator, Mapping
from typing import Any, cast

import httpx

from .types import ChatCompletion, ChatCompletionChunk, ChatCompletionRequest


class GatewayError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str, request_id: str | None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.request_id = request_id


def _raise_for_gateway_error(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        payload = response.json().get("error", {})
    except ValueError:
        payload = {}
    raise GatewayError(
        response.status_code,
        str(payload.get("code", "gateway_error")),
        str(payload.get("message", "The gateway request failed.")),
        response.headers.get("X-Request-ID"),
    )


def _headers(api_key: str, idempotency_key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {api_key}"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


class _SyncCompletions:
    def __init__(self, client: httpx.Client, api_key: str) -> None:
        self._client = client
        self._api_key = api_key

    def create(
        self,
        request: ChatCompletionRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChatCompletion | Iterator[ChatCompletionChunk]:
        payload = dict(request)
        if payload.get("stream"):
            return self._stream(payload)
        response = self._client.post(
            "/v1/chat/completions",
            json=payload,
            headers=_headers(self._api_key, idempotency_key),
        )
        _raise_for_gateway_error(response)
        return cast(ChatCompletion, response.json())

    def _stream(self, payload: Mapping[str, Any]) -> Iterator[ChatCompletionChunk]:
        with self._client.stream(
            "POST",
            "/v1/chat/completions",
            json=payload,
            headers=_headers(self._api_key),
        ) as response:
            _raise_for_gateway_error(response)
            for line in response.iter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:]
                if data == "[DONE]":
                    return
                yield cast(ChatCompletionChunk, json.loads(data))


class _AsyncCompletions:
    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        self._client = client
        self._api_key = api_key

    async def create(
        self,
        request: ChatCompletionRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChatCompletion | AsyncIterator[ChatCompletionChunk]:
        payload = dict(request)
        if payload.get("stream"):
            return self._stream(payload)
        response = await self._client.post(
            "/v1/chat/completions",
            json=payload,
            headers=_headers(self._api_key, idempotency_key),
        )
        _raise_for_gateway_error(response)
        return cast(ChatCompletion, response.json())

    async def _stream(self, payload: Mapping[str, Any]) -> AsyncIterator[ChatCompletionChunk]:
        async with self._client.stream(
            "POST",
            "/v1/chat/completions",
            json=payload,
            headers=_headers(self._api_key),
        ) as response:
            _raise_for_gateway_error(response)
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:]
                if data == "[DONE]":
                    return
                yield cast(ChatCompletionChunk, json.loads(data))


class _SyncChat:
    def __init__(self, client: httpx.Client, api_key: str) -> None:
        self.completions = _SyncCompletions(client, api_key)


class _AsyncChat:
    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        self.completions = _AsyncCompletions(client, api_key)


class GatewayClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "http://localhost:8000",
        timeout: float = 60.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(base_url=base_url, timeout=timeout)
        self.chat = _SyncChat(self._client, api_key)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "GatewayClient":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


class AsyncGatewayClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "http://localhost:8000",
        timeout: float = 60.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self.chat = _AsyncChat(self._client, api_key)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> "AsyncGatewayClient":
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.close()
