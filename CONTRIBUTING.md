# Contributing to TraceLedger

TraceLedger welcomes focused fixes, documentation improvements, provider-neutral instrumentation,
and operational hardening. Keep changes small enough that their cost, privacy, and persistence
semantics can be reviewed independently.

## Development setup

TraceLedger requires Python 3.12 and `uv`.

```bash
uv sync --all-groups --frozen
uv run alembic upgrade head
uv run pytest -q
```

Use `make demo` for the production-shaped local stack. It binds TimescaleDB, FastAPI, Streamlit,
and Mailpit to loopback only. Do not commit `.env`, generated database files, provider credentials,
ingest keys, Slack webhooks, SMTP credentials, or captured customer content.

## Before opening a change

Run the deterministic gate:

```bash
make check
docker compose config --quiet
```

Run the additional suites when the touched surface requires them:

```bash
make test-timescale
make test-e2e
```

The Timescale suite requires the local Compose database. Browser E2E uses Playwright. Cypress is
not used for end-to-end testing in this workspace.

## Design expectations

- Preserve FastAPI as the only application data boundary; the dashboard must not query the
  database directly.
- Keep ingestion idempotent. A replayed `event_id` must not double-count spend.
- Use integer micro-USD for money. Do not introduce binary floating-point cost arithmetic.
- Keep unknown model pricing visible as `unpriced`; never coerce it to zero.
- Do not add prompt or response content to the telemetry contract.
- Store only API-key hashes and prefixes. A newly created ingest key may be displayed once.
- Keep provider calls outside TraceLedger. The SDK observes an application call; TraceLedger is not
  a transparent model proxy.
- Explain alert decisions with the evaluated window, threshold, sample size, and baseline when
  applicable.
- Prefer familiar operations-console language and progressive disclosure over AI-themed UI.

## Tests and documentation

Add the narrowest regression test that fails before the implementation and passes afterward.
Provider, Slack, SMTP, and hosted tests must be explicitly opted in and must not run during the
credential-free deterministic suite.

Update the relevant documentation when changing an event field, endpoint, authentication rule,
pricing formula, alert decision, environment variable, or launch command. Validation notes must
separate source/tests, native local runtime, container runtime, browser proof, and hosted/external
proof.

## Commit and pull-request scope

Use a clear imperative commit subject, describe the user-visible or operational effect, and list
the commands actually run. Do not claim deployment, provider calibration, external notification
delivery, or production readiness without corresponding evidence.
