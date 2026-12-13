import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError


class IdempotencyConflictError(Exception):
    """The same key was reused with a different logical request."""


class IdempotencyInProgressError(Exception):
    """The first request still owns the key and has not produced a response."""


class IdempotencyUnavailableError(Exception):
    """The gateway cannot safely decide whether this request is a replay."""


@dataclass(frozen=True, slots=True)
class IdempotencyClaim:
    replayed_response: str | None = None

    @property
    def replayed(self) -> bool:
        return self.replayed_response is not None


def canonical_request_hash(payload: BaseModel) -> str:
    canonical = json.dumps(
        payload.model_dump(mode="json", by_alias=True, exclude_none=False),
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class RedisIdempotencyStore:
    def __init__(
        self,
        redis: Redis,
        *,
        secret: str,
        completed_ttl_seconds: int,
        processing_ttl_seconds: int,
    ) -> None:
        self.redis = redis
        self.secret = secret.encode("utf-8")
        self.completed_ttl_seconds = completed_ttl_seconds
        self.processing_ttl_seconds = processing_ttl_seconds

    async def claim(
        self,
        *,
        scope_id: UUID,
        operation: str,
        key: str,
        request_hash: str,
    ) -> IdempotencyClaim:
        storage_key = self._storage_key(scope_id, operation, key)
        processing_record = self._encode(
            {
                "state": "processing",
                "request_hash": request_hash,
            }
        )
        try:
            claimed = await self.redis.set(
                storage_key,
                processing_record,
                ex=self.processing_ttl_seconds,
                nx=True,
            )
            if claimed:
                return IdempotencyClaim()
            existing = await self.redis.get(storage_key)
        except (RedisError, ConnectionError, TimeoutError) as exc:
            raise IdempotencyUnavailableError from exc
        if existing is None:
            raise IdempotencyUnavailableError
        record = self._decode(existing)
        if record.get("request_hash") != request_hash:
            raise IdempotencyConflictError
        if record.get("state") == "processing":
            raise IdempotencyInProgressError
        response = record.get("response")
        if record.get("state") != "completed" or not isinstance(response, str):
            raise IdempotencyUnavailableError
        return IdempotencyClaim(replayed_response=response)

    async def complete(
        self,
        *,
        scope_id: UUID,
        operation: str,
        key: str,
        request_hash: str,
        response: BaseModel,
    ) -> None:
        storage_key = self._storage_key(scope_id, operation, key)
        try:
            existing = await self.redis.get(storage_key)
            if existing is not None:
                record = self._decode(existing)
                if record.get("request_hash") != request_hash:
                    raise IdempotencyConflictError
            completed_record = self._encode(
                {
                    "state": "completed",
                    "request_hash": request_hash,
                    "response": response.model_dump_json(by_alias=True),
                }
            )
            await self.redis.set(
                storage_key,
                completed_record,
                ex=self.completed_ttl_seconds,
            )
        except IdempotencyConflictError:
            raise
        except (RedisError, ConnectionError, TimeoutError) as exc:
            raise IdempotencyUnavailableError from exc

    def _storage_key(self, scope_id: UUID, operation: str, key: str) -> str:
        material = f"{scope_id}:{operation}:{key}".encode()
        digest = hmac.new(self.secret, material, hashlib.sha256).hexdigest()
        return f"idempotency:v1:{digest}"

    @staticmethod
    def _encode(value: dict[str, Any]) -> str:
        return json.dumps(value, separators=(",", ":"), sort_keys=True)

    @staticmethod
    def _decode(value: str) -> dict[str, Any]:
        try:
            decoded = json.loads(value)
        except (TypeError, json.JSONDecodeError) as exc:
            raise IdempotencyUnavailableError from exc
        if not isinstance(decoded, dict):
            raise IdempotencyUnavailableError
        return decoded
