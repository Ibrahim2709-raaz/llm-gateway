from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.api.routes import health


def test_liveness(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


def test_readiness_when_dependencies_are_available(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    async def available(*_: object) -> bool:
        return True

    monkeypatch.setattr(health, "database_is_available", available)
    monkeypatch.setattr(health, "redis_is_available", available)

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"postgresql": "ok", "redis": "ok"},
    }


def test_readiness_when_a_dependency_is_unavailable(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    async def database_available(*_: object) -> bool:
        return True

    async def redis_unavailable(*_: object) -> bool:
        return False

    monkeypatch.setattr(health, "database_is_available", database_available)
    monkeypatch.setattr(health, "redis_is_available", redis_unavailable)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"postgresql": "ok", "redis": "unavailable"},
    }


def test_openapi_document_is_available(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.json()["info"]["title"] == "InferDispatch"


@pytest.mark.anyio
async def test_dependency_availability_helpers() -> None:
    connection = AsyncMock()
    connect_cm = MagicMock()
    connect_cm.__aenter__ = AsyncMock(return_value=connection)
    connect_cm.__aexit__ = AsyncMock(return_value=False)
    engine = MagicMock()
    engine.connect.return_value = connect_cm
    assert await health.database_is_available(engine, 1.0) is True

    connection.execute.side_effect = RuntimeError("db down")
    assert await health.database_is_available(engine, 1.0) is False

    redis = MagicMock()
    redis.ping = AsyncMock(return_value=True)
    assert await health.redis_is_available(redis, 1.0) is True

    redis.ping = AsyncMock(side_effect=RuntimeError("redis down"))
    assert await health.redis_is_available(redis, 1.0) is False
