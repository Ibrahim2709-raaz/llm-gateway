"""Public InferDispatch Python SDK namespace.

The legacy ``llm_gateway`` namespace remains available for compatibility.
"""

from llm_gateway import (
    AsyncGatewayClient,
    ChatCompletion,
    ChatCompletionChunk,
    ChatCompletionRequest,
    GatewayClient,
    GatewayError,
)

__all__ = [
    "AsyncGatewayClient",
    "ChatCompletion",
    "ChatCompletionChunk",
    "ChatCompletionRequest",
    "GatewayClient",
    "GatewayError",
]
