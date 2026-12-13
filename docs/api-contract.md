# API Contract

This document defines the MVP HTTP interface. The machine-readable companion is
[`openapi.yaml`](openapi.yaml).

Regenerate the reference after an API change with
`python scripts/generate_openapi.py`. The test suite compares that exact output
with the checked-in file. Typed clients and examples live in `sdks/python`,
`sdks/typescript`, and the [OpenAI migration guide](openai-migration.md).

## Compatibility policy

The chat endpoint follows the commonly used OpenAI chat-completions shape for
messages, choices, and token usage. Gateway-specific request controls use the
`routing` object, and gateway-specific response details use the `gateway`
object. Clients that ignore unknown response fields can continue using the
standard completion fields.

The endpoint supports text, JSON, JSON Schema, function-tool declarations, and
server-sent event delivery. Streaming uses the same routing, retry, budget, and
usage lifecycle as a normal completion. Provider execution and exact usage
settlement finish before the gateway emits the buffered SSE body, so a client
disconnect cannot strand a reservation or cause a second charge.

## Authentication

Clients send a gateway-issued API key as a bearer token:

```http
Authorization: Bearer gw_live_<43-character-secret>
```

Provider credentials are configured on the gateway and are never supplied by
clients. Gateway traffic and usage endpoints require a gateway API key. The
separate Version 3 portal endpoints use an HTTP-only browser session cookie and
a session-bound CSRF token for mutations. Health checks, registration, login,
email verification, and Prometheus metrics do not require a gateway API key.

An organization invitation is also a one-time bearer credential. New users
submit it to `POST /v1/portal/invitations/accept-new` with a display name and
password. The gateway locks and consumes the invitation, creates a verified
account scoped to the invited organization and role, and returns a browser
session. If that email already has an account, the public flow refuses to alter
it; the user must sign in and use `POST /v1/portal/invitations/accept`, which
requires both the session-bound CSRF token and an exact email match. Portal
links place invitation secrets in the URL fragment so they are not sent in HTTP
request targets or referrer headers.

Email verification and password-reset links follow the same fragment-based
pattern. With `PORTAL_ACTION_TOKEN_DELIVERY=smtp`, the gateway commits the
one-time token before contacting the SMTP server, never returns that token in
the API response, and lets the portal consume `#verify=...`, `#reset=...`, or
`#invitation=...`. A failed registration or invitation delivery is reported as
`503 email_delivery_failed`; the committed registration can recover through
the generic verification-resend endpoint, while an owner can safely replace a
failed invitation. Password-reset and verification-resend responses stay
generic even when delivery fails so they cannot be used to enumerate accounts.
Registration, verification resend, and password-reset request routes also use a
separate per-source Redis rate limit and fail closed when a safe limit decision
cannot be made.

Authenticated organization owners and developers can use the portal playground
without placing a gateway API key in browser storage. `POST
/v1/portal/organizations/{organization_id}/playground/preview` computes the
route and maximum estimated provider cost without calling a provider, consuming
the request rate limit, reserving budget, or recording a shadow decision. `POST
/v1/portal/organizations/{organization_id}/playground/completions` delegates to
the normal chat service and therefore applies the organization's rate limit,
budget, cache, routing preference, retries, fallbacks, usage accounting, and
observability. Both routes require the HTTP-only portal session, its CSRF token,
and membership in the organization named by the path. Billing viewers receive
`403`; cross-organization requests receive the same `404` used by other portal
resources.

Portal owners can create, list, and revoke service accounts at
`/v1/portal/organizations/{organization_id}/service-accounts`. Creation returns
one gateway credential once; the database stores only its HMAC digest and safe
prefix. Revocation locks the account and revokes all attached credentials in
the same transaction. Direct organization API keys support atomic rotation at
`POST /v1/portal/organizations/{organization_id}/api-keys/{api_key_id}/rotate`.
The response returns the replacement once and the previous key becomes invalid
before the transaction commits.

