# TraceLedger Implementation Plan

**Status:** Implemented and validated on 2026-07-18. The unchecked boxes below preserve the
original test-first execution sequence; current proof is recorded in the completion document and
final handoff rather than retroactively rewriting the plan history.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a production-style LLM observability and FinOps platform that ingests provider-neutral request telemetry and makes cost, latency, reliability, and quality trends actionable.

**Architecture:** FastAPI is the sole system-of-record boundary for ingestion, analytics, projects, pricing, budgets, and alerts. PostgreSQL 17 with TimescaleDB stores append-only request telemetry while regular relational tables hold deduplication, configuration, and alert state; Streamlit consumes only the HTTP API. A bounded alert worker evaluates durable rules and sends privacy-safe notifications through Slack or SMTP, while a bundled Python SDK gives applications a low-friction ingestion path.

**Tech Stack:** Python 3.12; FastAPI; SQLAlchemy 2; Alembic; PostgreSQL 17 + TimescaleDB 2.28; Pydantic; Streamlit; Plotly; Psycopg 3; HTTPX; structlog; Prometheus; pytest; Ruff; mypy; Bandit; pip-audit; Playwright; Docker Compose; uv.

---

## File map

- `src/traceledger/config.py`: typed environment configuration and safe loopback defaults.
- `src/traceledger/db/`: SQLAlchemy engine/session, ORM models, repositories, and migration helpers.
- `alembic/versions/0001_initial_schema.py`: relational schema, Timescale extension, hypertable, indexes, and aggregate views.
- `src/traceledger/domain/`: event, analytics, pricing, budget, and alert contracts.
- `src/traceledger/services/`: pricing, ingestion, analytics, project/key, budget, alert, export, and demo services.
- `src/traceledger/data/pricing_catalog.yaml`: packaged, editable starter pricing catalog.
- `src/traceledger/api/`: FastAPI composition, auth dependencies, error handling, request IDs, and versioned routes.
- `src/traceledger/sdk/`: synchronous client plus context-manager instrumentation helper.
- `src/traceledger/worker/`: advisory-lock alert evaluation and notification delivery loop.
- `src/traceledger/dashboard/`: API client, shared shell/components/theme, and product pages.
- `scripts/`: safe API/dashboard/worker launchers, migration wait, and deterministic demo seeding.
- `tests/`: unit, contract, integration, dashboard, E2E, and optional Timescale suites.
- `docs/`: architecture, API, instrumentation, methodology, security, operations, troubleshooting, completion, and handoff evidence.

## Task 1: Bootstrap the isolated project

**Files:**
- Create: `pyproject.toml`
- Create: `.python-version`
- Create: `.env.example`
- Create: `.gitignore`
- Create: `.dockerignore`
- Create: `.streamlit/config.toml`
- Create: `src/traceledger/__init__.py`
- Create: `src/traceledger/config.py`
- Test: `tests/unit/test_config.py`

- [ ] **Step 1: Write configuration tests**

  Cover default loopback ports `8011` and `8511`, SQLite test URLs, PostgreSQL URLs, secret-safe representations, allowed CORS origins, batch limits, and failure on non-loopback shared mode without an admin token.

- [ ] **Step 2: Run the focused test and verify it fails**

  Run: `uv run pytest tests/unit/test_config.py -q`
  Expected: collection fails because `traceledger.config` does not exist.

- [ ] **Step 3: Implement the package and typed settings**

  Public contract:

  ```python
  class Settings(BaseSettings):
      environment: Literal["development", "test", "production"]
      database_url: str
      api_host: str
      api_port: int
      dashboard_port: int
      admin_token: SecretStr | None
      ingest_max_batch_size: int
      ingest_max_body_bytes: int
      raw_retention_days: int

      @property
      def is_loopback(self) -> bool: ...
  ```

