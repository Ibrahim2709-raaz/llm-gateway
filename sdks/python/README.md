# InferDispatch Python SDK

```python
from inferdispatch import GatewayClient

with GatewayClient(api_key="gw_live_...", base_url="https://gateway.example.com") as client:
    result = client.chat.completions.create({
        "model": "auto",
        "messages": [{"role": "user", "content": "Summarize this."}],
        "routing": {"strategy": "balanced"},
    })
    print(result["choices"][0])
```

Set `stream: True` and iterate over the returned chunks for SSE delivery. Use an
`idempotency_key` only for non-streaming requests.
