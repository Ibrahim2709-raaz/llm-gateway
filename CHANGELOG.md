# Changelog

## Unreleased

- Adopted the InferDispatch product name, preferred SDK namespaces, CLI names,
  portal and email identity, monitoring labels, and production domain plan while
  preserving legacy CLI, Python-import, metric, database, and repository-link
  compatibility.
- Added typed Python and TypeScript SDKs for normal and SSE chat completions.
- Added an OpenAI chat-client migration guide and reproducible OpenAPI generator.
- Added cancellation-safe SSE delivery, replay-safe idempotency, structured
  outputs, function tools, and signed durable webhooks.
- Added versioned AES-256-GCM secret encryption for product-managed credentials.
- Added organization-owned OpenAI and Anthropic credentials with isolated
  rotation, sanitized connection tests, and credential-source usage attribution.
- Added provider, model, region, and quality governance in both routing engines,
  hard-disabled prompt retention, and tenant-scoped CSV audit exports.
- Added an append-only, replay-safe financial ledger with separate provider-cost
  and allowance entries, provider-statement reconciliation, a billing preview,
  and explicit zero customer charges until commercial rules are implemented.

All notable changes to this project are documented in this file.

## [Unreleased]

### Added

- Milestone 4 contract foundations: OpenAI-compatible JSON/JSON-Schema response
  formats and function-tool declarations, hard capability filtering in both
  baseline and evidence-driven routing, native OpenAI and Anthropic adapter
  translation, and normalized assistant tool-call responses.
- Customer-scoped chat idempotency keys backed by fail-closed Redis claims,
  canonical request fingerprints, conflict and in-progress protection, and
  completed response replay without duplicate provider cost or usage.

- A platform-operator-only model catalog in the portal showing configured
  availability, price estimates, context metadata, capabilities, latency,
  quality, and routing eligibility without exposing provider credentials.
- A two-person provider-pricing review workflow with sourced proposals,
  independent approval or rejection, and immutable audit events; approved
  proposals remain deployment inputs rather than silently changing live costs.
- A privacy-safe platform evaluation console for run history, failure metadata,
  and side-by-side score-version summaries without exposing prompts or outputs.
- A guarded evaluation lifecycle in the operator portal: no-call cost
  preflights, explicit cost ceilings and execution confirmation, immutable
  draft-score publication, active-score comparisons, audited activation, and
  rollback.
- A database-backed routing control plane for pinned shadow and live canary
  releases, stable customer allowlists, attributable change history, policy
  activation and rollback, and emergency baseline control from both portal and
  CLI.
- A consolidated operator summary for routing concentration, classifier mix,
  period-over-period provider-cost drift, evidence freshness, safety alerts,
  and direct Grafana diagnosis.
- Version 3 customer-portal MVP completion: owner-managed service accounts with
  one-time workload credentials and cascading revocation, visible monthly
  budget-threshold alerts, and atomic gateway API-key rotation.
- A customer request playground for organization owners and developers, with a
  no-provider route and cost preview plus governed completions that reuse the
  production rate-limit, budget, cache, routing, fallback, usage, and
  observability pipeline without exposing gateway API keys to the browser.
- Production SMTP delivery for portal verification, password-reset, and
  organization-invitation links, including a non-enumerating verification
  resend flow, direct portal link handling, and separate Redis-backed abuse
  limits for public email-producing routes.
- Versioned task taxonomy, classifier metadata, evaluation datasets, resumable
  evaluation runs, and deterministic scoring.
- Audited activation and rollback for routing policies and model capability
  score sets, with freshness and minimum-sample enforcement.
- Evidence-driven task-aware routing using measured quality, cost, latency,
  reliability, capability requirements, and customer policy.
- Offline replay and non-disruptive shadow mode that never makes a second paid
  provider call.
- Stable customer canary cohorts, internal-customer allowlists, pinned policy
  and score versions, and an immediate `baseline-v1` global rollback switch.
- Versioned routing explanations in API metadata plus Grafana panels for task
  mix, model selection, latency, cost drift, evidence expiry, and cache savings.
- Prometheus routing alerts and an incident, promotion, and rollback runbook.

### Changed

- Package and runtime version advanced to 0.3.0 for the completed Version 3
  customer-portal MVP.
- Package and OpenAPI version advanced to 0.2.0 for the intelligent-routing
  release candidate.
- CI now validates Prometheus rules and enforces at least 90% test coverage for
  the cumulative routing implementation.

### Security

- Production prompts remain excluded from evaluation storage, metrics, and
  routing logs by default.
- Canary customers bypass the baseline response cache until cache keys include
  the active policy and score versions, preventing cross-policy cache reuse.

## [0.1.0] - 2026-10-26

### Added

- OpenAI-compatible chat-completions and monthly usage APIs.
- OpenAI, Anthropic, local OpenAI-compatible, and deterministic mock providers.
- API-key authentication and customer-isolated rate limits, caches, usage, and
  monthly budgets.
- Rule-based automatic routing by cost, latency, quality, or balanced strategy.
- Provider retries, ordered fallback, timeouts, and circuit breakers.
- Token-based provider cost estimation, budget reservation, and actual-cost
  settlement.
- Structured request logging with credential redaction and request IDs.
- Prometheus metrics and a provisioned Grafana operations dashboard.
- PostgreSQL migrations, Redis integration, Docker Compose, and production
  deployment and rollback documentation.
- Unit, integration, container-build, and multi-customer end-to-end CI checks.
- A detailed roadmap for evidence-driven, task-aware intelligent routing.

### Security

- Provider SDK retries are disabled so gateway retry behavior remains bounded
  and observable.
- Production mode supports trusted-host validation, request-body limits,
  defensive response headers, and disabled interactive API documentation.
- API keys, provider credentials, prompts, and response bodies are excluded from
  metrics and structured logs.

[0.1.0]: https://github.com/Ibrahim2709-raaz/llm-gateway/releases/tag/v0.1.0