- [ ] **Step 4: Add locked, narrowly ranged dependencies and quality-tool configuration**

  Use Python `>=3.12,<3.13`, FastAPI `>=0.139.2,<0.140`, SQLAlchemy `>=2.0.51,<2.1`, Alembic `>=1.18.5,<1.19`, Psycopg `>=3.3.4,<3.4`, Streamlit `>=1.59.2,<1.60`, and strict Ruff/mypy/pytest settings with branch coverage at least 80%.

- [ ] **Step 5: Lock and verify**

  Run: `uv lock && uv sync --all-groups && uv run pytest tests/unit/test_config.py -q`
  Expected: dependency resolution succeeds and focused tests pass.

## Task 2: Create the relational and Timescale data model

**Files:**
- Create: `alembic.ini`
- Create: `alembic/env.py`
- Create: `alembic/versions/0001_initial_schema.py`
- Create: `src/traceledger/db/base.py`
- Create: `src/traceledger/db/session.py`
- Create: `src/traceledger/db/models.py`
- Create: `src/traceledger/db/types.py`
- Test: `tests/integration/test_database.py`
- Test: `tests/integration/test_timescale.py`

- [ ] **Step 1: Write migration and model tests**

  Assert creation of workspaces, projects, hashed API keys, ingest receipts, request telemetry, quality signals, feedback, pricing, budgets, alert rules/incidents/deliveries, and audit events. For PostgreSQL, assert the extension, hypertable, and `5m`, `1h`, and `1d` analytics views exist.

- [ ] **Step 2: Implement portable ORM models**

  Use integer micro-USD values for money, timezone-aware timestamps, UUID identifiers, JSON metadata/tags, and a regular `ingest_receipts` table for globally unique event IDs. Never place raw API keys or notification secrets in database columns.

- [ ] **Step 3: Hand-author the Timescale migration**

  PostgreSQL path must execute:

  ```sql
  CREATE EXTENSION IF NOT EXISTS timescaledb;
  SELECT create_hypertable(
      'llm_requests', by_range('started_at', INTERVAL '1 day'), if_not_exists => TRUE
  );
  ```

  The hypertable primary key includes `(started_at, id)`. SQLite migrations create equivalent tables and ordinary aggregate views without extension operations. Alembic owns every persistent schema lifecycle; direct metadata creation is reserved for isolated test-mode SQLite setup.

- [ ] **Step 4: Verify SQLite and Timescale separately**

  Run: `uv run pytest tests/integration/test_database.py -q`
  Run after Compose database readiness: `TRACELEDGER_TEST_DATABASE_URL=postgresql+psycopg://... uv run pytest tests/integration/test_timescale.py -q -m timescale`
  Expected: portable tests pass; Timescale extension and hypertable assertions pass against the container.

## Task 3: Implement pricing and cost attribution

**Files:**
- Create: `src/traceledger/domain/pricing.py`
- Create: `src/traceledger/services/pricing.py`
- Create: `src/traceledger/data/pricing_catalog.yaml`
- Test: `tests/unit/test_pricing.py`

- [ ] **Step 1: Write pricing tests**

  Cover effective-dated model selection, input/output/cached/reasoning token classes, micro-USD rounding, unknown models, provider-reported cost preservation, invalid token invariants, and timestamp boundary behavior.

- [ ] **Step 2: Implement deterministic cost calculation**

  Public contract:

  ```python
  @dataclass(frozen=True)
  class CostAttribution:
      calculated_cost_microusd: int | None
      provider_cost_microusd: int | None
      pricing_status: Literal["priced", "unpriced", "provider_reported"]
      pricing_rate_id: UUID | None

  def calculate_cost(usage: TokenUsage, rate: PricingRate | None) -> CostAttribution: ...
  ```

- [ ] **Step 3: Load a versioned starter catalog**

  Include clearly dated example pricing for common OpenAI-, Anthropic-, and Google-style model identifiers, label it as an editable starter catalog rather than invoice truth, and keep unknown pricing visible instead of treating it as zero.

- [ ] **Step 4: Verify focused unit tests**

  Run: `uv run pytest tests/unit/test_pricing.py -q`
  Expected: all monetary boundary tests pass without floating-point arithmetic.

