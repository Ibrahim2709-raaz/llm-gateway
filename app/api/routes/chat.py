import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import AuthenticatedClient, authenticate_api_key
from app.cache.service import RedisResponseCache
from app.core.config import get_settings
from app.core.errors import GatewayError
from app.db.session import get_database_session
from app.governance.service import DatabaseGovernanceResolver, OrganizationProviderResolver
from app.idempotency.service import (
    IdempotencyConflictError,
    IdempotencyInProgressError,
    IdempotencyUnavailableError,
    RedisIdempotencyStore,
    canonical_request_hash,
)
from app.observability.metrics import METRICS
from app.rate_limits.dependencies import enforce_request_rate_limit
from app.rate_limits.service import RateLimitStatus
from app.routing.control_plane import DatabaseRoutingControlResolver
from app.routing.preferences import DatabaseRoutingPreferenceResolver
from app.routing.repository import DatabaseRoutingEvidenceRepository
from app.routing.rollout import IntelligentRoutingRollout
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse
from app.security.secrets import SecretCipher
from app.services.chat import ChatCompletionService
from app.usage.service import DatabaseUsageService

router = APIRouter(prefix="/v1/chat", tags=["Chat"])
logger = structlog.get_logger(__name__)


def get_chat_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_database_session)],
) -> ChatCompletionService:
    settings = get_settings()
    response_cache = (
        RedisResponseCache(
            request.app.state.resources.redis,
            ttl_seconds=settings.response_cache_ttl_seconds,
        )
        if settings.response_cache_enabled
        else None
    )
    return ChatCompletionService(
        request.app.state.resources.providers,
        max_retries=settings.provider_max_retries,
        retry_base_delay_seconds=settings.provider_retry_base_delay_seconds,
        retry_max_delay_seconds=settings.provider_retry_max_delay_seconds,
        response_cache=response_cache,
        usage_tracker=DatabaseUsageService(session),
        metrics=METRICS,
        circuit_breaker=request.app.state.resources.provider_circuit_breaker,
        intelligent_routing_enabled=settings.intelligent_routing_enabled,
        intelligent_routing_shadow_enabled=settings.intelligent_routing_shadow_enabled,
        intelligent_routing_rollout=IntelligentRoutingRollout(
            percentage=settings.intelligent_routing_canary_percent,
            customer_allowlist=settings.intelligent_routing_customer_ids,
        ),
        intelligent_routing_required_policy_version=(
            settings.intelligent_routing_required_policy_version
        ),
        intelligent_routing_required_score_version=(
            settings.intelligent_routing_required_score_version
        ),
        # The repository also stores privacy-safe decision snapshots for the
        # customer portal, even when intelligent routing is disabled.
        evidence_repository=DatabaseRoutingEvidenceRepository(session),
        routing_preference_resolver=DatabaseRoutingPreferenceResolver(session),
        governance_resolver=DatabaseGovernanceResolver(session),
        provider_resolver=OrganizationProviderResolver(
            session,
            SecretCipher.from_settings(settings),
        ),
        routing_control_resolver=DatabaseRoutingControlResolver(session, settings),
    )


def get_idempotency_store(request: Request) -> RedisIdempotencyStore:
    settings = get_settings()
    return RedisIdempotencyStore(
        request.app.state.resources.redis,
        secret=settings.gateway_api_key_pepper.get_secret_value(),
        completed_ttl_seconds=settings.idempotency_ttl_seconds,
        processing_ttl_seconds=settings.idempotency_processing_ttl_seconds,
    )