The portal usage response extends the gateway totals with
`budget_alert_threshold_percent`, `budget_utilization_percent`, and
`budget_alert_state`. Alert state is one of `not_configured`, `within_budget`,
`threshold_reached`, or `limit_reached`; it is derived entirely from usage and
budget metadata.

Organization owners manage signed HTTPS callbacks at
`/v1/portal/organizations/{organization_id}/webhooks`. Creation and secret
rotation return a `whsec_` signing secret once; list and delivery APIs never
return its ciphertext or plaintext. Supported event types are
`budget.threshold_reached`, `budget.limit_reached`,
`provider.health_changed`, `evaluation.completed`, `evaluation.failed`, and
`rollout.changed`. Local and non-public IP literals are rejected; production
deployments should also enforce an outbound network allowlist to prevent DNS
rebinding from reaching private services.

Webhook requests contain canonical JSON and the headers
`X-Gateway-Event-Id`, `X-Gateway-Timestamp`, and
`X-Gateway-Signature: v1=<hex-hmac-sha256>`. The signed message is
`<timestamp>.<raw-body>`. Consumers should verify the signature before parsing,
reject timestamps outside a five-minute window, and store event IDs to make
processing replay-safe. The durable dispatcher retries transport failures,
`408`, `429`, and `5xx` responses with bounded exponential backoff; other `4xx`
responses fail permanently. Owners can inspect attempts without seeing event
secrets or customer prompts.

Organization provider credentials and governance policy are managed under
`/v1/portal/organizations/{organization_id}/governance`. Only organization
owners may create, rotate, disable, or test an OpenAI or Anthropic credential.
The plaintext key is accepted only on create or rotate and is never returned;
connection tests return a sanitized `passed` or `failed` result. The policy
controls provider, model, and region allowlists, a minimum quality floor,
metadata retention, and whether routing uses platform credentials, customer
credentials, or prefers customer credentials. Prompt retention cannot be
enabled. Audit history is downloadable from
`/v1/portal/organizations/{organization_id}/audit-events/export.csv`.

`GET /v1/portal/organizations/{organization_id}/billing/preview?period=YYYY-MM`
keeps estimated provider cost, allowance debits, customer charges, credits,
refunds, and provider reconciliation adjustments separate. Successful usage
settlement writes immutable `provider_cost` and `allowance_debit` entries in the
same database transaction. Each entry has a deterministic idempotency key, so a
replayed settlement cannot add a duplicate financial event. No endpoint creates
a customer charge yet; the zero value is intentional until plans and invoicing
rules are approved.

Create a client and its first key after applying database migrations:

```bash
inferdispatch-create-key --client-name example --key-name production
```

The plaintext key is displayed once. The database stores only a visible prefix
and an HMAC-SHA256 digest created with `GATEWAY_API_KEY_PEPPER`. Missing,
malformed, unknown, revoked, and inactive-client keys all receive the same
generic `401 invalid_api_key` response so the endpoint does not reveal account
state.

## Request identity

The gateway assigns every request a UUID. A client may supply `X-Request-ID`
when it already has a valid UUID; otherwise, the gateway generates one.

Every response includes:

```http
X-Request-ID: 0a8b43e4-47f0-4eb7-b5a1-8f56d1dc40d5
```

The same value appears in success metadata, errors, structured logs, and usage
records.

## Request rate limits

The chat endpoint consumes one request from a Redis-backed fixed window for the
authenticated customer. The default policy is 60 requests per 60 seconds and
can be configured with `REQUEST_RATE_LIMIT` and
`REQUEST_RATE_LIMIT_WINDOW_SECONDS`.

Accepted responses include:

```http
X-RateLimit-Limit: 60
X-RateLimit-Remaining: 59
X-RateLimit-Reset: 1790707260
```

`X-RateLimit-Reset` is the Unix timestamp when the current window expires. A
rejected request returns `429 rate_limit_exceeded`, the same three headers, and
`Retry-After` in seconds. Limits are isolated by customer rather than API key,
so rotating or creating another key does not bypass the policy. If Redis cannot
make an atomic decision, the gateway fails closed with
`503 rate_limit_unavailable` to avoid uncontrolled provider spending.

