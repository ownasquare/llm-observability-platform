# Alerting

TraceLedger evaluates durable, explainable alert rules outside API requests. Rules store thresholds
and channel names; SMTP credentials, recipients, and Slack webhook values stay in environment
configuration.

## Metrics

| Metric | Observed value | Typical operator |
| --- | --- | --- |
| `total_cost_microusd` | Effective cost in the window | `above` |
| `spend_spike` | Effective cost versus a median baseline | Specialized spike decision |
| `error_rate` | Error requests divided by request count | `above` |
| `p95_latency_ms` | Nearest-rank P95 among requests with latency | `above` |
| `feedback_score` | Mean feedback for events in the window | `below` |

Effective cost prefers provider-reported cost and otherwise uses calculated cost. Unknown cost does
not contribute a fabricated zero-dollar value, but minimum sample count is currently based on
requests in the selected window; interpret spend alerts alongside the unpriced-usage indicator.

## Rule contract

```json
{
  "name": "Hourly spend spike",
  "metric": "spend_spike",
  "threshold": 2000000,
  "operator": "above",
  "window_minutes": 60,
  "minimum_samples": 20,
  "cooldown_minutes": 60,
  "baseline_multiplier": 2.0,
  "minimum_increase": 2000000,
  "enabled": true,
  "channels": ["email", "slack"]
}
```

- Window: 5 minutes to 7 days
- Cooldown: 5 minutes to 30 days
- Minimum samples: 1 through PostgreSQL `INTEGER` maximum (`2,147,483,647`)
- Channels: unique `email`, `slack`, both, or none
- `operator`: strict `above` or `below`; equality does not trigger

Unknown fields and non-finite numbers are rejected. Cost thresholds and increases are nonnegative
micro-USD and cannot exceed PostgreSQL `BIGINT` maximum. Error rate is `[0, 1]`. Feedback is
`[-1, 1]`. Latency is zero through one day in milliseconds. Spend-spike supports only `above`, and
baseline multiplier/minimum increase are invalid for every other metric.

## Spend-spike decision

The current baseline is the median cost of the seven immediately preceding windows of the same
length. It is not a day-of-week or same-clock-hour seasonal model. If every baseline window has zero
cost, the baseline is considered missing.

The evaluator calculates the current window with SQL aggregates rather than loading request ORM
rows. Its seven baseline windows are one grouped SQL query; missing windows are explicitly filled
with zero before the median is calculated, preserving the stated baseline semantics.

A spike opens only when all are true:

1. The rule is enabled.
2. `minimum_samples` is satisfied.
3. A baseline exists.
4. Current cost is at least `baseline * baseline_multiplier`.
5. Current cost minus baseline is at least `minimum_increase`.

If omitted, multiplier defaults to `2.0`; minimum increase defaults to `threshold`. The evaluator
returns one stable reason: `triggered`, `rule_disabled`, `insufficient_samples`, `missing_baseline`,
`below_multiplier`, `below_minimum_increase`, or `threshold_not_crossed`.

## Incident lifecycle

- A newly triggered rule opens one incident with its window, observed value, threshold, sample
  size, group, and rationale.
- While it remains triggered, later cycles update the active incident rather than opening another.
- A non-triggered cycle changes an open or acknowledged incident to `recovered` and records
  `recovered_at`.
- Acknowledgement is an operator action and does not suppress evaluation or constitute recovery.
- Disabling a rule immediately recovers every open or acknowledged incident for that rule and stores
  rationale `rule_disabled`; paused rules never leave an active incident suggesting evaluation is
  still running.
- Cooldown prevents a new incident when the same rule opened one recently.
- The incident fingerprint and database uniqueness constraint protect against duplicate creation.

The worker evaluates enabled rules every `TRACELEDGER_WORKER_INTERVAL_SECONDS` and uses a PostgreSQL
advisory lock so concurrent workers do not become simultaneous writers. SQLite provides only an
in-process lock and should run a single worker process.

## Notification delivery

Notification content includes project UUID, metric, observed value, threshold, sample count, and
window. It explicitly excludes prompt/response content. Delivery rows retain only:

- Incident and channel
- Attempt number
- `delivered`, `failed`, or `skipped`
- A bounded response classification
- Sanitized error type
- Attempted and delivered timestamps

Delivery is attempted up to `TRACELEDGER_WORKER_DELIVERY_ATTEMPTS` per channel during the evaluation
cycle. A successful or skipped result stops further attempts. This is bounded retry, not an
exactly-once guarantee; an external service may accept a request even when the client cannot confirm
the response.

Channels are unique in the rule contract. Persisted attempt numbers advance independently per
incident and channel, and `(incident, channel, attempt)` is database-unique.

### Email

Set:

```text
TRACELEDGER_SMTP_HOST
TRACELEDGER_SMTP_PORT
TRACELEDGER_SMTP_FROM
TRACELEDGER_ALERT_EMAIL_TO
```

Optional `TRACELEDGER_SMTP_USERNAME` and `TRACELEDGER_SMTP_PASSWORD` enable STARTTLS and login. The
local Compose stack points email to Mailpit at `http://127.0.0.1:8025` and does not prove delivery by
an external mail provider.

### Slack

Set `TRACELEDGER_SLACK_WEBHOOK_URL` in the process environment or secret manager. Do not put it in a
rule body, database row, commit, screenshot, or support log. TraceLedger accepts only this
operator-configured target; API users cannot submit an arbitrary webhook URL.

## API workflow

Create a rule:

```text
POST /api/v1/alerts?project_id=PROJECT_UUID
X-Admin-Token: ...
```

Test the configured channels without persisting a rule:

```text
POST /api/v1/alerts/test
```

The test body is an `AlertRuleSpec`, including `channels`. A `delivered` result means the local
adapter received an SMTP acceptance or Slack 2xx response; it does not prove inbox presentation,
human receipt, or downstream Slack workflow behavior.

Use the enable/disable endpoints for state changes, `/incidents` for lifecycle, and
`/notification-deliveries` for sanitized attempt history. Rule, incident, and delivery reads accept
`page` plus `page_size`, cap pages at 200 rows, and return total/count/page/pages/truncation metadata.
The dashboard intentionally displays one recent bounded page and discloses when older records are
omitted. See `api.md` for exact routes.