@router.post(
    "/completions",
    response_model=ChatCompletionResponse,
    operation_id="createChatCompletion",
)
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
    response: Response,
    service: Annotated[ChatCompletionService, Depends(get_chat_service)],
    authenticated_client: Annotated[AuthenticatedClient, Depends(authenticate_api_key)],
    rate_limit: Annotated[RateLimitStatus, Depends(enforce_request_rate_limit)],
    idempotency_store: Annotated[RedisIdempotencyStore, Depends(get_idempotency_store)],
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ] = None,
) -> ChatCompletionResponse | Response:
    response.headers.update(rate_limit.headers())
    if payload.stream and idempotency_key is not None:
        raise GatewayError(
            "Idempotency-Key is not supported for streaming requests.",
            code="idempotency_streaming_unsupported",
            error_type="invalid_request_error",
            status_code=status.HTTP_400_BAD_REQUEST,
            param="Idempotency-Key",
        )

    request_hash: str | None = None
    if idempotency_key is not None:
        request_hash = canonical_request_hash(payload)
        try:
            claim = await idempotency_store.claim(
                scope_id=authenticated_client.client_id,
                operation="chat.completions.create",
                key=idempotency_key,
                request_hash=request_hash,
            )
        except IdempotencyConflictError as exc:
            raise GatewayError(
                "The idempotency key was already used with a different request.",
                code="idempotency_key_conflict",
                error_type="invalid_request_error",
                status_code=status.HTTP_409_CONFLICT,
                param="Idempotency-Key",
            ) from exc
        except IdempotencyInProgressError as exc:
            raise GatewayError(
                "A request with this idempotency key is still processing.",
                code="idempotency_request_in_progress",
                status_code=status.HTTP_409_CONFLICT,
                param="Idempotency-Key",
                headers={"Retry-After": "1"},
            ) from exc
        except IdempotencyUnavailableError as exc:
            raise GatewayError(
                "The gateway cannot safely verify this idempotency key.",
                code="idempotency_unavailable",
                error_type="service_unavailable_error",
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                param="Idempotency-Key",
            ) from exc
        if claim.replayed_response is not None:
            replayed = ChatCompletionResponse.model_validate_json(claim.replayed_response)
            replayed = replayed.model_copy(
                update={
                    "gateway": replayed.gateway.model_copy(
                        update={"request_id": UUID(request.state.request_id)}
                    )
                }
            )
            response.headers["Idempotency-Replayed"] = "true"
            return replayed

    result = await service.create(
        payload,
        UUID(request.state.request_id),
        authenticated_client.client_id,
    )
    if payload.stream:
        return StreamingResponse(
            _stream_chat_response(request, result),
            media_type="text/event-stream",
            headers={
                **rate_limit.headers(),
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
    if idempotency_key is not None and request_hash is not None:
        try:
            await idempotency_store.complete(
                scope_id=authenticated_client.client_id,
                operation="chat.completions.create",
                key=idempotency_key,
                request_hash=request_hash,
                response=result,
            )
        except (IdempotencyConflictError, IdempotencyUnavailableError):
            # The caller already has the successful response. Keep serving it;
            # the processing claim remains a fail-closed retry barrier.
            logger.error(
                "idempotency_completion_store_failed",
                client_id=str(authenticated_client.client_id),
                operation="chat.completions.create",
            )
        response.headers["Idempotency-Replayed"] = "false"
    return result


async def _stream_chat_response(
    request: Request,
    result: ChatCompletionResponse,
) -> AsyncIterator[str]:
    """Emit a settled completion as SSE without leaving usage reservations open."""

    choice = result.choices[0]
    base: dict[str, Any] = {
        "id": result.id,
        "object": "chat.completion.chunk",
        "created": result.created,
        "model": result.model,
    }
    try:
        yield _sse({**base, "choices": [{"index": 0, "delta": {"role": "assistant"}}]})
        if choice.message.content:
            for offset in range(0, len(choice.message.content), 128):
                if await request.is_disconnected():
                    logger.info(
                        "chat_stream_disconnected",
                        request_id=str(result.gateway.request_id),
                    )
                    return
                yield _sse(
                    {
                        **base,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": choice.message.content[offset : offset + 128]},
                            }
                        ],
                    }
                )
                await asyncio.sleep(0)
        if choice.message.tool_calls:
            yield _sse(
                {
                    **base,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    tool_call.model_dump(mode="json")
                                    for tool_call in choice.message.tool_calls
                                ]
                            },
                        }
                    ],
                }
            )
        yield _sse(
            {
                **base,
                "choices": [{"index": 0, "delta": {}, "finish_reason": choice.finish_reason}],
                "usage": result.usage.model_dump(mode="json"),
                "gateway": result.gateway.model_dump(mode="json"),
            }
        )
        yield "data: [DONE]\n\n"
    except asyncio.CancelledError:
        logger.info(
            "chat_stream_cancelled",
            request_id=str(result.gateway.request_id),
        )
        raise


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"
