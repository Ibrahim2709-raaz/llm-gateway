import json
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from redis.asyncio import Redis

from app.api.routes.chat import get_idempotency_store
from app.idempotency.service import (
    IdempotencyClaim,
    IdempotencyConflictError,
    IdempotencyInProgressError,
    IdempotencyUnavailableError,
    RedisIdempotencyStore,
    canonical_request_hash,
)
from app.main import app
from app.schemas.chat import ChatCompletionRequest


class ExampleResponse(BaseModel):
    value: str


def make_store(redis: Redis) -> RedisIdempotencyStore:
    return RedisIdempotencyStore(
        redis,
        secret="test-secret",
        completed_ttl_seconds=3600,
        processing_ttl_seconds=60,
    )


def request_hash(content: str = "hello") -> str:
    return canonical_request_hash(
        ChatCompletionRequest.model_validate({"messages": [{"role": "user", "content": content}]})
    )


def test_canonical_hash_is_order_independent_and_contains_no_prompt() -> None:
    first = ChatCompletionRequest.model_validate(
        {"model": "auto", "messages": [{"role": "user", "content": "secret prompt"}]}
    )
    second = ChatCompletionRequest.model_validate(
        {"messages": [{"content": "secret prompt", "role": "user"}], "model": "auto"}
    )

    first_hash = canonical_request_hash(first)

    assert first_hash == canonical_request_hash(second)
    assert "secret prompt" not in first_hash


@pytest.mark.anyio
async def test_claim_creates_hashed_processing_record_without_storing_raw_key() -> None:
    redis = Mock(spec=Redis)
    redis.set = AsyncMock(return_value=True)
    store = make_store(redis)

    claim = await store.claim(
        scope_id=uuid4(),
        operation="chat.completions.create",
        key="customer-retry-key",
        request_hash=request_hash(),
    )

    assert not claim.replayed
    storage_key = redis.set.await_args.args[0]
    assert storage_key.startswith("idempotency:v1:")
    assert "customer-retry-key" not in storage_key
    assert redis.set.await_args.kwargs == {"ex": 60, "nx": True}


@pytest.mark.anyio
async def test_claim_replays_completed_response_for_matching_request() -> None:
    digest = request_hash()
    redis = Mock(spec=Redis)
    redis.set = AsyncMock(return_value=False)
    redis.get = AsyncMock(
        return_value=json.dumps(
            {
                "state": "completed",
                "request_hash": digest,
                "response": '{"value":"same"}',
            }
        )
    )

    claim = await make_store(redis).claim(
        scope_id=uuid4(),
        operation="chat.completions.create",
        key="same-key",
        request_hash=digest,
    )

    assert claim.replayed_response == '{"value":"same"}'


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("record", "expected_error"),
    [
        (
            {"state": "processing", "request_hash": "same"},
            IdempotencyInProgressError,
        ),
        (
            {"state": "completed", "request_hash": "different", "response": "{}"},
            IdempotencyConflictError,
        ),
        ({"state": "unknown", "request_hash": "same"}, IdempotencyUnavailableError),
    ],
)
async def test_claim_fails_closed_for_unsafe_existing_state(
    record: dict[str, str], expected_error: type[Exception]
) -> None:
    redis = Mock(spec=Redis)
    redis.set = AsyncMock(return_value=False)
    redis.get = AsyncMock(return_value=json.dumps(record))

    with pytest.raises(expected_error):
        await make_store(redis).claim(
            scope_id=uuid4(),
            operation="chat.completions.create",
            key="same-key",
            request_hash="same",
        )


@pytest.mark.anyio
async def test_complete_persists_typed_response_with_expiry() -> None:
    redis = Mock(spec=Redis)
    redis.get = AsyncMock(return_value=None)
    redis.set = AsyncMock(return_value=True)
    store = make_store(redis)

    await store.complete(
        scope_id=uuid4(),
        operation="chat.completions.create",
        key="same-key",
        request_hash="request-hash",
        response=ExampleResponse(value="saved"),
    )

    stored = json.loads(redis.set.await_args.args[1])
    assert stored == {
        "request_hash": "request-hash",
        "response": '{"value":"saved"}',
        "state": "completed",
    }
    assert redis.set.await_args.kwargs == {"ex": 3600}


def test_chat_endpoint_replays_completed_idempotent_response(client: TestClient) -> None:
    store = SimpleNamespace(claim=AsyncMock(return_value=IdempotencyClaim()), complete=AsyncMock())
    app.dependency_overrides[get_idempotency_store] = lambda: store
    payload = {"messages": [{"role": "user", "content": "Hello"}]}
    try:
        first = client.post(
            "/v1/chat/completions",
            headers={"Idempotency-Key": "retry-1"},
            json=payload,
        )
        assert first.status_code == 200
        assert first.headers["idempotency-replayed"] == "false"
        saved_response = cast(AsyncMock, store.complete).await_args.kwargs["response"]
        cast(AsyncMock, store.claim).return_value = IdempotencyClaim(
            replayed_response=saved_response.model_dump_json()
        )

        second = client.post(
            "/v1/chat/completions",
            headers={
                "Idempotency-Key": "retry-1",
                "X-Request-ID": "31f132f3-92f0-4df6-a84c-8fb01c6bc3ca",
            },
            json=payload,
        )
    finally:
        app.dependency_overrides.pop(get_idempotency_store, None)

    assert second.status_code == 200
    assert second.headers["idempotency-replayed"] == "true"
    assert second.json()["gateway"]["request_id"] == "31f132f3-92f0-4df6-a84c-8fb01c6bc3ca"
    assert second.json()["choices"] == first.json()["choices"]
    assert cast(AsyncMock, store.complete).await_count == 1


@pytest.mark.parametrize(
    ("error", "status_code", "code"),
    [
        (IdempotencyConflictError(), 409, "idempotency_key_conflict"),
        (IdempotencyInProgressError(), 409, "idempotency_request_in_progress"),
        (IdempotencyUnavailableError(), 503, "idempotency_unavailable"),
    ],
)
def test_chat_endpoint_maps_idempotency_failures(
    client: TestClient,
    error: Exception,
    status_code: int,
    code: str,
) -> None:
    store = SimpleNamespace(claim=AsyncMock(side_effect=error), complete=AsyncMock())
    app.dependency_overrides[get_idempotency_store] = lambda: store
    try:
        response = client.post(
            "/v1/chat/completions",
            headers={"Idempotency-Key": "retry-1"},
            json={"messages": [{"role": "user", "content": "Hello"}]},
        )
    finally:
        app.dependency_overrides.pop(get_idempotency_store, None)

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    cast(AsyncMock, store.complete).assert_not_awaited()


def test_chat_endpoint_rejects_malformed_idempotency_key(client: TestClient) -> None:
    response = client.post(
        "/v1/chat/completions",
        headers={"Idempotency-Key": "contains spaces"},
        json={"messages": [{"role": "user", "content": "Hello"}]},
    )

    assert response.status_code == 422
    assert response.json()["error"]["param"] == "header.Idempotency-Key"
