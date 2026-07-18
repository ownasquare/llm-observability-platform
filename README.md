# TraceLedger

**Know what every LLM request costs, how it performs, and whether it helped.**

TraceLedger is a provider-neutral observability and FinOps workspace for production LLM
applications. It accepts metadata-only request telemetry, attributes cost with effective-dated
pricing, and brings spend, token usage, latency, errors, and quality signals into one restrained
operations console.

TraceLedger is intentionally separate from an evaluation workbench: it answers what happened in a
running application, where the money went, and which operational change needs attention.

## Product surfaces

- A FastAPI ingestion and management boundary with project-scoped API keys and idempotent event
  receipts.
- PostgreSQL 17 with TimescaleDB for request telemetry, SQL-side time buckets and percentile
  windows, and durable alert state.
- A Streamlit console for overview, costs, requests, performance, quality trends and cost trade-offs,
  alerts, and settings.
- A provider-neutral Python SDK and explicit HTTP contract; TraceLedger does not proxy model calls.
- Versioned pricing that reports unknown models as unpriced instead of silently assigning zero
  cost.
- Budget, spend-spike, error-rate, latency, and quality alert rules with SMTP and Slack delivery.
- Deterministic demo data that does not require a model-provider key.

Raw prompts and responses are not part of the telemetry contract. See the generated OpenAPI schema
at `http://127.0.0.1:8011/docs` in development for the exact request and response shapes.

## Architecture

```mermaid
flowchart LR
    APP["Instrumented application"] -->|"Project ingest key"| API["FastAPI"]
    SDK["TraceLedger Python SDK"] --> API
    API --> DB[("PostgreSQL + TimescaleDB")]
    UI["Streamlit operations console"] -->|"HTTP only"| API
    WORKER["Alert worker"] --> DB
    WORKER --> SMTP["SMTP / Mailpit"]
    WORKER --> SLACK["Slack webhook"]
```

FastAPI is the only application data boundary. The dashboard never opens the database and never
receives database, SMTP, or Slack credentials. Compose also keeps notification settings out of the
API and the admin token out of the worker; migration and seed jobs receive database settings only.
The worker evaluates persisted rules separately from web requests. Compose publishes every local
service on loopback only.

## Run the local demo

Prerequisites are Docker with Compose support. Then run:

```bash
make demo
```

The command builds the shared application image, starts the Timescale-backed stack, runs migrations,
loads deterministic demo data, and waits for the API and dashboard health endpoints.

- Dashboard: `http://127.0.0.1:8511`
- API documentation: `http://127.0.0.1:8011/docs`
- Mailpit: `http://127.0.0.1:8025`
- TimescaleDB: `127.0.0.1:5433`

The Compose defaults are for a loopback-only portfolio demo. Set a strong
`TRACELEDGER_ADMIN_TOKEN` and `TRACELEDGER_DB_PASSWORD` before adapting the stack for any shared
environment. Compose is not a hosted-production deployment recipe.

Stop the services without deleting the database volume:

```bash
make compose-down
```

## Run with native Python

TraceLedger requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env
uv sync --all-groups --frozen
uv run alembic upgrade head
uv run traceledger seed-demo
```

Alembic owns persistent schema creation. Start the API or seed demo data only after applying the
migrations; application startup does not synthesize a persistent schema.

Start each process in a separate terminal:

```bash
uv run python scripts/start_api.py
uv run python scripts/start_worker.py
uv run python scripts/start_dashboard.py
```

The native defaults use the loopback ports shown above. Configuration is read from
`TRACELEDGER_*` environment values; `.env.example` documents the supported names without containing
credentials. The packaged starter pricing catalog lives at
`src/traceledger/data/pricing_catalog.yaml`; set `TRACELEDGER_PRICING_CATALOG_PATH` only when loading
a reviewed operator-managed override.

## Instrument an application

After creating a project ingest key, applications can send a schema-versioned event with either the
bundled client or HTTP API. The SDK observation pattern is:

```python
from traceledger.sdk import TraceLedgerClient

client = TraceLedgerClient(
    base_url="http://127.0.0.1:8011",
    api_key="tlk_replace_with_your_project_key",
)

with client.observe(
    provider="openai",
    model="gpt-4.1-mini",
    operation="support-answer",
) as observation:
    response = call_your_model()
    observation.set_usage(input_tokens=120, output_tokens=42)
    observation.set_result(status="success")
```

The SDK records operational metadata only. It does not automatically upload prompt or response
content, and it does not retry a telemetry request after an ambiguous server response. Stable event
IDs make an explicit caller retry idempotent.

## Quality and security gates

```bash
make check
```

The check target is the intended deterministic local gate: formatting, linting, strict typing,
unit/integration/contract/dashboard tests with branch coverage, static security review, dependency
audit, and package build. Timescale and browser suites have separate targets because they require
running services. Browser E2E is Playwright-only and runs with `make test-e2e`; Cypress is not used
for end-to-end testing.

These commands describe the repository workflow; they are not a claim that hosted deployment,
external Slack delivery, production SMTP, provider billing reconciliation, or paid-model traffic
has been exercised. Local, container, browser, and external-provider proof should always be reported
separately.

## Scope

The first release deliberately excludes provider invoice reconciliation, currency conversion,
automatic LLM-as-judge scoring, raw prompt/response storage, a transparent model proxy, SCIM, and
hosted production deployment. Those boundaries keep the telemetry and cost semantics reviewable.

## License and support

TraceLedger is licensed under the MIT License. Security issues should follow `SECURITY.md`; general
questions and bug reports should follow `SUPPORT.md` and `CONTRIBUTING.md` when those project files
are available.
