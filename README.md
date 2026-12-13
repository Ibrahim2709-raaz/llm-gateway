# InferDispatch

**Send every task to the right model.** InferDispatch is a governed,
multi-provider AI gateway that routes requests by measured quality, cost,
latency, availability, and customer policy.

[![CI](https://github.com/Ibrahim2709-raaz/llm-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/Ibrahim2709-raaz/llm-gateway/actions/workflows/ci.yml)

The source repository keeps its historical `llm-gateway` URL for stable links.
New product-facing packages and commands use the InferDispatch name; documented
legacy command and metric identifiers remain compatible.

See the [brand and domain guide](docs/branding.md) for naming boundaries and the
domain activation checklist.

## Gateway capabilities

- OpenAI-compatible chat-completions API
- OpenAI, Anthropic, and local-model providers
- API-key authentication and per-client permissions
- Redis-backed rate limiting and response caching
- Automatic retries and provider fallback
- Usage budgets and token-cost tracking
- Structured logs and request tracing
- Prometheus metrics and Grafana dashboards
- Docker-based local development environment

## Stack

- Python and FastAPI
- PostgreSQL
- Redis
- Docker Compose
- Prometheus and Grafana

## Release status

Version 0.1 is the stable gateway baseline. It implements the unified API,
OpenAI, Anthropic, local OpenAI-compatible, and mock providers, API-key
authentication, distributed rate limiting, rule-based routing, retries and
fallback, response caching, usage budgets, cost tracking, Prometheus metrics, a
provisioned Grafana dashboard, production-oriented API hardening, automated CI,
and a full-stack release smoke test.

The reliability layer includes a process-local provider circuit breaker that
stops retrying an unhealthy model, routes immediately to the next candidate
during the cooldown, and permits one half-open recovery probe before restoring
normal traffic. The API also enforces a request-body ceiling, adds defensive
response headers, validates trusted hosts, and disables interactive API
documentation in production.

GitHub Actions validates every pull request and every push to `main` by running
Ruff, mypy, the full coverage-enforced pytest suite, a Docker image build, and a
clean-checkout multi-customer smoke test.

## Version 0.2 release candidate: evidence-driven intelligent routing

Version 0.2 extends the rule-based router into a task-aware,
evaluation-driven model-selection system. The implementation follows the committed
[intelligent model routing roadmap](docs/intelligent-routing-roadmap.md):

1. Define a versioned task taxonomy and routing data model.
2. Classify requests by task category, difficulty, and confidence.
3. Benchmark each model with reproducible category-specific evaluations.
4. Route using measured quality together with cost, latency, and reliability.
5. Validate decisions in shadow mode before gradual production rollout.
6. Explain model selections in API metadata and Grafana dashboards.

Milestones 1 through 8 are implemented on the intelligent-routing release
branch. The remaining release gates require representative non-production
shadow traffic and a monitored customer canary; they cannot be replaced by
synthetic tests. Live routing remains disabled by default until those gates are
reviewed.

On the intelligent-routing development branch, operators can initialize and
inspect the versioned foundation without exposing it through a customer API:

```bash
alembic upgrade head
inferdispatch-routing-foundation seed
inferdispatch-routing-foundation show
# Promote a reviewed draft policy:
inferdispatch-routing-foundation activate candidate-v1 --actor release-bot --reason "gates passed"
# Return to a previously active policy:
inferdispatch-routing-foundation rollback baseline-v1 --actor on-call --reason "rollback"
```

The seed is idempotent. It records the released `baseline-v1` policy and creates
the initial task-taxonomy dataset in draft state; it does not store production
prompts or invent capability scores before evaluations exist.
Policy activation is transactional, permits only one active version, and records
an immutable operator audit event. `show` includes recent activation history.

Milestone Two includes a deterministic classifier inspection command. It reports
the primary task category, difficulty, confidence, matched safe signals, reason
codes, and classifier version without calling an LLM or storing the prompt:

```bash
inferdispatch-classify "Summarize this Python function and list the key points"
inferdispatch-classifier-eval --split heldout
```

The classifier passed the initial labeled validation gate and now supplies task
difficulty to automatic routing plus safe classification metadata in responses.
Explicit-model requests remain exempt from automatic difficulty filtering.
The versioned dataset and thresholds are documented in
[the classifier dataset card](docs/classifier-dataset.md).

The evaluation harness can be demonstrated without paid provider credentials:

```bash
alembic upgrade head
inferdispatch-eval seed-smoke
inferdispatch-eval create --provider mock --model mock-1
inferdispatch-eval run <RUN_ID>
inferdispatch-eval show <RUN_ID>
inferdispatch-eval publish-scores <RUN_ID> --score-version mock-smoke-v1
```

Use `inferdispatch-eval resume <RUN_ID>` after an interrupted run. Each completed
case is committed independently, so resume skips immutable existing results.
Publishing scores is allowed only for a fully completed run with no failed cases;
it creates a draft score version and never activates routing automatically.
After operator review, activate a sufficiently sampled score version with a
bounded freshness window:

```bash
inferdispatch-eval compare-scores --provider openai --model MODEL \
  --score-version VERSION
inferdispatch-eval activate-scores --provider openai --model MODEL \
  --score-version VERSION --actor release-bot --valid-days 30
inferdispatch-eval rollback-scores --provider openai --model MODEL \
  --score-version PREVIOUS_VERSION --actor on-call
```

Evidence-driven routing is guarded by `INTELLIGENT_ROUTING_ENABLED=false` by
default. Enable it only after an active policy references a reviewed active score
version. When enabled, responses report the exact policy, score version,
evaluated quality, and safe routing reason codes used for the decision.
Set `INTELLIGENT_ROUTING_SHADOW_ENABLED=true` first to compare intelligent and
baseline decisions in sanitized logs without changing the provider used or
making a second LLM call. Live and shadow flags are mutually exclusive.

For a controlled live rollout, keep `INTELLIGENT_ROUTING_ENABLED=true` and set
`INTELLIGENT_ROUTING_CANARY_PERCENT` from `0` to `100`. Selection is stable per
customer, so the same customer does not switch cohorts between requests.
`INTELLIGENT_ROUTING_CUSTOMER_ALLOWLIST` accepts comma-separated client UUIDs
for internal or explicitly approved customers regardless of the percentage.
Controlled rollouts must also set `INTELLIGENT_ROUTING_REQUIRED_POLICY_VERSION`
and `INTELLIGENT_ROUTING_REQUIRED_SCORE_VERSION`. The gateway fails closed if
the active database evidence differs from either pin, preventing an evaluation
activation from silently changing an in-progress canary.
Setting the global enabled flag to `false` immediately returns every customer
to `baseline-v1` without changing active evaluation evidence.
Live-canary requests bypass the response cache so a response produced under a
different routing policy cannot cross a rollout boundary. A later cache version
can restore caching by including the policy and score versions in its key.

## Version 0.3: customer-portal MVP

Version 0.3 turns the gateway into a self-service product for an organization.
The responsive portal supports secure registration and recovery, organization
roles and invitations, API-key creation and atomic rotation, workload service
accounts, monthly usage and provider-cost visibility, budget alerts, routing
preferences and explanations, a governed request playground, and immutable
audit history. Browser sessions, API keys, and one-time action links have
separate lifecycles, and every customer resource is tenant-scoped.

This is the completed Version 3 minimum viable product. The administrator
control plane now adds reviewed pricing, guarded evaluations, score and policy
activation, persistent shadow/canary controls, evidence pins, operational
summaries, and an emergency baseline rollback available from both the portal
and CLI. Streaming, typed SDKs, signed webhooks, and bring-your-own-provider
governance are now implemented. Commercial billing and production-scale
deployment remain documented later increments rather than launch claims. See
the [Version 3 roadmap](docs/version-3-roadmap.md) for that boundary.

## Project documentation

- [MVP scope and acceptance criteria](docs/mvp-scope.md)
- [MVP architecture](docs/architecture.md)
- [API contract and examples](docs/api-contract.md)
- [OpenAPI 3.1 specification](docs/openapi.yaml)
- [OpenAI client migration guide](docs/openai-migration.md)
- [Typed Python SDK](sdks/python)
- [Typed TypeScript SDK](sdks/typescript)
- [Production deployment and rollback guide](docs/deployment.md)
- [Intelligent model routing roadmap](docs/intelligent-routing-roadmap.md)
- [Intelligent routing operations and rollback](docs/intelligent-routing-operations.md)
- [Version 3 product platform roadmap](docs/version-3-roadmap.md)
- [Version 3 portal design system](docs/portal-design-system.md)
- [Professor project brief and demo talk track](docs/professor-project-brief.md)

## Run locally

Requirements: Python 3.12 or newer.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

Open:

- API documentation: <http://localhost:8000/docs>
- Customer portal: <http://localhost:8000/portal/>
- Liveness: <http://localhost:8000/health/live>
- Readiness: <http://localhost:8000/health/ready>
- Prometheus metrics: <http://localhost:8000/metrics>

Try the mock completion endpoint:

```bash
inferdispatch-create-key --client-name demo

curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer <the-key-printed-above>" \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Explain an LLM gateway."}]}'
```

Run `alembic upgrade head` before creating a key. The command prints the API
key and customer ID once; save the key securely because the gateway stores only
a visible prefix and an HMAC-SHA256 digest. Set `GATEWAY_API_KEY_PEPPER` to a
stable secret in every environment, and never change it without rotating all
API keys. The development default is rejected when `APP_ENV=production`.

Version 3 also exposes the first portal authentication API under
`/v1/portal/auth`: organization-owner registration, email verification, login,
logout, current-account inspection, and active-organization switching. Browser
sessions use an HTTP-only cookie plus a session-bound `X-CSRF-Token` for every
authenticated mutation. Raw session and action tokens are never stored in the
database.

Organization owners can also list members, issue role-scoped invitations, and
change member roles or status through `/v1/portal/organizations/{id}`. The API
blocks cross-organization access and uses database row locks to ensure that
concurrent updates cannot remove the final active owner. A person without an
account can open the portal invitation link, choose a name and password, and
join the invited organization directly. The invitation verifies the invited
email, is consumed exactly once, and creates an HTTP-only browser session;
an email that already belongs to an account must use the authenticated
acceptance flow instead, preventing the public endpoint from replacing an
existing account.

Owners and developers can create, list, and revoke organization gateway keys
through `/v1/portal/organizations/{id}/api-keys`. A new plaintext key is shown
exactly once; subsequent responses expose only its safe prefix and metadata,
and every creation or revocation produces an organization audit event. Active
keys can also be rotated atomically: the replacement is shown once and the old
credential is revoked in the same transaction.

Organization owners can create and revoke workload service accounts through
`/v1/portal/organizations/{id}/service-accounts`. Each account receives a
separate developer credential shown exactly once. The stored database state
contains only its digest and safe prefix; revoking the account immediately
revokes every attached credential. Service-account credentials cannot create a
browser session or manage the organization.

All organization roles can view monthly request, token, estimated provider-cost,
budget, and remaining-allowance totals at
`/v1/portal/organizations/{id}/usage`. Owners can update monthly budgets through
the adjacent `/budgets/{period}` endpoint; changes are row-locked and audited.
The portal turns the configured threshold into a visible warning and escalates
it when the monthly allowance is exhausted, without inspecting or storing
prompts.

Every non-cached live routing plan now records a privacy-safe decision snapshot.
Owners and developers can inspect recent classifications, selected providers and
models, policy and score versions, candidate counts, and safe reason codes at
`/v1/portal/organizations/{id}/routing/decisions`. Prompts and model responses
are not stored in these snapshots.

Owners and developers can set an organization default of `balanced`, `cost`,
`latency`, or `quality` through the routing preference endpoint. The gateway
applies that default only when a chat request omits `routing.strategy`; an
explicit per-request strategy always takes precedence.

The customer portal includes a governed request playground for owners and
developers. Route preview shows the model, estimated maximum provider cost,
task classification, evidence versions, and safe selection reasons without
calling a provider or reserving budget. Running the request uses the same
customer-isolated rate limit, budget reservation, cache, intelligent router,
retry and fallback path, usage accounting, and observability as the public chat
API. The browser authenticates with its HTTP-only portal session and never
receives an organization gateway key. Results show actual token usage,
estimated provider cost, cache status, route reasons, and provider attempts.
The current playground deliberately remains non-streaming. The public gateway
contract also supports JSON, JSON Schema, and function-tool declarations; the
playground UI will expose those controls with the later streaming work.

Organization owners can review the portal audit feed at
`/v1/portal/organizations/{id}/audit-events`. Audit metadata is filtered by
organization and rejects sensitive fields; PostgreSQL now also blocks every
`UPDATE` or `DELETE` against the audit table so append-only history is enforced
below the application layer. The `/export.csv` route provides a tenant-scoped,
portable export without prompt or credential data.

For local development, `PORTAL_ACTION_TOKEN_DELIVERY=response` returns the
one-time email verification token from registration so the flow can be tested
without an email vendor. Production refuses to start in that mode. For real
delivery, set `PORTAL_ACTION_TOKEN_DELIVERY=smtp`, configure `SMTP_HOST`,
`SMTP_FROM_EMAIL`, optional paired `SMTP_USERNAME` and `SMTP_PASSWORD`, and set
`PORTAL_PUBLIC_BASE_URL` to the public HTTPS gateway origin. `SMTP_SECURITY`
accepts `starttls`, `tls`, or `none`; the default is `starttls` on port 587.
Verification, password-reset, and organization-invitation messages then contain
single-use portal links while API responses omit their raw tokens. Production
requires HTTPS links, rejects incomplete SMTP credentials and unsafe sender
headers, and can still use `disabled` to fail all token-producing flows closed.
Users can request another verification message without revealing whether an
account exists or still needs verification. Public registration, verification
resend, and password-reset requests share a separate per-source Redis limit of
five requests per 15 minutes by default; configure it with
`PORTAL_EMAIL_RATE_LIMIT` and `PORTAL_EMAIL_RATE_LIMIT_WINDOW_SECONDS`.

Each authenticated customer is allowed 60 requests per 60-second window by
default. Configure this with `REQUEST_RATE_LIMIT` and
`REQUEST_RATE_LIMIT_WINDOW_SECONDS`. Successful responses include limit,
remaining, and reset headers; rejected requests return `429` and `Retry-After`.
The gateway fails closed with `503 rate_limit_unavailable` if Redis cannot make
a safe rate-limit decision.

Chat clients can safely retry a request with `Idempotency-Key`. Identical
completed retries reuse the original result without a second provider call,
usage charge, or budget settlement. Conflicting keys and concurrent attempts
fail closed, and raw keys or prompts are never stored in the idempotency index.
Configure completed and processing retention with `IDEMPOTENCY_TTL_SECONDS`
and `IDEMPOTENCY_PROCESSING_TTL_SECONDS`.

Organization owners can create signed HTTPS webhook endpoints at
`/v1/portal/organizations/{id}/webhooks` for budget, provider-health,
evaluation, and rollout events. The signing secret is returned only on creation
or rotation. Each canonical JSON delivery includes a stable event ID,
`X-Gateway-Timestamp`, and `X-Gateway-Signature: v1=<HMAC-SHA256>`. Receivers
should reject timestamps older than five minutes and deduplicate the event ID.
Transient network errors, `408`, `429`, and `5xx` responses retry with bounded
exponential backoff; permanent `4xx` responses fail immediately. Run
`inferdispatch-dispatch-webhooks` from a scheduler or worker to process the durable
outbox. Delivery attempts and status are visible from the endpoint's
`/deliveries` route.

Webhook and bring-your-own-provider secrets use versioned AES-256-GCM
envelope encryption. Production requires `SECRET_ENCRYPTION_KEYS` as a
comma-separated `version:base64-key` key ring and
`SECRET_ENCRYPTION_ACTIVE_VERSION`. Keep old versions configured while records
are rotated; a database backup without the external key ring cannot decrypt
stored secrets.

Organization owners manage OpenAI and Anthropic credentials and routing policy
under `/v1/portal/organizations/{id}/governance`. Stored keys are never returned,
connection tests expose only `passed` or `failed`, and rotation is isolated by
organization and credential ID. Policy can restrict providers, models,
deployment regions, and measured quality, select platform-only,
customer-preferred, or customer-only credentials, and set metadata retention.
Prompt retention remains hard-disabled. Both routing engines enforce the
effective policy; usage labels platform-owned and customer-owned provider calls.

Every settled request also writes separate immutable `provider_cost` and
`allowance_debit` ledger entries with replay-safe idempotency keys. The portal's
Usage & cost page shows provider estimates, allowance consumption, future
customer charges, and provider-statement reconciliation as separate numbers.
Operators can import a statement variance with
`inferdispatch-reconcile-provider`; importing the same provider/reference twice
returns the original entry instead of double-counting it. Customer charging and
payment processing remain deliberately disabled until plans and invoice rules
are implemented.

Retryable provider failures open the provider/model circuit after five
consecutive failures by default. Configure the threshold and cooldown with
`PROVIDER_CIRCUIT_BREAKER_FAILURE_THRESHOLD` and
`PROVIDER_CIRCUIT_BREAKER_RECOVERY_SECONDS`. Requests skipped by an open circuit
appear as `circuit_open` routing attempts and automatically fall back when
another eligible provider is available. Circuit state is process-local, so a
multi-replica deployment isolates failures independently in each replica.

Request bodies are limited to 1 MiB by default; change the ceiling with
`MAX_REQUEST_BODY_BYTES`. Configure `TRUSTED_HOSTS` as a comma-separated list.
Development permits `*`, while production refuses to start with a wildcard or
the development API-key pepper or without an explicit encryption key ring.
Production also disables `/docs`, `/redoc`, and
`/openapi.json`, and adds HSTS alongside no-sniff, frame, referrer, permissions,
and no-store response headers.

The mock provider is deterministic, costs `$0`, and requires no external API
key. It exists to validate the gateway contract without external credentials.

### Enable OpenAI

OpenAI is opt-in so a local checkout never makes a paid request accidentally.
Set these values in `.env`:

```dotenv
OPENAI_ENABLED=true
OPENAI_API_KEY=your-project-api-key
OPENAI_MODEL=gpt-5.6-terra
```

When enabled, `model: "auto"` selects OpenAI before the mock provider. Use
`model: "mock-1"` or `routing.allowed_providers: ["mock"]` to force the free
mock. Provider timeouts and retries are controlled by the gateway; SDK retries
are disabled. Requests use the Responses API with storage disabled. Current
model and pricing defaults follow the
[official OpenAI model documentation](https://developers.openai.com/api/docs/models/gpt-5.6-terra)
and remain configurable through environment variables.

Structured-output and function-tool declarations are translated to the native
Responses API, and returned function calls are normalized to the standard
chat-completions `tool_calls` shape. Legacy incoming `tool` messages are still
sent as clearly labelled user text until the full multi-turn tool transcript
contract lands with the remaining Milestone 4 compatibility work.

### Enable Anthropic

Anthropic is also opt-in. Set these values in `.env`:

```dotenv
ANTHROPIC_ENABLED=true
ANTHROPIC_API_KEY=your-anthropic-api-key
ANTHROPIC_MODEL=claude-sonnet-5-5
```

The default routing profile uses `$2` per million input tokens and `$10` per
million output tokens. All model, pricing, latency, and quality values remain
configurable through environment variables. These defaults follow Anthropic's
[model documentation](https://platform.claude.com/docs/en/models/overview) and
[pricing](https://platform.claude.com/docs/en/about-claude/pricing). The SDK's
retries are disabled so the gateway's retry, circuit-breaker, and fallback
layers remain authoritative.

System messages are combined into Anthropic's top-level system instruction.
Structured-output schemas and function declarations use Anthropic's native
output and tool contracts, while returned tool-use blocks are normalized to
chat-completions `tool_calls`. Legacy incoming tool-result messages remain
clearly labelled user text until the full multi-turn transcript contract lands.
The adapter omits `temperature` because current
Claude models reject non-default sampling parameters; explicit assistant
prefills are rejected as unsupported instead of being silently changed.

### Enable a local model

The `local` provider uses the OpenAI-compatible Chat Completions API supported
by [Ollama](https://docs.ollama.com/api/openai-compatibility) and
[vLLM](https://docs.vllm.ai/en/latest/serving/openai_compatible_server/). For
example, start an Ollama model on the host:

```bash
ollama pull qwen3:8b
ollama serve
```

When running the gateway directly on the host, set:

```dotenv
LOCAL_ENABLED=true
LOCAL_BASE_URL=http://localhost:11434/v1
LOCAL_API_KEY=ollama
LOCAL_MODEL=qwen3:8b
```

When the gateway runs in Docker Compose but Ollama runs on the host, use
`LOCAL_BASE_URL=http://host.docker.internal:11434/v1`. Compose provisions that
host mapping. Ollama requires an API-key value in the OpenAI client but ignores
it for its local server; replace `LOCAL_API_KEY` with the configured credential
when using an authenticated vLLM or other compatible endpoint.

Local token prices default to `$0` because there is no upstream per-token bill.
Set `LOCAL_INPUT_COST_PER_MILLION_USD` and
`LOCAL_OUTPUT_COST_PER_MILLION_USD` if you want routing and budgets to account
for allocated infrastructure cost. Electricity and hardware depreciation are
not estimated automatically.

Context-window values are optional operator metadata configured with
`OPENAI_CONTEXT_WINDOW_TOKENS`, `ANTHROPIC_CONTEXT_WINDOW_TOKENS`, and
`LOCAL_CONTEXT_WINDOW_TOKENS`. When omitted, the admin catalog reports them as
undeclared. This avoids silently relying on model specifications that can
change over time.

Platform operators can manage evaluation evidence from the portal without
database access. A preflight calculates the dataset size and maximum configured
token cost without calling a provider. Creating a pending run pins that estimate
and an approved ceiling; execution is a separate confirmed action and is blocked
if the current estimate has risen above the ceiling. Completed, failure-free
runs can publish immutable draft score versions. The portal compares those
scores with the active baseline before an audited activation or rollback, and
never returns stored prompts or model outputs through the operator APIs.

With `model: "auto"`, the router classifies the request as simple, medium, or
complex, filters enabled OpenAI, Anthropic, and local candidates by provider
allowlist, capability, and `max_cost_usd`, then applies the requested
`balanced`, `cost`, `latency`, or `quality` strategy. The mock adapter is
excluded from automatic selection when a real provider is available, but
remains the deterministic development fallback and can always be selected
explicitly.

Temporary timeouts, provider rate limits, and availability failures are retried
before the gateway advances to the next ranked candidate. Configure retry
behavior with `PROVIDER_MAX_RETRIES`, `PROVIDER_RETRY_BASE_DELAY_SECONDS`, and
`PROVIDER_RETRY_MAX_DELAY_SECONDS`. Permanent request errors are returned
immediately and are never retried or routed to another provider. Successful
responses list every sanitized retry and fallback attempt in order.

Exact-match responses are cached for 300 seconds by default. Configure this
with `RESPONSE_CACHE_ENABLED` and `RESPONSE_CACHE_TTL_SECONDS`, or bypass both
cache reads and writes per request with `routing.disable_cache: true`. Cache
keys contain a hash of all output-affecting request options and are isolated by
customer. Cache failures do not block provider requests.

Configure a monthly customer budget using the client ID printed by the key
creation command:

```bash
inferdispatch-set-budget \
  --client-id <client-uuid> \
  --period 2026-10 \
  --limit-usd 25
```

The gateway atomically reserves the highest eligible estimated request cost
before making a provider call. Successful requests settle that reservation to
actual usage; failed requests release it. View the authenticated customer's
monthly totals with `GET /v1/usage?period=2026-10`. Customers without a budget
remain unlimited, and their `budget_usd` and `remaining_budget_usd` values are
`null`.

Run quality checks:

```bash
ruff check .
mypy app
pytest --cov=app
```

Platform operators can inspect and change the effective intelligent-routing
rollout without editing environment variables. Shadow and live modes require
explicit policy and score pins. The emergency command is intentionally kept
outside the web application so incident rollback remains available if the
portal is unhealthy:

```bash
inferdispatch-routing-foundation rollout-show
inferdispatch-routing-foundation rollout-set \
  --mode live --canary-percent 5 \
  --policy-version policy-v2 --score-version scores-v2 \
  --actor release-operator --reason "validated canary"
inferdispatch-routing-foundation emergency-baseline \
  --actor incident-commander --reason "provider incident"
```

The same checks run automatically in the repository's
[GitHub Actions workflow](.github/workflows/ci.yml), followed by a clean Docker
image build. The workflow has read-only repository permissions and cancels
superseded runs on the same branch.

Alternatively, copy `.env.example` to `.env` and run:

```bash
docker compose up --build
```

The Compose stack starts the gateway, PostgreSQL, Redis, Prometheus, and
Grafana. The gateway waits for both required data services to become healthy,
applies Alembic migrations, and then starts FastAPI. Prometheus is available at
<http://localhost:9090>; the provisioned **InferDispatch Overview** dashboard is
available in Grafana at <http://localhost:3000>. Anonymous access is enabled
for this local development stack only.

The dashboard displays request outcomes, P95 latency, provider errors, fallback
activity, cache hit rate, rate-limit decisions, token throughput, and cost. Its
metrics use bounded provider/model/outcome labels and never include customer
IDs, request IDs, prompts, credentials, or response content.

When intelligent routing shadow mode is enabled, the same dashboard also shows
baseline-versus-intelligent agreement, classifier confidence, task-category
distribution, and the exact policy and score versions being evaluated. When
live intelligent routing is enabled, it shows model selections by task and
strategy. These routing metrics keep bounded operational labels and do not
contain prompts or customer identifiers.

### Run the end-to-end smoke test

With the stack running, create a dedicated test key and pass it to the
dependency-free smoke-test script:

```bash
docker compose exec gateway inferdispatch-create-key --client-name smoke-test
python scripts/e2e_smoke.py --api-key <the-key-printed-above>
```

The script validates health, invalid-key rejection, an authenticated mock-model
completion, response caching, usage persistence, request/rate-limit headers,
and Prometheus metrics. It never invokes a paid provider. GitHub Actions runs
the same flow from a clean checkout with two customers and also verifies that
their caches, rate-limit counters, and monthly budgets remain isolated. CI
starts only the gateway, PostgreSQL, and Redis, then removes the stack and its
volumes.

To run PostgreSQL and Redis only while developing locally:

```bash
docker compose up -d postgres redis
alembic upgrade head
uvicorn app.main:app --reload
```

With the full Compose stack running, create a client key inside the gateway
container:

```bash
docker compose exec gateway inferdispatch-create-key --client-name demo
```

Use the printed client ID to set a budget:

```bash
docker compose exec gateway inferdispatch-set-budget \
  --client-id <client-uuid> --period 2026-10 --limit-usd 25
```

Readiness returns HTTP `200` only when both PostgreSQL and Redis respond; it
returns HTTP `503` with per-dependency status otherwise.

## Development stages

1. Project foundation
2. Unified LLM API
3. Provider integrations
4. Authentication and customer management
5. Rate limiting
6. Intelligent routing
7. Retries and fallback routing
8. Response caching
9. Usage budgets and cost tracking
10. Observability dashboards
11. Security and reliability hardening
12. Deployment and documentation
