# TraceLedger API

The development base URL is `http://127.0.0.1:8011`. Versioned product routes use `/api/v1`.
Swagger is available at `/docs` outside production; use the generated OpenAPI document as the final
machine-readable contract.

## Authentication

| Surface | Header | Requirement |
| --- | --- | --- |
| Events | `Authorization: Bearer tlk_...` | Project key with `ingest` scope |
| Feedback | `Authorization: Bearer tlk_...` | Project key with `feedback` scope |
| Management, analytics, exports | `X-Admin-Token: ...` | Required except in loopback demo mode |
| Liveness, readiness, metrics | None | Intended for local/operator health access |

An ingest key is not an admin token. A feedback key without the `feedback` scope cannot attach
feedback. The plaintext project key is returned once by key creation; list operations return only
its prefix and metadata.

## Request correlation and errors

Callers may send `X-Request-ID`; TraceLedger bounds it to 128 characters. Otherwise the API creates
one. Responses include `X-Request-ID`, and error bodies use:

```json
{
  "error": {
    "code": "validation_error",
    "message": "request validation failed",
    "request_id": "bfa71b83-0cb5-4fbe-93dc-a4a50a1738e3"
  }
}
```

Stable categories include `unauthorized`, `not_found`, `conflict`, `invalid_request`,
`validation_error`, `invalid_content_length`, `body_too_large`, `method_not_allowed`,
`internal_error`, and ingestion-specific codes such as `timestamp_in_future`, `backfill_too_old`,
`event_id_conflict`, and `event_not_found`.

## Event ingestion

### `POST /api/v1/events`

The body is strict: extra properties, including `prompt` and `response`, are rejected.

```json
{
  "schema_version": "1.0",
  "event_id": "17355888-6541-48bb-a222-f85a31a64cee",
  "started_at": "2026-07-18T18:22:10.120Z",
  "ended_at": "2026-07-18T18:22:11.045Z",
  "provider": "openai",
  "model": "gpt-4.1-mini",
  "operation": "support-answer",
  "environment": "production",
  "feature": "agent-assist",
  "team": "support-platform",
  "status": "success",
  "latency_ms": 925,
  "time_to_first_token_ms": 210,
  "usage": {
    "input_tokens": 840,
    "output_tokens": 130,
    "cached_input_tokens": 320,
    "reasoning_tokens": 0,
    "total_tokens": 970
  },
  "trace_id": "trace-01891",
  "span_id": "span-02",
  "session_hash": "sha256:caller-generated-session-hash",
  "user_hash": "sha256:caller-generated-user-hash",
  "prompt_hash": "sha256:caller-generated-prompt-hash",
  "response_hash": "sha256:caller-generated-response-hash",
  "tags": {
    "customer_tier": "business",
    "region": "us-west"
  },
  "quality_signals": [
    {
      "name": "task_success",
      "value": 0.92,
      "source": "application",
      "evaluator_version": "support-outcome-v1"
    }
  ]
}
```

Rules:

- Timestamps must include a timezone. If `ended_at` is present and `latency_ms` is absent, latency
  is derived.
- Status is `success`, `error`, or `cancelled`. `error_type` may describe a failed operation.
- `total_tokens` is derived when absent and otherwise must equal input plus output. Cached tokens
  are a subset of input; reasoning tokens are a subset of output.
- Latency and time-to-first-token are non-negative and at most one day; TTFT cannot exceed latency.
- Up to 30 tags and 20 quality signals are accepted. Quality values are normalized to `[0, 1]`.
  Dashboard aggregate `quality_score` is specifically the mean of `task_success` signals whose
  source is `application`; `0` means unsuccessful and `1` means fully successful, so higher is always
  better. Other metric/source pairs remain stored as separate signals and are not silently averaged
  into that score.
- Provider-reported cost, when known, is `provider_cost_microusd`, a non-negative integer.
- The default server window allows 90 days of backfill and five minutes of future skew.
- The default request-body limit is 2,000,000 bytes.

Response:

```json
{
  "event_id": "17355888-6541-48bb-a222-f85a31a64cee",
  "status": "accepted",
  "request_id": "66d24960-37e4-4ac7-a691-e78b80618906",
  "pricing_status": "priced",
  "error_code": null,
  "error_message": null
}
```

`status` is `accepted`, `duplicate`, or `rejected`. A duplicate retains the original request and is
not billed twice inside TraceLedger.

### `POST /api/v1/events/batch`

Body:

```json
{
  "events": [
    { "schema_version": "1.0", "event_id": "...", "started_at": "...", "provider": "...", "model": "..." }
  ]
}
```

The body accepts 1–500 complete event objects by default. The response has `accepted`,
`duplicates`, `rejected`, and an ordered `receipts` array. Domain-level failures are itemized;
schema-invalid envelopes fail request validation before item processing.

### `POST /api/v1/feedback`

Requires a project key with `feedback` scope.

```json
{
  "event_id": "17355888-6541-48bb-a222-f85a31a64cee",
  "score": 1.0,
  "source": "user",
  "comment": "The answer resolved my issue.",
  "recorded_at": "2026-07-18T18:24:00Z"
}
```

`score` is in `[-1, 1]`; source is `user`, `application`, or `support`. The event must belong to the
authenticated project.

## Route inventory

