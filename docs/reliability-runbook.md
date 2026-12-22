# Production Reliability & Operations Runbook

## 1. Service-Level Objectives (SLOs)
- **Gateway Availability**: `99.9%` non-5xx responses over a 30-day rolling window.
- **Gateway Overhead Latency**: `p95 <= 2000ms` (excluding upstream provider inference time).
- **Cost Ledger Accuracy**: `99.99%` of settled usage matched to immutable `financial_ledger_entries`.
- Inspect live SLO & dependency status via `GET /health/slo`.

## 2. Zero-Downtime Database Migrations
1. Run `alembic upgrade head` against PostgreSQL before rolling new application containers.
2. All schema migrations must be backward-compatible (additive columns/tables first; never drop columns still read by active replicas).
3. Verify `GET /health/ready` returns `200 ready` before shifting traffic.

## 3. Backup & Disaster Recovery
- **PostgreSQL**: Daily `pg_dump --format=custom` to encrypted off-host storage; test restore quarterly into a staging instance and run `alembic current` + row-count verification on `financial_ledger_entries`.
- **Redis**: Ephemeral rate-limit and response-cache state; safe to flush/restart without data loss.
- **Provider Outage**: Circuit breakers open automatically on repeated failures, routing traffic to healthy fallback candidates. Emergency baseline rollback: `llm-gateway-routing-foundation rollback baseline-v1 --actor on-call --reason "incident"`.

## 4. Hetzner Production Rollout (`compose.production.yaml`)
1. Copy `.env.production.example` to `.env.production` and populate secrets (`POSTGRES_PASSWORD`, `SECRET_ENCRYPTION_KEY`, `STRIPE_WEBHOOK_SECRET`, etc.).
2. Start stack: `docker compose -f compose.production.yaml --env-file .env.production up -d --build`.
3. Verify Caddy TLS + `/health/live` + `/health/ready` + `/health/slo`.
