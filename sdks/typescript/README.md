# InferDispatch TypeScript SDK

```ts
import { GatewayClient } from "@inferdispatch/sdk";

const gateway = new GatewayClient({
  apiKey: process.env.LLM_GATEWAY_API_KEY!,
  baseUrl: "https://gateway.example.com",
});

const result = await gateway.chat.completions.create({
  model: "auto",
  messages: [{ role: "user", content: "Summarize this." }],
  routing: { strategy: "balanced" },
});
console.log(result.choices[0]);
```

Use `gateway.chat.completions.stream()` with `for await` for SSE responses and
pass an `AbortSignal` to cancel delivery. Idempotency keys apply only to
non-streaming requests.
