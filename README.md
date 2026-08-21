# Usage Metering & Billing Engine

A backend billing engine built with FastAPI: meters usage, enforces plan
quotas, calculates AI-token cost with real-world pricing rules, syncs
subscription state from Stripe via verified idempotent webhooks, and runs
a scheduled background job for usage-threshold alerts — all behind
per-tenant API-key authorization.

Built for the FlyRank Internship Backend Track capstone. See
`Capstone_-_Usage_Metering___Billing_Engine.pdf` for the full brief this
project is built against.

## Architecture

```
Client ─► Bearer <tenant api_key> ─► Billable API request (POST /ingest or /generate)
  │
  ├─ 0. auth: api_key must belong to a tenant, tenant_id in body must match it (else 401/403)
  │
  ├─ 1. idempotency check ─► duplicate key? → return the ORIGINAL result,
  │                                            no new row, no new charge
  │       (race-safe: a concurrent duplicate insert is caught and
  │        resolved to the winner's row instead of crashing — see
  │        MeterService.get_or_create_event)
  │
  ├─ 2. QuotaService.enforce_quota ─► current usage + requested > plan limit?
  │        │                             ├─ free plan  → 402 Payment Required
  │        │                             └─ paid plan  → 429 + Retry-After header
  │        └─ within quota → continue
  │
  └─ 3. MeterService.get_or_create_event ─► write usage_events row

GET /usage ──► CostCalculator.calculate_rollup
                 sums usage_events for the tenant, applies pinned
                 token-pricing rules, returns { used, limit, cost_cents }

POST /billing/checkout ──► Stripe Checkout Session (test mode, subscription)

Stripe ─signed webhook─► POST /webhooks/stripe
                            ├─ verify signature (forged → 400, nothing changes)
                            ├─ dedupe by stripe event id (replay → ignored)
                            └─ update tenant.plan_id / Subscription row

Scheduler (cron/etc, off the request path)
   └─► POST /jobs/usage-alerts (admin token) ──► jobs.run_usage_alert_job
          bulk-scans every tenant, alerts at 80%/100% of quota,
          retries transient failures, logs permanent ones to failed_jobs
```

**Layers**: `main.py` (HTTP boundary, auth, Pydantic validation) →
`services.py` (business logic: metering, quotas, cost math, Stripe) /
`jobs.py` (the background job) → `models.py` / `database.py`
(persistence, migrated via Alembic). Swapping SQLite for Postgres, or the
pricing constants, never requires touching the HTTP layer.

## Data model

| Table | Purpose |
|---|---|
| `plans` | Free / Pro, with `api_call_limit`, `ai_token_limit`, `price_cents` |
| `tenants` | One row per customer org; `plan_id` FK, `stripe_customer_id`, `api_key` |
| `subscriptions` | Local mirror of a Stripe subscription — written only from verified webhook events |
| `usage_events` | One row per billable action; unique `idempotency_key`; token breakdown columns for cost math |
| `processed_webhook_events` | Dedup ledger for Stripe webhook event ids |
| `alerts_sent` | Dedup ledger for the usage-alert job (one alert per tenant/bucket/threshold/month) |
| `failed_jobs` | Failure ledger for background jobs that exhausted their retries |

Schema is managed with **Alembic migrations** (`migrations/`), not just
`Base.metadata.create_all()` — see "Schema migrations" below.

## Quick start (zero setup — SQLite)

```bash
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env      # defaults already work out of the box

python seed.py             # creates plans + two demo tenants, PRINTS their API keys
uvicorn main:app --reload  # http://127.0.0.1:8000

pytest test_metering.py -v # 28 tests, all green
```

`seed.py` prints each tenant's API key — copy it into the `Authorization:
Bearer <key>` header for every tenant-scoped request (see "Authorization"
below). `tenant_123` is seeded on **Free** at 995/1000 API calls, so the
quota-boundary demo only needs a few more calls to trip it. `tenant_456`
is seeded on **Pro**.

### Using Postgres instead

```bash
docker compose up -d
# then in .env, uncomment:
# DATABASE_URL=postgresql://postgres:postgrespassword@localhost:5432/metering_db
alembic upgrade head       # or: python seed.py (also creates tables)
```

## Authorization

Every tenant-scoped endpoint requires a Bearer token that is that
tenant's own `api_key` (printed by `seed.py`). A request can only ever
act on the tenant whose key it holds:

- No/invalid key → `401 Unauthorized`
- Valid key, but `tenant_id` in the request body/query doesn't match the
  authenticated tenant → `403 Forbidden`

```bash
curl http://127.0.0.1:8000/usage?tenant_id=tenant_123 \
  -H "Authorization: Bearer sk_tenant_xxxxxxxxxxxx"
