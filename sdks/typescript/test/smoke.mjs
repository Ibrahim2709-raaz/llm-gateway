import assert from "node:assert/strict";
import { GatewayClient, GatewayError } from "../dist/index.js";

const completion = {
  id: "chatcmpl_test",
  object: "chat.completion",
  created: 1,
  model: "mock-1",
  choices: [],
  usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
  gateway: {
    request_id: "00000000-0000-0000-0000-000000000001",
    provider: "mock",
    cost_usd: 0,
    cached: false,
    routing_strategy: "balanced",
    routing_policy_version: "baseline-v1",
    score_version: "static-model-profiles-v1",
  },
};

let observed;
const client = new GatewayClient({
  apiKey: "gw_live_test",
  baseUrl: "https://gateway.test/",
  fetch: async (url, init) => {
    observed = { url, init };
    return Response.json(completion);
  },
});
const result = await client.chat.completions.create(
  { messages: [{ role: "user", content: "Hello" }] },
  { idempotencyKey: "request-1" },
);
assert.equal(result.model, "mock-1");
assert.equal(observed.url, "https://gateway.test/v1/chat/completions");
assert.equal(observed.init.headers["Idempotency-Key"], "request-1");

const encoder = new TextEncoder();
const streamClient = new GatewayClient({
  apiKey: "gw_live_test",
  fetch: async () =>
    new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(
            encoder.encode(
              `data: ${JSON.stringify({ ...completion, object: "chat.completion.chunk" })}\n\ndata: [DONE]\n\n`,
            ),
          );
          controller.close();
        },
      }),
    ),
});
const chunks = [];
for await (const chunk of streamClient.chat.completions.stream({
  messages: [{ role: "user", content: "Hello" }],
})) {
  chunks.push(chunk);
}
assert.equal(chunks.length, 1);

const errorClient = new GatewayClient({
  apiKey: "gw_live_test",
  fetch: async () =>
    Response.json(
      { error: { code: "rate_limit_exceeded", message: "Slow down." } },
      { status: 429, headers: { "X-Request-ID": "request-id" } },
    ),
});
await assert.rejects(
  () => errorClient.chat.completions.create({ messages: [{ role: "user", content: "Hi" }] }),
  (error) =>
    error instanceof GatewayError &&
    error.code === "rate_limit_exceeded" &&
    error.requestId === "request-id",
);