## Task 4: Build authenticated, idempotent ingestion

**Files:**
- Create: `src/traceledger/domain/events.py`
- Create: `src/traceledger/auth/api_keys.py`
- Create: `src/traceledger/services/ingestion.py`
- Create: `src/traceledger/api/dependencies.py`
- Create: `src/traceledger/api/routes/events.py`
- Create: `src/traceledger/api/routes/feedback.py`
- Test: `tests/unit/test_events.py`
- Test: `tests/integration/test_ingestion_api.py`

- [ ] **Step 1: Write validation and API tests**

  Cover single and 500-event batch ingestion, idempotent replay, partial batch receipts, invalid timestamps, negative metrics, inconsistent totals, cardinality bounds, unknown pricing, project-key isolation, revoked keys, and feedback attachment.

- [ ] **Step 2: Implement schema-versioned event contracts**

  `LLMEventCreate` includes `event_id`, `started_at`, optional `ended_at`, provider/model/operation/environment/feature, status/error category, token usage, latency/TTFT, trace identifiers, hashes, quality signals, bounded tags, and optional provider-reported cost. Prompt and response content are absent by design.

- [ ] **Step 3: Implement hashed project API keys and bootstrap flow**

  Generate a `tlk_<prefix>_<secret>` key once, persist only SHA-256 hash and prefix, compare hashes in constant time, update `last_used_at`, and return no secret on list/read endpoints.

- [ ] **Step 4: Implement transactional deduplication and receipts**

  Claim `ingest_receipts.event_id` before inserting the time-series row. Return per-item `accepted`, `duplicate`, or `rejected` status and never double-count spend on replay.

- [ ] **Step 5: Verify the API workflow**

  Run: `uv run pytest tests/unit/test_events.py tests/integration/test_ingestion_api.py -q`
  Expected: all validation, auth, isolation, and deduplication tests pass.

## Task 5: Build management, analytics, and export APIs

**Files:**
- Create: `src/traceledger/services/projects.py`
- Create: `src/traceledger/services/analytics.py`
- Create: `src/traceledger/services/budgets.py`
- Create: `src/traceledger/services/exports.py`
- Create: `src/traceledger/api/routes/projects.py`
- Create: `src/traceledger/api/routes/analytics.py`
- Create: `src/traceledger/api/routes/requests.py`
- Create: `src/traceledger/api/routes/budgets.py`
- Create: `src/traceledger/api/routes/exports.py`
- Test: `tests/integration/test_analytics_api.py`
- Test: `tests/unit/test_forecast.py`

- [ ] **Step 1: Write read-model and forecast tests**

  Assert overview totals/change, daily/weekly series, cost/token/latency/error/feedback trends, model comparison, quality-cost samples, dimensions, paginated request drilldowns, unpriced usage disclosure, CSV injection protection, and deterministic month-end forecast labeling.

- [ ] **Step 2: Implement filter contracts shared by every endpoint**

  Filters include project, environment, provider, model, feature, status, start/end UTC, comparison period, and display bucket. Clamp ranges and page sizes before query construction.

- [ ] **Step 3: Implement analytics and request explorer**

  Aggregate overview windows, timeseries, breakdowns, dimensions, and nearest-rank percentiles in SQL, using window functions for percentile ranks and portable bucket expressions for PostgreSQL and SQLite. Aggregate quality and feedback per event before joining, and bound the quality/cost sample with explicit limit/count/truncation headers. All percentages expose numerator/denominator and all quality summaries expose sample size.

- [ ] **Step 4: Implement safe CSV export**

  Stream bounded pages, prefix spreadsheet formula-leading cells, omit secrets/content, and record an audit event.

- [ ] **Step 5: Verify analytics**

  Run: `uv run pytest tests/integration/test_analytics_api.py tests/unit/test_forecast.py -q`
  Expected: totals reconcile with seeded raw rows and all empty/partial/unpriced cases remain truthful.

## Task 6: Implement durable alerting and notifications