### Projects and keys

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/projects` | List projects |
| `POST` | `/api/v1/projects` | Create a project |
| `GET` | `/api/v1/projects/{project_id}/keys` | List non-secret key metadata |
| `POST` | `/api/v1/projects/{project_id}/keys` | Create a key and return plaintext once |
| `POST` | `/api/v1/projects/{project_id}/keys/{key_id}/revoke` | Revoke a key |

Project slugs are lowercase kebab-case. Key creation accepts a name and 1–10 scopes; common scopes
are `ingest` and `feedback`.

### Analytics and requests

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/overview` | Current and previous top-line metrics |
| `GET` | `/api/v1/analytics/timeseries` | Reconciled metric buckets |
| `GET` | `/api/v1/analytics/breakdowns` | Group by an operational dimension |
| `GET` | `/api/v1/analytics/model-comparison` | Model-grouped comparison |
| `GET` | `/api/v1/analytics/quality-cost` | Request samples for quality/cost analysis |
| `GET` | `/api/v1/dimensions` | Available filter values |
| `GET` | `/api/v1/requests` | Paginated request explorer |
| `GET` | `/api/v1/requests/{request_id}` | Request detail |

Shared query parameters are `start`, `end`, `project_id`, `environment`, `provider`, `model`,
`feature`, `status`, `bucket`, `quality_metric`, and `quality_source`. The last two are explicit,
fixed provenance selectors: the supported values are `task_success` and `application`. Default range
is the previous 24 hours. Maximum range is 366 days. Buckets are `5m`, `1h`, `1d`, or `1w`.
Time-series requests are capped at 10,000 exact aligned buckets; an oversized bucket/window pair
returns `422 invalid_request` and tells the caller to choose a larger bucket or shorter range.
Request pages default to 50 and are capped at 100. Breakdown accepts `dimension`, defaulting to
`model`.

Analytics totals, buckets, breakdowns, and dimensions are computed with database-side aggregation;
nearest-rank latency percentiles use SQL window functions. The `quality-cost` route returns the
newest scored requests, accepts `limit` from 1 through 1,000, and defaults to 500. Its list response
includes these headers so clients can disclose sampling instead of implying a complete population:

- `X-TraceLedger-Result-Limit`: the applied limit
- `X-TraceLedger-Result-Count`: the number of returned points
- `X-TraceLedger-Result-Truncated`: `true` when an additional matching point exists

Breakdowns, model comparison, and each dimensions list default to the top 100 values and accept
`limit` from 1 through 500. Breakdown responses include `metadata: {limit, count, truncated}`;
dimensions include the same metadata independently for providers, models, environments, features,
and statuses. Ranking uses spend, request contribution, and stable lexical tie-breaking, and P95 is
computed only for the returned groups.

Absent latency, feedback, quality, and unpriced cost remain nullable or are accompanied by an
explicit sample/count; they are not presented as measured zeroes.

### Budgets

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/budgets?project_id=...` | List project budgets |
| `POST` | `/api/v1/budgets?project_id=...` | Create daily, weekly, or monthly budget |
| `PATCH` | `/api/v1/budgets/{budget_id}?project_id=...` | Update mutable budget fields |
| `DELETE` | `/api/v1/budgets/{budget_id}?project_id=...` | Delete a budget |

Limits use integer micro-USD. Warning percentage is `(0, 100]`.

### Pricing

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/pricing` | List effective-dated rates and provenance |
| `POST` | `/api/v1/pricing/sync` | Idempotently sync the bundled starter catalog |

The canonical starter catalog is packaged at
`src/traceledger/data/pricing_catalog.yaml`. The sync endpoint loads that package resource unless
`TRACELEDGER_PRICING_CATALOG_PATH` names a verified operator-managed YAML override; it does not
fetch provider pricing. The bundled values are examples, not provider invoice truth.

### Alerts

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/alerts?project_id=...` | List rules |
| `POST` | `/api/v1/alerts?project_id=...` | Create a rule |
| `POST` | `/api/v1/alerts/{rule_id}/enable?project_id=...` | Enable a rule |
| `POST` | `/api/v1/alerts/{rule_id}/disable?project_id=...` | Disable a rule |
| `POST` | `/api/v1/alerts/test` | Test channels using a supplied rule payload |
| `GET` | `/api/v1/incidents?project_id=...` | List incidents |
| `POST` | `/api/v1/incidents/{incident_id}/acknowledge?project_id=...` | Acknowledge an incident |
| `GET` | `/api/v1/notification-deliveries?project_id=...` | List sanitized attempts |

Alert payloads never contain SMTP passwords, recipients, or Slack webhook URLs. Rule bodies reject
unknown fields and duplicate channels. Thresholds must be finite and match their metric domain:
nonnegative persistence-safe micro-USD for spend, `[0, 1]` for error rate, `[-1, 1]` for feedback,
and zero through one day for P95 latency. Spend-spike rules support only `above`; baseline settings
apply only to spend spikes. Minimum sample counts are capped at PostgreSQL `INTEGER` maximum.

The three alert read routes accept `page` and `page_size`; page size is capped at 200. Their response
shape is `{ "items": [...], "metadata": {"total", "count", "page", "page_size", "pages",
"truncated"} }`. Disabling a rule recovers any open or acknowledged incident immediately with
rationale `rule_disabled`.

### Exports and system

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/exports/requests.csv` | Bounded, filtered request export |
| `GET` | `/health/live` | Process liveness |
| `GET` | `/health/ready` | Database readiness |
| `GET` | `/metrics` | Prometheus text exposition |

CSV export applies the analytics filters, omits prompt/response content and secrets, neutralizes
spreadsheet formula prefixes even after leading whitespace or control characters, and records an
audit event. Exports return at most 10,000 rows and disclose the applied bound in
`X-TraceLedger-Result-Limit`, the rows returned in `X-TraceLedger-Result-Count`, and whether more
matching rows exist in `X-TraceLedger-Result-Truncated`.
