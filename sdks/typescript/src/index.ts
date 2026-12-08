export * from "./types.js";

import type { ChatCompletion, ChatCompletionChunk, ChatCompletionRequest } from "./types.js";

export class GatewayError extends Error {
  constructor(
    readonly statusCode: number,
    readonly code: string,
    message: string,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "GatewayError";
  }
}

export interface GatewayClientOptions {
  apiKey: string;
  baseUrl?: string;
  fetch?: typeof globalThis.fetch;
}

export interface CreateOptions {
  idempotencyKey?: string;
  signal?: AbortSignal;
}

export class GatewayClient {
  private readonly apiKey: string;
  private readonly baseUrl: string;
  private readonly fetcher: typeof globalThis.fetch;

  readonly chat = {
    completions: {
      create: (request: ChatCompletionRequest, options: CreateOptions = {}) =>
        this.createChatCompletion(request, options),
      stream: (request: ChatCompletionRequest, options: Omit<CreateOptions, "idempotencyKey"> = {}) =>
        this.streamChatCompletion(request, options),
    },
  };

  constructor(options: GatewayClientOptions) {
    this.apiKey = options.apiKey;
    this.baseUrl = (options.baseUrl ?? "http://localhost:8000").replace(/\/$/, "");
    this.fetcher = options.fetch ?? globalThis.fetch;
  }

  private async createChatCompletion(
    request: ChatCompletionRequest,
    options: CreateOptions,
  ): Promise<ChatCompletion> {
    if (request.stream) {
      throw new TypeError("Use chat.completions.stream() for streaming requests.");
    }
    const response = await this.request(request, options);
    await raiseForGatewayError(response);
    return (await response.json()) as ChatCompletion;
  }

  private async *streamChatCompletion(
    request: ChatCompletionRequest,
    options: Omit<CreateOptions, "idempotencyKey">,
  ): AsyncGenerator<ChatCompletionChunk> {
    const response = await this.request({ ...request, stream: true }, options);
    await raiseForGatewayError(response);
    if (!response.body) throw new GatewayError(502, "empty_stream", "The gateway returned no body.");

    const decoder = new TextDecoder();
    let buffer = "";
    for await (const bytes of response.body) {
      buffer += decoder.decode(bytes, { stream: true });
      const events = buffer.split("\n\n");
      buffer = events.pop() ?? "";
      for (const event of events) {
        const line = event.split("\n").find((candidate) => candidate.startsWith("data: "));
        if (!line) continue;
        const data = line.slice(6);
        if (data === "[DONE]") return;
        yield JSON.parse(data) as ChatCompletionChunk;
      }
    }
  }

  private request(request: ChatCompletionRequest, options: CreateOptions): Promise<Response> {
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.apiKey}`,
      "Content-Type": "application/json",
    };
    if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
    return this.fetcher(`${this.baseUrl}/v1/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify(request),
      signal: options.signal ?? null,
    });
  }
}

async function raiseForGatewayError(response: Response): Promise<void> {
  if (response.ok) return;
  let code = "gateway_error";
  let message = "The gateway request failed.";
  try {
    const payload = (await response.json()) as { error?: { code?: string; message?: string } };
    code = payload.error?.code ?? code;
    message = payload.error?.message ?? message;
  } catch {
    // Preserve the sanitized fallback when an intermediary returns non-JSON.
  }
  throw new GatewayError(response.status, code, message, response.headers.get("X-Request-ID") ?? undefined);
}
