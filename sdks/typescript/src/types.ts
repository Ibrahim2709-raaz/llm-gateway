export type ChatRole = "system" | "user" | "assistant" | "tool";
export type RoutingStrategy = "balanced" | "cost" | "latency" | "quality";

export interface ChatMessage {
  role: ChatRole;
  content: string;
}

export interface RoutingOptions {
  strategy?: RoutingStrategy;
  allowed_providers?: string[];
  max_cost_usd?: number;
  disable_cache?: boolean;
}

export interface ChatCompletionRequest {
  model?: string;
  messages: ChatMessage[];
  temperature?: number;
  max_tokens?: number;
  stream?: boolean;
  routing?: RoutingOptions;
  response_format?: Record<string, unknown>;
  tools?: Record<string, unknown>[];
  tool_choice?: string | Record<string, unknown>;
}

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface GatewayMetadata {
  request_id: string;
  provider: string;
  credential_source: "platform" | "customer";
  cost_usd: number;
  cached: boolean;
  routing_strategy: string;
  routing_policy_version: string;
  score_version: string;
  [key: string]: unknown;
}

export interface ChatCompletion {
  id: string;
  object: "chat.completion";
  created: number;
  model: string;
  choices: Record<string, unknown>[];
  usage: TokenUsage;
  gateway: GatewayMetadata;
}

export interface ChatCompletionChunk {
  id: string;
  object: "chat.completion.chunk";
  created: number;
  model: string;
  choices: Record<string, unknown>[];
  usage?: TokenUsage;
  gateway?: GatewayMetadata;
}