```

`POST /webhooks/stripe` is authenticated differently — by the Stripe
signature itself, since the caller is Stripe, not a tenant.
`POST /jobs/usage-alerts` requires `X-Admin-Token` (see `.env`), since
it's an operator/scheduler action, not a tenant action.

## API reference

| Method & path | Auth | What it does |
|---|---|---|
| `POST /ingest` | tenant Bearer key | Record a usage event (`api_call` or `ai_tokens`). Idempotent + race-safe on `idempotency_key`; quota-checked before writing. |
| `POST /generate` | tenant Bearer key | Dummy billable "AI generation" endpoint: input/cached-input/output/reasoning token breakdown → quota check → usage record → `cost_cents`. |
| `GET /usage?tenant_id=` | tenant Bearer key | Rolls up a tenant's usage against plan limits and total cost. |
| `POST /billing/checkout` | tenant Bearer key | Creates a Stripe Checkout Session (test mode, subscription). Requires a real `STRIPE_SECRET_KEY` and network access to `api.stripe.com`. |
| `POST /webhooks/stripe` | Stripe signature | Verifies signature, dedupes by event id, syncs `checkout.session.completed` / `customer.subscription.updated` / `customer.subscription.deleted` to the tenant's plan. |
| `POST /jobs/usage-alerts` | `X-Admin-Token` | Runs the background usage-alert job on demand (see below). |

## Cost math (the tricky part)

Money is stored as **integers only** — never floats. Per-token cost is
computed in "deci-micro-cents" (1/100,000 of a cent) so the cached-input
half-price rate is exact integer math, with the final total rounded up
(`ceil`) to whole cents exactly once, at the end.

- Cached input tokens are billed at **half** the input rate.
- Reasoning tokens are billed at the **output** rate — not a separate
  free category.
- See `CostCalculator` in `services.py` and the pinned tests in
  `test_metering.py` (`test_cost_calculation_*`).

## Idempotency is race-safe, not just find-then-insert

A naive "check if it exists, then insert" has a window: two requests with
the same `idempotency_key` can both pass the check before either commits,
and the loser's `INSERT` would violate the unique constraint and crash
with an unhandled `IntegrityError` (a `500`, and arguably a worse outcome
than a duplicate charge). `MeterService.get_or_create_event` catches that
`IntegrityError`, rolls back, and re-queries — the loser gracefully
returns the winner's row instead of crashing. Covered by
`test_idempotency_race_condition_handled_gracefully`.

## Background job — usage-threshold alerts

The brief's shared requirement #3 ("≥1 background job — slow/bulk work
off the request path, retries + failure alert") is implemented in
`jobs.py`: `run_usage_alert_job` bulk-scans every tenant, and the first
time a tenant crosses 80% or 100% of a quota in a billing period, tries
to deliver an alert (a log line by default — swap `default_notifier` for
a real email/Slack/webhook call in production). Delivery is retried on
transient failure; if it never succeeds, the failure is written to
`failed_jobs` instead of vanishing.

- **Idempotent**: an (tenant, bucket, threshold, month) alert fires at
  most once — tracked in `alerts_sent`.
- **Off the request path**: nothing in the metering/quota/webhook flow
  calls this. It's meant to run on a schedule.
- **Demo/test trigger**: `POST /jobs/usage-alerts` (admin token). In
  production, point cron / APScheduler / Celery beat at
  `jobs.run_usage_alert_job(db)` instead — no scheduler library is wired
  in here, to avoid adding a background-process dependency to a project
  graded on `pip install` + one run command.

## Schema migrations (Alembic)

`models.Base.metadata.create_all()` is still called on startup as a
zero-setup convenience for local dev (it never touches an existing
table). The graded migration path is **Alembic**:

```bash
alembic upgrade head          # apply migrations
alembic revision --autogenerate -m "describe your change"   # after editing models.py
```

`migrations/versions/e2b050d451a0_initial_schema.py` is the initial
schema, generated from `models.py` and verified to apply cleanly
(`alembic upgrade head` → all 7 tables + `alembic_version`) and to have
zero drift against the current models (`alembic check` reports "No new
upgrade operations detected").

## Testing Stripe webhooks locally

Signature verification (`stripe.Webhook.construct_event`) is pure local
HMAC computation — no network call to Stripe required, which is why the
webhook tests run fully offline by signing test payloads themselves. For
a real end-to-end Checkout → webhook flow, use the Stripe CLI against a
real test-mode key:

```bash
stripe listen --forward-to localhost:8000/webhooks/stripe
stripe trigger checkout.session.completed
```

## Limitations / honest notes

- **`/billing/checkout` is not exercised by the automated test suite.**
  Creating a real Checkout Session requires network access to
  `api.stripe.com` and a live Stripe test-mode secret key, which this dev
  environment doesn't have. If you have a real Stripe test key, drop it
  in `.env` and run the `stripe listen`/`stripe trigger` flow above — the
  code path (`StripeService.create_checkout_session`) is fully
  implemented and should work as-is; it just hasn't been exercised
  against Stripe's actual servers from this environment. The webhook side
  (verification, dedup, plan sync) *is* fully tested offline.
- Auth is a single static API key per tenant, not OAuth/JWT/rotation —
  appropriate for this capstone's scope, not a production identity system.
- No invoicing, proration, or overage billing — out of core scope per the
  brief's §7. Usage alerts (stretch goal in §9) *are* implemented as the
  background job above.
- No reconciliation job against Stripe's view (also a stretch goal) —
  only the usage-alert background job exists.
- Quota windows reset on the 1st of the calendar month
  (`start_of_month` in `QuotaService`); no proration for a mid-month plan
  change.
