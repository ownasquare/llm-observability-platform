# TraceLedger Architecture

TraceLedger is a production-telemetry and FinOps application for LLM workloads. It observes model
calls made by another application; it does not proxy those calls, choose models, or retain their raw
prompt and response content.

## System shape

```mermaid
flowchart LR
    APP["Application"] -->|"SDK or HTTPS events"| API["FastAPI"]
    API --> RECEIPTS["Idempotency receipts"]
    API --> SERIES["LLM request telemetry"]
    API --> CONFIG["Projects, pricing, budgets, rules"]
    SERIES --> TS[("PostgreSQL 17 + TimescaleDB")]
    RECEIPTS --> TS
    CONFIG --> TS
    DASH["Streamlit console"] -->|"Management HTTP API"| API
    WORKER["Alert worker"] --> TS
    WORKER --> EMAIL["SMTP"]
    WORKER --> SLACK["Slack webhook"]
```

FastAPI is the sole application data boundary. Streamlit calls the HTTP API and does not open a
database connection. The worker owns scheduled alert evaluation and notification delivery. The
Python SDK stays in the instrumented application and sends metadata-only events.

## Processes

### API

`traceledger.api.app:app` composes settings, database access, authentication, middleware, exception
mapping, and versioned routes. In development it exposes OpenAPI at `/docs`; production disables
Swagger and ReDoc.

The API adds or propagates an `X-Request-ID`, bounds bodies by
`TRACELEDGER_INGEST_MAX_BODY_BYTES`, and publishes request counters and duration histograms at
`/metrics`. Readiness executes a database query; liveness confirms only that the API process can
answer.

### Dashboard

The Streamlit process uses `TRACELEDGER_API_URL` and management authentication. Its Compose service
does not receive the database URL, SMTP configuration, or Slack webhook. Product pages progressively
move from top-line health and spend to request-level technical evidence. The Quality page keeps
application quality and user feedback on their native scales, plots both as bucketed trends, and
uses a bounded request sample for the quality-versus-cost scatter plot. Application quality is the
explicit higher-is-better `task_success`/`application` contract, not a blend of arbitrary evaluator
metrics.

### Alert worker

The worker evaluates enabled rules once per `TRACELEDGER_WORKER_INTERVAL_SECONDS`. PostgreSQL uses a
fixed advisory lock so only one worker performs an evaluation cycle; SQLite uses an in-process lock.
The worker handles SIGTERM/SIGINT and finishes between bounded cycles.

### SDK

The synchronous SDK supports direct delivery and an in-memory bounded queue. It normalizes common
OpenAI-compatible and Anthropic-style usage objects without retaining provider response content.
It retries connection-establishment failures only. A read, write, response, or server-status
ambiguity is not automatically replayed.

## Storage model

Relational tables hold:

- `workspaces`, `projects`, and project-scoped `api_keys`
- Globally unique `ingest_receipts`
- Effective-dated `pricing_rates`
- `budgets`, `alert_rules`, `alert_incidents`, and `alert_deliveries`
- `quality_signals`, `feedback`, and `audit_events`

`llm_requests` is an append-oriented Timescale hypertable partitioned by `started_at` in one-day
chunks. Its primary key includes the time partition and request UUID. A separate regular
`ingest_receipts` table claims each event UUID before the time-series insert; this gives retry
deduplication without depending on a Timescale uniqueness constraint that must include time.

The initial migration creates ordinary `llm_metrics_5m`, `llm_metrics_1h`, and `llm_metrics_1d`
views. They aggregate count, errors, tokens, effective cost, unpriced count, and average latency by
project, provider, model, environment, and feature. They are not materialized continuous
aggregates. The current migration does not install an automatic Timescale retention or compression
policy; operators must not assume `TRACELEDGER_RAW_RETENTION_DAYS` deletes data until a scheduled
policy is explicitly installed and verified.

SQLite is available for native demo and focused tests. It creates equivalent relational tables and
portable views, but it is not a substitute for Timescale concurrency or extension proof.

Persistent schema lifecycle is Alembic-owned for both PostgreSQL and file-backed SQLite. API startup
does not create persistent tables, and `traceledger seed-demo` expects `alembic upgrade head` to have
already run. Direct SQLAlchemy `create_all` is limited to isolated test-mode SQLite application
lifecycles; it must not replace migration history in an operator workflow.

## Analytics query path

Operational reads aggregate in the database rather than loading a telemetry window into Python.
Overview queries summarize both the selected and immediately preceding windows; timeseries,
breakdowns, and dimensions use SQL grouping; and latency percentiles use database window functions
with a portable nearest-rank definition. Feedback and quality are first aggregated per event before
joining so multiple signals cannot multiply request totals.

