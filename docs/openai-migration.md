# Migrating an OpenAI chat client

The gateway intentionally keeps `POST /v1/chat/completions` compatible with the
basic OpenAI chat-completions request shape. For text chat, most applications
only change the base URL and API key. The gateway then adds authentication,
budgets, caching, provider fallback, routing, and usage metadata.

## Python: keep the OpenAI client

Before:

```python
from openai import OpenAI

client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
```

After:

```python
from openai import OpenAI

client = OpenAI(
    api_key=os.environ["LLM_GATEWAY_API_KEY"],
    base_url=os.getenv("LLM_GATEWAY_URL", "http://localhost:8000/v1"),
)

response = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Explain fallback routing."}],
)
```

## TypeScript: keep the OpenAI client

```ts
import OpenAI from "openai";

const client = new OpenAI({
  apiKey: process.env.LLM_GATEWAY_API_KEY,
  baseURL: process.env.LLM_GATEWAY_URL ?? "http://localhost:8000/v1",
});

const response = await client.chat.completions.create({
  model: "auto",
  messages: [{ role: "user", content: "Explain fallback routing." }],
});
```

## Gateway-specific controls

Use the first-party Python or TypeScript SDK when you need typed routing
preferences, gateway cost metadata, idempotency keys, or the final usage event
on an SSE stream. The gateway rejects unsupported OpenAI fields instead of
silently ignoring them. Tool declarations and text, JSON-object, and JSON-Schema
response formats are supported; audio, image, fine-tuning, assistants, and
Responses-API-only fields are not chat compatibility promises.

Streaming requests cannot use an idempotency key. Non-streaming retries may set
`Idempotency-Key` and safely receive the stored completion without another
provider call or usage charge.
