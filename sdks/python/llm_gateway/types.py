from typing import Literal, NotRequired, TypedDict


class ChatMessage(TypedDict):
    role: Literal["system", "user", "assistant", "tool"]
    content: str


class RoutingOptions(TypedDict, total=False):
    strategy: Literal["balanced", "cost", "latency", "quality"]
    allowed_providers: list[str]
    max_cost_usd: float
    disable_cache: bool


class ChatCompletionRequest(TypedDict):
    messages: list[ChatMessage]
    model: NotRequired[str]
    temperature: NotRequired[float]
    max_tokens: NotRequired[int]
    stream: NotRequired[bool]
    routing: NotRequired[RoutingOptions]


class TokenUsage(TypedDict):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class GatewayMetadata(TypedDict, total=False):
    request_id: str
    provider: str
    credential_source: Literal["platform", "customer"]
    cost_usd: float
    cached: bool
    routing_strategy: str
    routing_policy_version: str
    score_version: str


class ChatCompletion(TypedDict):
    id: str
    object: Literal["chat.completion"]
    created: int
    model: str
    choices: list[dict[str, object]]
    usage: TokenUsage
    gateway: GatewayMetadata


class ChatCompletionChunk(TypedDict, total=False):
    id: str
    object: Literal["chat.completion.chunk"]
    created: int
    model: str
    choices: list[dict[str, object]]
    usage: TokenUsage
    gateway: GatewayMetadata