**Files:**
- Create: `src/traceledger/domain/alerts.py`
- Create: `src/traceledger/services/alerts.py`
- Create: `src/traceledger/services/notifications.py`
- Create: `src/traceledger/worker/runner.py`
- Create: `src/traceledger/api/routes/alerts.py`
- Test: `tests/unit/test_alerts.py`
- Test: `tests/integration/test_alert_worker.py`

- [ ] **Step 1: Write alert semantics tests**

  Cover absolute budget, spend spike, error-rate, P95 latency, and quality-drop rules; minimum sample size; same-hour median baseline; cooldown; deduplication; acknowledgement; recovery; advisory-lock exclusion; bounded notification retries; and privacy-safe payloads.

- [ ] **Step 2: Implement deterministic evaluators**

  Every evaluation returns threshold, observed value, sample size, window, group, decision rationale, and status. A spike opens only when both its multiplier and absolute-increase thresholds are exceeded.

- [ ] **Step 3: Implement SMTP and Slack adapters**

  SMTP credentials and Slack webhook URL come only from environment settings. Notification records store channel type, status, timestamps, response classification, and sanitized error text—not secret targets or request content.

- [ ] **Step 4: Implement the worker loop**

  Use a PostgreSQL advisory lock for the evaluation cycle, one database transaction per rule result, bounded exponential backoff for delivery, and graceful SIGTERM handling. SQLite demo mode uses a single-process lock.

- [ ] **Step 5: Verify alert behavior**

  Run: `uv run pytest tests/unit/test_alerts.py tests/integration/test_alert_worker.py -q`
  Expected: duplicate cycles do not create duplicate incidents and recovery is persisted.

## Task 7: Compose the FastAPI application and observability

**Files:**
- Create: `src/traceledger/api/app.py`
- Create: `src/traceledger/api/errors.py`
- Create: `src/traceledger/api/middleware.py`
- Create: `src/traceledger/api/routes/health.py`
- Create: `src/traceledger/api/routes/metrics.py`
- Create: `src/traceledger/container.py`
- Test: `tests/contract/test_api_contract.py`
- Test: `tests/unit/test_observability.py`

- [ ] **Step 1: Write application contract tests**

  Assert versioned route inventory, OpenAPI operation IDs, request IDs, structured redacted logs, CORS/trusted-host policy, body limits, health/live, health/ready, and Prometheus counters/histograms for ingestion and API latency.

- [ ] **Step 2: Implement app composition and exception mapping**

  Construct services once per process, keep domain exceptions out of HTTP modules, return stable error codes, and expose API docs only in non-production mode.

- [ ] **Step 3: Verify contract and smoke tests**

  Run: `uv run pytest tests/contract/test_api_contract.py tests/unit/test_observability.py -q`
  Expected: route and redaction contracts pass.

## Task 8: Ship the provider-neutral Python SDK

**Files:**
- Create: `src/traceledger/sdk/client.py`
- Create: `src/traceledger/sdk/instrumentation.py`
- Create: `src/traceledger/sdk/types.py`
- Create: `examples/basic.py`
- Create: `examples/openai_compatible.py`
- Test: `tests/unit/test_sdk.py`

- [ ] **Step 1: Write SDK tests with a mocked HTTP transport**

  Cover single/batch export, timeouts, bounded retries only before server receipt, context-manager latency capture, exception classification, provider-response usage mapping, disabled mode, queue overflow, flush, and secret-free logs.

- [ ] **Step 2: Implement the client and observation context manager**

  Public usage:

  ```python
  client = TraceLedgerClient(base_url="http://127.0.0.1:8011", api_key="tlk_...")
  with client.observe(provider="openai", model="gpt-4.1-mini", operation="chat") as span:
      response = call_model()
      span.set_usage(input_tokens=120, output_tokens=42)
      span.set_result(status="success")
  ```

  Do not automatically retry a telemetry POST after an ambiguous server response; idempotent caller-provided event IDs make explicit retries safe.

