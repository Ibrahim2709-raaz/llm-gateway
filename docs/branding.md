# InferDispatch brand and domain guide

## Product identity

- **Name:** InferDispatch
- **Tagline:** Send every task to the right model.
- **Primary domain:** `inferdispatch.com`
- **Optional redirect:** `inferdispatch.ai`
- **API hostname:** `api.inferdispatch.com`
- **Private operations hostname:** `ops.inferdispatch.com`

The name describes the product's central job: dispatching each inference request
to the best eligible model under quality, cost, latency, availability, and
governance constraints.

## Naming boundaries

Product-facing UI, email, documentation, distribution metadata, SDK examples,
container images, and new CLI commands use InferDispatch. Existing
`llm-gateway-*` CLI names, the `llm_gateway` Python import, Prometheus metric
names, database identifiers, and the historical GitHub URL remain compatibility
interfaces until a separately announced breaking release.

The Python SDK exposes `inferdispatch` as its preferred namespace and keeps
`llm_gateway` as an alias. New TypeScript installations use
`@inferdispatch/sdk`.

## Preliminary conflict check

On December 8, 2026, exact-name web searches and exact-name searches scoped to
Canadian, United States, and European trademark sources returned no obvious
InferDispatch match. Public RDAP queries returned no registration record for
`inferdispatch.com` or `inferdispatch.ai` at that time.

This is preliminary product research, not legal advice or a legal trademark
clearance. Availability can change at any moment and is not secured until a
registrar completes the purchase. A qualified trademark professional should
review the name before significant marketing spend.

## Domain activation checklist

1. Purchase `inferdispatch.com` through the owner's registrar account with
   auto-renewal, registrar lock, and multi-factor authentication enabled.
2. Optionally purchase `inferdispatch.ai` and redirect it to the `.com` domain.
3. Point the root and `api` records to the deployment only after the host has a
   firewall, backups, secrets, and a tested rollback path.
4. Issue TLS certificates and redirect all HTTP traffic to HTTPS.
5. Keep `ops.inferdispatch.com` private or behind identity-aware access; never
   expose anonymous production Grafana.
6. Configure SPF, DKIM, and DMARC before sending account email from the domain.
7. Set `TRUSTED_HOSTS`, `PORTAL_PUBLIC_BASE_URL`, `GRAFANA_PUBLIC_URL`, and the
   SMTP sender to the production hostnames.
8. Run the full smoke test and verify email, Stripe webhook, API, portal, and
   monitoring callbacks before announcing the domain.
