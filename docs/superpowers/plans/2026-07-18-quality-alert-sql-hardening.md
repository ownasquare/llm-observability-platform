# Quality and Alert SQL Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make quality aggregates semantically explicit, bound every large analytics/alert read, and evaluate alert windows with database aggregates and persistence-safe contracts.

**Architecture:** Existing `quality_score` fields represent one documented canonical signal only: `metric=task_success` and `source=application`; all other signals remain persisted but do not enter that composite. The API keeps its list body and bounded-result headers, while the dashboard client returns a typed result containing items plus limit/count/truncation metadata. Alert observations use scalar/grouped SQL queries so telemetry rows are not materialized as ORM objects.

**Tech Stack:** Python 3.12, SQLAlchemy 2, FastAPI, httpx, Pydantic 2, Streamlit, pytest, Python Playwright.

---

### Task 1: Canonical quality contract

**Files:**
- Modify: `src/traceledger/services/analytics.py`
- Modify: `src/traceledger/dashboard/pages/quality.py`
- Modify: `docs/architecture.md`
- Modify: `docs/api.md`
- Test: `tests/integration/test_analytics_quality_contract.py`

- [x] Add `CANONICAL_QUALITY_METRIC = "task_success"` and `CANONICAL_QUALITY_SOURCE = "application"` and apply both predicates to per-event quality aggregation and request-detail quality reads.
- [x] Ingest one event with canonical plus unrelated quality signals and one event with only unrelated signals; assert overview, timeseries, breakdown, request detail, and quality/cost include only canonical samples.
- [x] Preserve the fixed `quality_metric=task_success` and `quality_source=application` provenance in the public query/read contract instead of selecting it invisibly.
- [x] Label the UI and documentation as higher-is-better task-success/application quality rather than an arbitrary composite.
- [x] Run `uv run pytest -q tests/integration/test_analytics_quality_contract.py tests/integration/test_analytics_services.py tests/dashboard/test_app.py` and expect all tests to pass.

### Task 2: Bounded quality/cost metadata in the dashboard

**Files:**
- Modify: `src/traceledger/dashboard/client.py`
- Modify: `src/traceledger/dashboard/pages/quality.py`
- Modify: `tests/dashboard/conftest.py`
- Modify: `tests/dashboard/test_client.py`
- Modify: `tests/dashboard/test_app.py`

- [x] Define a typed result with `items`, `limit`, `count`, and `truncated` and parse the endpoint's three `X-TraceLedger-Result-*` headers.
- [x] Reject missing, malformed, inconsistent, or impossible metadata as `invalid_response`; cache the typed result using the existing stale-read behavior.
- [x] Render a visible notice when `truncated` is true, stating that only the newest bounded sample is plotted.
- [x] Test header propagation, malformed metadata rejection, fake-client compatibility, and visible truncation disclosure.
- [x] Run `uv run pytest -q tests/dashboard/test_client.py tests/dashboard/test_app.py` and expect all tests to pass.

### Task 3: SQL alert observation aggregation

**Files:**
- Modify: `src/traceledger/services/alerts.py`
- Modify: `docs/alerting.md`
- Test: `tests/integration/test_alert_sql_aggregation.py`
- Test: `tests/integration/test_alert_worker.py`

- [x] Replace current-window ORM materialization with SQL count/sum/error, nearest-rank latency, and joined feedback aggregates.
- [x] Replace seven baseline row loads with one grouped SQL query over the seven preceding windows, preserving zero-filled windows and median semantics.
- [x] Assert metric values and baseline decisions remain stable and captured SQL never selects full request-row payload fields.
- [x] Run `uv run pytest -q tests/unit/test_alerts.py tests/integration/test_alert_worker.py tests/integration/test_alert_sql_aggregation.py` and expect all tests to pass.

### Task 4: Bounded high-cardinality analytics