## Create a chat completion

```http
POST /v1/chat/completions
Content-Type: application/json
Authorization: Bearer gw_live_example
Idempotency-Key: chat-request-01
```

### Example request

```json
{
  "model": "auto",
  "messages": [
    {
      "role": "system",
      "content": "Answer clearly and concisely."
    },
    {
      "role": "user",
      "content": "Explain why Redis is useful for rate limiting."
    }
  ],
  "temperature": 0.2,
  "max_tokens": 400,
  "stream": false,
  "response_format": {"type": "text"},
  "routing": {
    "strategy": "balanced",
    "allowed_providers": ["openai", "anthropic", "local"],
    "max_cost_usd": 0.05,
    "disable_cache": false
  }
}
```

### Request rules

- `model` defaults to `auto`. An explicit model must be enabled and permitted
  for the authenticated customer.
- `messages` must contain at least one message and cannot exceed the configured
  request-size limit.
- `temperature` is between `0` and `2`. An adapter may omit it when the selected
  provider/model does not support sampling parameters; the Anthropic adapter
  does this for current Claude models. The OpenAI and local OpenAI-compatible
  adapters forward it.
- `max_tokens` is between `1` and `32768`, subject to the selected model's
  context limit.
- `stream: true` returns `text/event-stream`. Events use the
  `chat.completion.chunk` shape, the final JSON event includes exact `usage` and
  `gateway` metadata, and the stream ends with `data: [DONE]`. The gateway checks
  for disconnects between chunks and stops delivery immediately. Streaming
  requests cannot currently use `Idempotency-Key`; retries should start a new
  stream.
- `response_format` accepts `text`, `json_object`, or `json_schema`. A JSON
  Schema request includes a stable name, schema object, and optional strict and
  description fields.
- `tools` accepts OpenAI-compatible function declarations. `tool_choice` may be
  `none`, `auto`, `required`, or a declared function name. Duplicate functions,
  undeclared named choices, and a required choice without tools are rejected
  before routing.
- `allowed_providers` can only reduce the customer's permitted providers.
- `max_cost_usd` is a hard limit. The router removes candidates whose estimated
  cost exceeds it.
- `disable_cache` bypasses both cache reads and writes.

### Safe retries

Clients may attach an `Idempotency-Key` containing 1 to 200 letters, numbers,
periods, underscores, colons, or hyphens. The key is scoped to the authenticated
customer and this operation. The gateway stores only an HMAC-derived lookup key
and a SHA-256 request fingerprint; raw keys and prompts are not placed in Redis.

The first accepted request returns `Idempotency-Replayed: false`. A completed
retry with the same key and identical canonical request returns the original
completion without another provider call, usage charge, or budget settlement
and includes `Idempotency-Replayed: true`. The replay receives the current
transport request ID so the response body and `X-Request-ID` remain consistent.

Reusing a key with a different request returns `409
idempotency_key_conflict`. A concurrent retry while the first request is still
running returns `409 idempotency_request_in_progress` with `Retry-After`. If
Redis cannot make a safe atomic claim, the request fails before a provider call
with `503 idempotency_unavailable`. Completed records expire after
`IDEMPOTENCY_TTL_SECONDS`; processing claims use the shorter
`IDEMPOTENCY_PROCESSING_TTL_SECONDS` fail-closed window.

Streaming requests reject `Idempotency-Key` with
`400 idempotency_streaming_unsupported`. Usage has already been settled exactly
once before streamed delivery begins, so disconnecting and retrying never leaves
an open budget reservation.

For `model: "auto"`, the gateway classifies the task as `simple`, `medium`, or
`complex`. It removes candidates that violate provider allowlists, task
capability, required structured-output or tool-use support, or the maximum
estimated request cost. These feature requirements are hard filters for both
automatic and explicit models, so an unsupported request fails before an
upstream call. The selected strategy then
optimizes estimated price (`cost`), typical response time (`latency`), model
capability (`quality`), or a complexity-aware weighted score (`balanced`). An
explicit model bypasses ranking but still respects allowlists and cost limits.