- [ ] **Step 3: Verify the SDK**

  Run: `uv run pytest tests/unit/test_sdk.py -q`
  Expected: all networking, timing, and redaction cases pass without live external calls.

## Task 9: Build the Streamlit operations console

**Files:**
- Create: `src/traceledger/dashboard/app.py`
- Create: `src/traceledger/dashboard/client.py`
- Create: `src/traceledger/dashboard/state.py`
- Create: `src/traceledger/dashboard/theme.py`
- Create: `src/traceledger/dashboard/components.py`
- Create: `src/traceledger/dashboard/pages/get_started.py`
- Create: `src/traceledger/dashboard/pages/overview.py`
- Create: `src/traceledger/dashboard/pages/costs.py`
- Create: `src/traceledger/dashboard/pages/requests.py`
- Create: `src/traceledger/dashboard/pages/performance.py`
- Create: `src/traceledger/dashboard/pages/quality.py`
- Create: `src/traceledger/dashboard/pages/alerts.py`
- Create: `src/traceledger/dashboard/pages/settings.py`
- Test: `tests/dashboard/test_dashboard.py`

- [ ] **Step 1: Write API-client and AppTest journeys**

  Cover persisted global filters, demo onboarding, overview metrics, unpriced usage, request detail, model comparison, no-feedback quality state, alert creation/test, settings, empty/loading/stale/API-error states, and accessible labels.

- [ ] **Step 2: Implement a restrained FinOps work-app shell**

  Use neutral surfaces, one teal accent, plain language, compact tables, status badges, accessible focus states, reduced motion, responsive breakpoints, and no glowing gradients or AI motifs. Keep trace IDs, pricing provenance, and delivery attempts behind `Details` expanders. Show application quality and user feedback as separate bucketed trend lines before the bounded quality-versus-cost scatter plot.

- [ ] **Step 3: Implement resilient HTTP data fetching**

  The dashboard client uses explicit connect/read timeouts, response-status checks, typed errors, short TTL caching for reads, no caching for mutations, and never contains database, provider, SMTP, or Slack secrets.

- [ ] **Step 4: Verify dashboard component behavior**

  Run: `uv run pytest tests/dashboard/test_dashboard.py -q`
  Expected: AppTest journeys pass for populated, empty, and degraded states.

## Task 10: Add deterministic demo data and command-line operations

**Files:**
- Create: `src/traceledger/demo.py`
- Create: `src/traceledger/cli.py`
- Create: `scripts/start_api.py`
- Create: `scripts/start_dashboard.py`
- Create: `scripts/start_worker.py`
- Create: `scripts/wait_for_http.py`
- Test: `tests/unit/test_demo.py`
- Test: `tests/contract/test_cli.py`

- [ ] **Step 1: Write deterministic seed tests**

  Assert 30 days of repeatable telemetry across projects, environments, providers, and models; a visible cost spike; an error incident; mixed feedback; unpriced events; and idempotent reseeding.

- [ ] **Step 2: Implement CLI commands**

  Provide `traceledger init`, `migrate`, `seed-demo`, `create-key`, `run-worker`, and `doctor`. Never print stored hashes or environment secrets; `create-key` prints the newly generated key exactly once.

- [ ] **Step 3: Verify seeded analytics reconcile**

  Run: `uv run pytest tests/unit/test_demo.py tests/contract/test_cli.py -q`
  Expected: seed counts and summary totals are stable across runs.

## Task 11: Containerize the complete local stack

**Files:**
- Create: `Dockerfile`
- Create: `compose.yaml`
- Create: `Makefile`
- Test: `tests/contract/test_compose_contract.py`

- [ ] **Step 1: Write Compose contract tests**

  Require exact Timescale image `timescale/timescaledb:2.28.2-pg17`, one-shot migrations, healthy API, dashboard and worker dependencies, Mailpit SMTP/UI, loopback-only published ports `5433`, `8011`, `8511`, and `8025`, read-only application containers, dropped capabilities, and non-root users.

- [ ] **Step 2: Implement a hardened shared application image and Compose**

