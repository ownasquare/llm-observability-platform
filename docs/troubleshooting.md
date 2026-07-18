# Troubleshooting

Start with sanitized diagnostics:

```bash
uv run traceledger doctor
docker compose config --quiet
docker compose ps
```

Do not paste expanded database URLs, authorization headers, `.env`, Slack webhooks, SMTP
credentials, prompt/response content, or customer tags into an issue.

## A local port is already in use

TraceLedger publishes `5433`, `8011`, `8511`, and `8025` on `127.0.0.1`. Identify the existing
owner before stopping anything. Either stop the known stale process safely or run the native
processes with reviewed `TRACELEDGER_*_PORT` settings. The committed Compose contract intentionally
uses fixed portfolio-demo ports.

## Compose does not progress past migration or seed

```bash
docker compose ps -a
docker compose logs db migrate seed
```

- If `db` is unhealthy, check storage capacity, volume ownership, and the local database password.
- If `migrate` failed, run `uv run alembic upgrade head` against a disposable copy and inspect the
  first migration error.
- If `seed` failed, verify that migration completed and run `uv run traceledger seed-demo` natively
  with the same database URL.
- Do not delete the database volume as a first response; it may contain the only local data copy.

## API liveness works but readiness fails

`/health/live` does not query the database. `/health/ready` executes `SELECT 1`. Check the database
URL, DNS/service name, credentials, database health, and migration state. In Compose the database
host is `db`, not `127.0.0.1`; from the host, the published port is `5433`.

## API returns 401

- Event ingestion needs `Authorization: Bearer tlk_...` and `ingest` scope.
- Feedback needs the same header and `feedback` scope.
- Management endpoints need `X-Admin-Token` unless API host is loopback and demo mode is enabled.
- A revoked key or a key for a different project is not accepted.

Create a new key rather than trying to recover plaintext from the database. Only its digest and
prefix persist.

## API returns 413 or 422

`413 body_too_large` means the declared body exceeds `INGEST_MAX_BODY_BYTES`.

For `422`:

- Check timezone-aware ISO-8601 timestamps.
- Keep event time within backfill/future allowances.
- Ensure total tokens equal input plus output.
- Ensure cached input and reasoning remain subsets.
- Ensure TTFT does not exceed latency.
- Remove unknown fields such as raw prompt/response.
- Reduce a batch to 500 events, tags to 30, or quality signals to 20.

The public error is intentionally concise. Reproduce with a minimal synthetic body rather than
logging customer content.

## Duplicate or conflicting event IDs

`duplicate` is a successful idempotency outcome for replay in the same project. It does not add a
second request or cost. `event_id_conflict` means the UUID is already owned by another project;
generate event IDs independently per operation and never recycle them across tenants.

## SDK call succeeds but telemetry is absent

The SDK defaults to `raise_on_error=False`. Inspect:

```python
print(observation.delivery)
print(type(observation.export_error).__name__ if observation.export_error else None)
print(client.last_error)
```

Do not print the client API key or raw provider response. Also check:

- Client is `enabled=True` and has the correct API base URL.
- The project key has `ingest` scope.
- Buffered mode calls `flush()` or closes the client cleanly.
- `client.dropped_events` is zero and queue size is below its limit.
- The event timestamp is within the server window.

The SDK retries only connection establishment. A read/write/HTTP ambiguity requires an explicit
retry with the same event ID.

## Requests show as unpriced

Provider and model must match an effective catalog row at the event timestamp. Check spelling,
case-sensitive model ID, interval bounds, and pricing sync status:

```bash
uv run traceledger seed-demo
```

Review `src/traceledger/data/pricing_catalog.yaml` or the configured
`TRACELEDGER_PRICING_CATALOG_PATH`, verify rates against the provider agreement, add a new
effective-dated row rather than rewriting history, then call the pricing sync endpoint. Never edit
an unknown request to zero cost merely to clear the indicator.

## Dashboard is blank or reports API unavailable

- Confirm `http://127.0.0.1:8011/health/ready` and
  `http://127.0.0.1:8511/_stcore/health`.
- In Compose, dashboard `TRACELEDGER_API_URL` must be `http://api:8011`; in native mode it is
  `http://127.0.0.1:8011`.
- Check trusted hosts, CORS origin, admin token, and selected time range.
- An empty range is a valid empty state, not a reason to substitute fabricated demo metrics.

## Alerts do not open

Inspect the rule's `last_evaluated_at`, enabled state, window, sample minimum, threshold, and latest
decision reason. Spend spike additionally needs a nonzero seven-window median baseline and must
cross both multiplier and absolute-increase conditions.

For SQLite, run one worker. For PostgreSQL, another worker may currently hold the advisory lock; a
skipped cycle returns no decisions and the next interval retries.

## Email or Slack is skipped/failed

- `skipped / not_configured`: required environment settings are absent.
- `smtp_error`: check host, port, STARTTLS/login requirements, sender, and recipient.
- `http_4xx`: Slack rejected configuration or authorization.
- `http_5xx` or `network_error`: external service or network failure.

Use `POST /api/v1/alerts/test` with a synthetic rule. Mailpit at `127.0.0.1:8025` proves only local
SMTP acceptance. Never paste a webhook or recipient address into delivery history or support logs.

## Metrics or totals look incomplete

Check `unpriced_requests`, unpriced tokens, feedback sample size, and nullable latency/quality
values. Cost totals cover known effective cost; they are not invoice-complete when unpriced usage
exists. Ordinary aggregate views are not materialized, so large windows may also need database
query-plan investigation.

## What to attach to a bug report

- Commit/version and native or Compose mode
- Operating system, Python, Docker, and Compose versions
- Sanitized command and first error
- `docker compose ps` without expanded environment
- Request ID from the failed response
- Minimal synthetic event
- Validation layer actually exercised

State explicitly whether evidence is source-only, native SQLite, local Timescale, browser, external
notification, or hosted.