OpenAI and Anthropic adapters translate structured-output and function-tool
declarations to their native SDK contracts. OpenAI-compatible local adapters
translate the same fields when the configured model profile declares those
capabilities. Function results use the standard assistant `tool_calls` shape
and `finish_reason: "tool_calls"`; provider-specific identifiers and arguments
are normalized without exposing credentials or internal errors.

### Retries and fallback

Timeouts, upstream rate limits, and temporary availability failures are
retryable. The gateway retries the same provider with capped exponential
backoff, then advances through the remaining ranked candidates. Every fallback
candidate already satisfies the request's provider allowlist, task capability,
and estimated-cost ceiling. Provider request errors are treated as permanent:
they return immediately and are never retried or fallen back.

`gateway.attempts` preserves the execution order and reports only sanitized
outcomes: `success`, `timeout`, `rate_limited`, `unavailable`, `circuit_open`,
or `error`. A `circuit_open` attempt means the provider/model was skipped during
its recovery cooldown, without making an upstream call. If every eligible
attempt times out, the gateway returns `504 provider_timeout`; other exhausted
retryable routes return `502 provider_error`.

### Example response

```json
{
  "id": "chatcmpl_01jexample",
  "object": "chat.completion",
  "created": 1790707200,
  "model": "claude-sonnet-5-5",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "Redis provides fast atomic counters with automatic expiry..."
      },
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "prompt_tokens": 31,
    "completion_tokens": 67,
    "total_tokens": 98
  },
  "gateway": {
    "request_id": "0a8b43e4-47f0-4eb7-b5a1-8f56d1dc40d5",
    "provider": "anthropic",
    "cost_usd": 0.000081,
    "cached": false,
    "routing_strategy": "balanced",
    "task_complexity": "medium",
    "task_category": "reasoning",
    "classification_confidence": 0.86,
    "classifier_version": "task-rules-v1",
    "classification_reasons": [
      "category_reasoning_signal",
      "difficulty_medium_signal"
    ],
    "routing_policy_version": "policy-v2",
    "score_version": "scores-2026-10-28",
    "routing_reasons": ["evaluated_quality"],
    "evaluated_quality": 0.91,
    "estimated_cost_usd": 0.004862,
    "attempts": [
      {
        "provider": "openai",
        "model": "gpt-5.6-terra",
        "outcome": "timeout"
      },
      {
        "provider": "openai",
        "model": "gpt-5.6-terra",
        "outcome": "timeout"
      },
      {
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "outcome": "success"
      }
    ]
  }
}
```

`estimated_cost_usd` is the pre-request upper-bound estimate based on estimated
input tokens and the requested maximum output. `cost_usd` is the actual
provider-reported usage cost. Only sanitized attempt information is returned;
internal exception messages and provider credentials are never exposed.
Classification explanations contain only versioned reason codes and never copy
prompt text into response metadata.

## Usage summary

```http
GET /v1/usage?period=2026-10
Authorization: Bearer gw_live_example
```

Example response:

```json
{
  "period": "2026-10",
  "request_count": 142,
  "prompt_tokens": 120450,
  "completion_tokens": 45320,
  "total_tokens": 165770,
  "cost_usd": 3.8241,
  "budget_usd": 25.0,
  "remaining_budget_usd": 21.1759
}
```

The endpoint only returns usage belonging to the authenticated customer.
`request_count` includes successful provider responses and cache hits. Cached
requests contribute zero tokens and cost, while failed and in-flight requests
are excluded from reported usage. When no monthly budget is configured,
`budget_usd` and `remaining_budget_usd` are `null`.

Before a provider call, the gateway locks the customer's monthly budget row and
durably reserves the highest estimated cost among eligible fallback candidates.
This prevents concurrent requests from independently spending the same
remaining balance. A successful call replaces the reservation with actual
provider-reported tokens and cost; failures release it. Durable records also
snapshot provider, model, latency, and status. Requests that would exceed the
remaining budget receive `402 budget_exceeded` before any provider call.