**Files:**
- Modify: `src/traceledger/domain/analytics.py`
- Modify: `src/traceledger/services/analytics.py`
- Modify: `src/traceledger/api/routes/analytics.py`
- Modify: `src/traceledger/dashboard/app.py`
- Modify: `src/traceledger/dashboard/pages/overview.py`
- Modify: `src/traceledger/dashboard/pages/costs.py`
- Modify: `src/traceledger/dashboard/pages/performance.py`
- Modify: `src/traceledger/dashboard/pages/quality.py`
- Test: `tests/integration/test_analytics_scalability.py`

- [x] Add required `limit`, returned `count`, and `truncated` metadata to breakdown results and per-dimension metadata to filter-value results.
- [x] Limit breakdown/model-comparison queries to the top request/cost contributors and compute P95 only for returned groups without changing nearest-rank semantics.
- [x] Limit each dimensions list to the most-used values, preserving all active analytics filters, and report independent truncation metadata.
- [x] Add route limits from 1 through 500 with a default of 100 and disclose truncation beside affected dashboard tables/filter options.
- [x] Run `uv run pytest -q tests/integration/test_analytics_scalability.py tests/integration/test_analytics_services.py tests/dashboard` and expect all tests to pass.

### Task 5: Tablet browser contract

**Files:**
- Modify: `tests/e2e/test_dashboard_journeys.py`

- [x] Add an `820x1180` journey that loads the API-connected overview and asserts document/body width stay within the viewport.
- [x] Run `uv run pytest --collect-only -q -m e2e tests/e2e` and expect the tablet journey to collect.
- [ ] Run the five journeys live when ports 8011 and 8511 are healthy. Both ports refused connections during this lane's final check.

### Task 6: Alert validation, lifecycle, delivery, and pagination

**Files:**
- Modify: `src/traceledger/domain/alerts.py`
- Modify: `src/traceledger/services/alerts.py`
- Modify: `src/traceledger/api/routes/alerts.py`
- Modify: `src/traceledger/dashboard/client.py`
- Modify: `src/traceledger/dashboard/pages/alerts.py`
- Test: `tests/unit/test_alerts.py`
- Test: `tests/integration/test_alert_worker.py`
- Test: `tests/integration/test_api_workflow.py`
- Test: `tests/dashboard/test_app.py`

- [x] Enforce finite metric-specific alert thresholds, operator compatibility, unique channels, strict extra-field rejection, and PostgreSQL integer parity for minimum/sample counts.
- [x] Recover every open or acknowledged incident with rationale `rule_disabled` when its rule is disabled.
- [x] Paginate rule, incident, and delivery reads with bounded page sizes plus truthful total/count/truncation metadata, and make the dashboard consume one bounded recent page.
- [x] Prove repeated multi-channel delivery attempts persist with unique per-channel attempt numbers.

### Task 7: Bounded time-series point contract

**Files:**
- Modify: `src/traceledger/services/analytics.py`
- Modify: `src/traceledger/dashboard/state.py`
- Modify: `docs/api.md`
- Test: `tests/unit/test_analytics.py`
- Test: `tests/integration/test_analytics_scalability.py`

- [x] Reject a time-series bucket/window combination whose exact aligned bucket count exceeds the documented maximum, returning a stable 422 at the API boundary.
- [x] Keep the dashboard's 24-hour, 7-day, 30-day, and 90-day choices inside the point budget without changing its existing 7/30-day bucket behavior.
- [x] Test the aligned boundary, a 366-day five-minute rejection, API error behavior, and every dashboard preset.

### Task 8: Focused quality gates

**Files:**
- Validate every modified file above.

- [x] Run `uv run ruff check <modified paths>` and `uv run ruff format --check <modified paths>`.
- [x] Run `uv run mypy src`.
- [x] Run the focused test commands from Tasks 1-7 and record any live-runtime boundary separately.
- [x] Leave commit creation to the root integration lane so concurrent audited fixes land as one coherent release commit.

Validation outcome: `208 passed, 1 skipped, 5 deselected` for the complete non-E2E suite; the one
skip is the opt-in live Timescale test. Ruff and Mypy pass. Five Chromium E2E journeys collect,
including mobile and tablet; live browser execution remains unproved because the API and dashboard
ports were not running.