Services are `db`, `migrate`, `seed`, `api`, `worker`, `dashboard`, and `mailpit`. The database uses a named volume; app containers use read-only filesystems with `/tmp` tmpfs; health checks gate startup. Split environment access by process: database-only migration/seed, database plus admin API, database plus notification worker, and API plus admin dashboard.

- [ ] **Step 3: Add one-command workflows**

  `make demo` builds and starts the stack, migrates, seeds, and prints the two local URLs. `make check` runs format check, lint, type check, unit/integration/contract/dashboard tests, security scan, and package build.

- [ ] **Step 4: Validate configuration and live containers**

  Run: `docker compose config --quiet`
  Run: `docker compose up --build -d`
  Run: `docker compose ps`
  Expected: database, API, worker, dashboard, and Mailpit are healthy after migration and seed complete successfully.

## Task 12: Add browser E2E, performance, CI, and full documentation

**Files:**
- Create: `tests/e2e/conftest.py`
- Create: `tests/e2e/test_dashboard_journeys.py`
- Create: `tests/performance/test_ingestion_budget.py`
- Create: `.github/workflows/ci.yml`
- Create: `README.md`
- Create: `docs/architecture.md`
- Create: `docs/api.md`
- Create: `docs/instrumentation.md`
- Create: `docs/cost-methodology.md`
- Create: `docs/alerting.md`
- Create: `docs/operations.md`
- Create: `docs/security.md`
- Create: `docs/troubleshooting.md`
- Create: `CONTRIBUTING.md`
- Create: `SECURITY.md`
- Create: `SUPPORT.md`
- Create: `CHANGELOG.md`
- Create: `LICENSE`

- [ ] **Step 1: Implement credential-free Playwright journeys**

  Exercise API readiness, product identity, cost and unpriced truth, the quality trend and quality/cost view, metadata-only request detail, desktop navigation, and mobile overflow. Use Playwright exclusively for E2E and keep external notification proof separate; never add Cypress E2E.

- [ ] **Step 2: Add bounded performance checks**

  Prove a 500-event request remains within configured body/cardinality limits and completes under a documented local target. Keep large-scale million-row profiling as an explicit optional benchmark rather than a normal CI claim.

- [ ] **Step 3: Add CI and project documentation**

  CI provisions PostgreSQL/Timescale, installs the locked environment, runs migrations, all deterministic tests, lint/type/security/package checks, then the Playwright journey suite. Documentation must explain exact API contracts, starter-pricing limitations, privacy defaults, alert semantics, operational commands, and proof boundaries.

- [ ] **Step 4: Run the complete validation matrix**

  Run: `make check`
  Run: `uv build`
  Run: `uv run alembic check`
  Run: `uv run pytest tests/e2e -q -m e2e`
  Expected: deterministic test and audit gates pass; browser screenshots have no blank/error states.

- [ ] **Step 5: Create completion and continuation records**

  Create `docs/llm-observability-platform/2026-07-18-completion.md` with changed surfaces, validation commands, branch/commit state, and separated local/container/browser/hosted proof. Create the required 12-section `.mdc` handoff locally and mirror it to the home-mandated central handoff path before closing the task.

## Self-review

- Spec coverage: FastAPI, Streamlit, PostgreSQL/TimescaleDB, custom logging SDK, spend/token/latency/error/feedback metrics, daily/weekly/model/quality visualizations, and SMTP/Slack alerting are each assigned to an implementation and validation task.
- Product boundary: production observability is explicit; pre-production evaluation, provider proxying, invoice reconciliation, raw prompt/response capture, automatic LLM judging, SCIM, and hosted production deployment are deliberately outside the first release.
- Placeholder scan: the plan contains no TBD, TODO, or deferred implementation stubs. Every in-scope subsystem has concrete files, public contracts, test cases, commands, and expected outcomes.
- Type consistency: money is always integer micro-USD, event identifiers are UUIDs, all persisted times are timezone-aware, unknown cost and absent quality remain nullable rather than zero, and Streamlit depends only on the API.