Operators create or update a monthly limit with:

```bash
inferdispatch-set-budget \
  --client-id <client-uuid> \
  --period 2026-10 \
  --limit-usd 25 \
  --alert-threshold-percent 80
```

## Health and metrics

### Liveness

`GET /health/live` reports whether the process is running. It does not contact
dependencies.

### Readiness

`GET /health/ready` verifies that PostgreSQL and Redis can serve requests.
Readiness returns `503` when either required dependency is unavailable.

### Metrics

`GET /metrics` exposes Prometheus text metrics. It does not include raw customer
IDs, API keys, prompts, or response content.

The gateway publishes these metric families:

- `llm_gateway_requests_total` and `llm_gateway_request_duration_seconds`
- `llm_gateway_provider_attempts_total` and `llm_gateway_fallbacks_total`
- `llm_gateway_cache_requests_total`
- `llm_gateway_rate_limit_decisions_total`
- `llm_gateway_tokens_total` and `llm_gateway_cost_usd_total`

Labels are intentionally limited to operational dimensions such as provider,
model, outcome, token type, and cache/rate-limit result.

## Error format

All API errors use one envelope:

```json
{
  "error": {
    "message": "Request rate limit exceeded.",
    "type": "rate_limit_error",
    "param": null,
    "code": "rate_limit_exceeded",
    "request_id": "0a8b43e4-47f0-4eb7-b5a1-8f56d1dc40d5"
  }
}
```

| Status | Code | Meaning |
|---:|---|---|
| 400 | `invalid_request` | The request is syntactically valid but violates a gateway rule. |
| 401 | `invalid_api_key` | The key is missing, invalid, or revoked. |
| 402 | `budget_exceeded` | The estimated request would exceed the available budget. |
| 403 | `model_not_allowed` | The customer cannot use the requested model or provider. |
| 404 | `model_not_found` | The explicit model is unknown or disabled. |
| 413 | `request_too_large` | The request body exceeds `MAX_REQUEST_BODY_BYTES`. |
| 422 | `validation_error` | A field has the wrong type, range, or shape. |
| 429 | `rate_limit_exceeded` | The customer's request limit is exhausted. |
| 502 | `provider_error` | All attempts ended with non-timeout provider failures. |
| 503 | `no_provider_available` | No healthy candidate satisfies the request policy. |
| 503 | `rate_limit_unavailable` | Redis could not make a safe rate-limit decision. |
| 504 | `provider_timeout` | All eligible provider attempts timed out. |

Rate-limit responses include `Retry-After` in seconds. Internal errors use a
generic client message while retaining diagnostic detail in protected logs.

## Cache behavior

A response is cache-eligible only when policy allows it. The cache identity
includes the customer, messages, explicit model or routing policy, temperature,
token limit, and all output-affecting options.

A cache hit:

- Returns a new gateway request ID.
- Returns a new completion ID and response timestamp.
- Preserves the original model and provider fields.
- Sets `gateway.cached` to `true`.
- Sets `gateway.cost_usd` to `0` and returns an empty attempt list because no
  provider was called for the current request.
- Does not create a paid-provider usage charge.
- Still counts against request-rate limits.

Successful exact-match responses expire after `RESPONSE_CACHE_TTL_SECONDS`
(300 seconds by default). Cache keys are versioned, include the customer UUID,
and contain a SHA-256 digest rather than raw prompts. Provider allowlists are
canonicalized so their order does not create duplicate entries. Setting
`routing.disable_cache` bypasses both reads and writes. Redis cache failures
fail open: the request proceeds through routing and provider execution while a
sanitized warning is logged.

## Processing guarantees

- The gateway performs at most one active provider attempt for a request at a
  time in the MVP.
- Retries and fallbacks never select a provider outside customer permissions.
- Budget and per-request cost checks apply to every fallback candidate.
- A provider call is recorded even when it fails.
- A successful client response is returned only after its usage record is
  durably stored.
- Request bodies are not logged by default.