The time-series path computes the exact number of aligned buckets touched by its half-open window
before querying. It rejects combinations above 10,000 points rather than materializing an unbounded
chart. Breakdown, model-comparison, and dimension reads use top-N SQL queries with independent
limit/count/truncation metadata; grouped P95 work is restricted to returned groups.

The ordinary `llm_metrics_*` views remain migration-installed schema assets, but the current serving
path builds portable SQL against `llm_requests` for both PostgreSQL and SQLite. The quality/cost
request scatter is intentionally bounded to the newest 500 scored requests by default, accepts an
explicit limit up to 1,000, and reports limit, returned count, and truncation in response headers.
This is a responsive operational read model, not proof of million-row production performance.

Only `metric=task_success` and `source=application` enter `quality_score`; both selectors are exposed
in the public filter contract and request-level quality/cost rows. Values use a 0-to-1,
higher-is-better outcome scale. Other stored quality signals remain independently addressable data
and are not treated as commensurate measurements.

## Ingestion lifecycle

1. The caller authenticates with a project key carrying the `ingest` scope.
2. Pydantic rejects unknown fields, naive timestamps, invalid token totals, out-of-range metrics,
   and over-cardinality metadata.
3. The service rejects timestamps outside the configured future or backfill windows.
4. The service claims `event_id` in `ingest_receipts` within a savepoint.
5. A prior event in the same project returns `duplicate`; ownership by another project returns an
   `event_id_conflict` rejection.
6. Pricing is selected for the event timestamp and cost is calculated in integer micro-USD.
7. The request row and normalized quality signals are persisted in the same transaction.
8. The API returns a durable per-item receipt. Replaying the same event does not add spend.

Batch ingestion repeats this process item by item under bounded nested transactions, allowing one
domain-level rejection without discarding accepted siblings.

## Authentication and trust boundaries

- Ingestion uses `Authorization: Bearer tlk_...` and requires `ingest` scope.
- Feedback uses the same header and requires `feedback` scope.
- Management and analytics use `X-Admin-Token` outside loopback demo mode.
- Loopback demo mode permits management access without a token for zero-configuration exploration.
- Configuration fails without an admin token unless both loopback binding and demo mode are active.
- Production configuration fails if demo mode remains enabled.
- API-key plaintext is returned only at creation. Only its digest and display prefix persist.

The admin token is a deliberately small local/shared-mode control, not a complete enterprise
identity system. A hosted multi-user deployment needs TLS, an identity-aware access layer,
authorization appropriate to its users, secret management, and an independent security review.

## Cost read model

Both provider-reported and calculated costs can be retained. Effective cost chooses the
provider-reported value first, then the calculated value. Unknown rates remain null and contribute
to explicit unpriced counts rather than silently becoming free usage. See `cost-methodology.md`.

## Alert state model

Rules persist decision inputs rather than secrets. Evaluation records the observed value,
threshold, sample size, window, group, and a stable reason. A triggered rule opens one incident;
later cycles update it. A non-triggered cycle recovers an active incident. Acknowledgement is an
operator state, while recovery is determined by evaluation.

Current alert windows use scalar/grouped database aggregates for cost, errors, latency, and feedback.
The spend baseline is one grouped query over seven preceding windows, with empty windows zero-filled
before the median is selected. Rule/incident/delivery reads are capped pages with total and truncation
metadata. Disabling a rule is a lifecycle decision: every open or acknowledged incident for that rule
is recovered with rationale `rule_disabled`.

Delivery attempts persist channel, attempt number, status, response classification, and sanitized
error text. SMTP credentials, recipients, and Slack webhook values remain environment-only.

## Deployment and proof boundaries

Compose is a production-shaped local topology, not a production deployment manifest. It pins
TimescaleDB, uses one-shot migration and seed gates, publishes ports on loopback, runs its shared
application image as a non-root user, drops Linux capabilities per process, and mounts each root
filesystem read-only.
Runtime configuration is split by responsibility: migration and seed receive only database settings;
the API receives database and admin settings but no notification credentials; the worker receives
database and notification settings but no admin token; and the dashboard receives only the API URL
and admin token, never database or notification settings.

Evidence must remain separated:

- Source and deterministic tests
- Native SQLite runtime
- Local Timescale container runtime
- Local Playwright browser journeys
- Live SMTP or Slack delivery
- Hosted deployment, TLS, identity, backups, and provider billing reconciliation

Passing an earlier layer does not establish a later one.
