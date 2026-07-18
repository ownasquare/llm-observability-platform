# Operations

This guide covers native development and the production-shaped local Compose stack. It does not
claim hosted-production readiness.

## Local Compose stack

Prerequisites: Docker with Compose support.

```bash
make demo
```

Startup order is health-gated:

1. TimescaleDB becomes ready.
2. The one-shot `migrate` service applies Alembic migrations.
3. The one-shot `seed` service loads deterministic demo state.
4. FastAPI starts and passes database readiness.
5. Streamlit and the alert worker start; the worker also waits for Mailpit.

Published loopback endpoints:

| Service | Address |
| --- | --- |
| Dashboard | `http://127.0.0.1:8511` |
| API and development docs | `http://127.0.0.1:8011` and `/docs` |
| Mailpit | `http://127.0.0.1:8025` |
| TimescaleDB | `127.0.0.1:5433` |

Inspect and stop without deleting the database volume:

```bash
make compose-ps
make compose-logs
make compose-down
```

The shared application image runs as UID/GID 10001. Each process drops Linux capabilities, sets
`no-new-privileges`, uses a read-only root filesystem, and receives a bounded `/tmp` tmpfs.
Database state persists in the named `traceledger_db` volume. Mailpit is intentionally ephemeral.

Compose defaults include known local-only database/admin values. They are acceptable only because
published ports bind to loopback. Replace `TRACELEDGER_DB_PASSWORD` and `TRACELEDGER_ADMIN_TOKEN`
before any shared adaptation.

## Native development

```bash
cp .env.example .env
uv sync --all-groups --frozen
uv run alembic upgrade head
uv run traceledger seed-demo
```

Run each process separately:

```bash
uv run python scripts/start_api.py
uv run python scripts/start_worker.py
uv run python scripts/start_dashboard.py
```

Native defaults use SQLite at `.data/traceledger.db`. This path is useful for a local walkthrough
and deterministic tests, but does not exercise the Timescale extension, PostgreSQL advisory locks,
or PostgreSQL concurrency. Application startup never creates or stamps schema state; run Alembic
before starting the API or seeding data.

## CLI

```text
traceledger init        initialize local state
traceledger migrate     apply Alembic migrations
traceledger seed-demo   load deterministic demo data idempotently
traceledger create-key  create and display a project key once
traceledger run-worker  run the alert loop
traceledger doctor      report sanitized configuration and readiness
```

Use `uv run traceledger COMMAND --help` for current arguments. `doctor` and safe configuration
summaries omit credential values.

## Configuration

All settings use the `TRACELEDGER_` prefix.

| Variable | Default | Purpose |
| --- | --- | --- |
| `ENVIRONMENT` | `development` | `development`, `test`, or `production` |
| `DEMO_MODE` | `true` | Enables local demo bootstrap and loopback admin bypass |
| `DATABASE_URL` | SQLite local file | SQLAlchemy database URL |
| `API_HOST` / `API_PORT` | `127.0.0.1` / `8011` | API bind address |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | `127.0.0.1` / `8511` | Dashboard bind address |
| `API_URL` | `http://127.0.0.1:8011` | Dashboard/SDK API location |
| `ADMIN_TOKEN` | unset | Required unless both loopback binding and demo mode are active |
| `CORS_ORIGINS` | local dashboard origins | JSON list of browser origins |
| `TRUSTED_HOSTS` | local/test hosts | JSON list accepted by TrustedHost middleware |
| `INGEST_MAX_BATCH_SIZE` | `500` | Server batch bound |
| `INGEST_MAX_BODY_BYTES` | `2000000` | Content-Length bound |
| `INGEST_MAX_BACKFILL_DAYS` | `90` | Oldest accepted event |
| `INGEST_MAX_FUTURE_SECONDS` | `300` | Future clock-skew allowance |
| `RAW_RETENTION_DAYS` | `90` | Retention intent; see warning below |
| `ANALYTICS_CACHE_SECONDS` | `15` | Read-cache intent |
| `PRICING_CATALOG_PATH` | bundled catalog | Optional verified pricing YAML override |
| `WORKER_INTERVAL_SECONDS` | `60` | Alert evaluation interval |
| `WORKER_DELIVERY_ATTEMPTS` | `3` | Attempts per incident/channel cycle |
| `LOG_LEVEL` / `JSON_LOGS` | `INFO` / `false` | Process logging |

SMTP uses `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, and
`ALERT_EMAIL_TO`. Slack uses `SLACK_WEBHOOK_URL`.

Important: the initial migration does not install an automatic Timescale retention or compression
policy. `RAW_RETENTION_DAYS` is not proof that rows are currently deleted. Install, test, and audit a
policy before relying on automated erasure.

## Health and monitoring

- `/health/live`: API-process response only
- `/health/ready`: executes `SELECT 1`; use for traffic readiness
- `/_stcore/health`: Streamlit health
- `/metrics`: Prometheus request counter and duration histogram

The worker container liveness check confirms its process exists; inspect worker logs and
`last_evaluated_at`/incident activity for functional alert health. Mailpit readiness confirms its
local service, not external email delivery.

Every API response includes `X-Request-ID`. Structured access logs contain request ID, method,
route template, status, and duration, not request bodies or authorization headers.

## Database lifecycle

Apply migrations before starting application processes:

```bash
uv run alembic upgrade head
uv run alembic current
uv run alembic check
```

Back up the database and validate restore procedures before upgrades. A named Docker volume is
persistence, not a backup. Recovery proof requires restoring into a separate disposable database
and verifying migrations, request counts, pricing references, budgets, rules, and incidents.

Do not run a destructive downgrade or remove the Compose volume unless the exact target and backup
state have been reviewed.

## Scaling

- API processes may scale only after connection limits and application transaction behavior are
  measured against PostgreSQL.
- Multiple PostgreSQL workers are safe from simultaneous evaluation through an advisory lock, but
  lock behavior and notification duplication still need deployment-specific testing.
- SQLite should use one API/worker process and local filesystem storage only.
- The bundled views are ordinary views; large datasets need query-plan measurement and may warrant
  reviewed materialization or continuous aggregates.

## Production adaptation checklist

- Disable demo mode.
- Put API/dashboard behind TLS and an identity-aware access layer.
- Replace local defaults with managed secrets and rotate bootstrap credentials.
- Restrict network paths for database, metrics, and Mailpit; do not deploy Mailpit as production
  mail infrastructure.
- Configure backups, restore tests, retention, encryption, monitoring, and incident response.
- Verify every pricing interval against the organization's provider agreement.
- Load test ingestion and common analytics at representative cardinality.
- Exercise external SMTP/Slack using non-sensitive test destinations.
- Run dependency, container, and infrastructure vulnerability scans.

## Proof reporting

Record each layer independently: source checks, native runtime, local Timescale, local browser,
external notification, and hosted deployment. A successful `docker compose config` does not prove
image build; image build does not prove startup; local startup does not prove hosted security or
provider invoice accuracy.
