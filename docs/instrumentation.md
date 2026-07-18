# Instrumenting an Application

TraceLedger instrumentation observes an LLM call made by your application. It does not forward the
call, inspect provider credentials, or retain raw prompt/response content.

## Create a project key

For native loopback demo mode:

```bash
uv run traceledger create-key --project-id PROJECT_UUID --name local-sdk --scope ingest
```

The plaintext `tlk_...` value is shown once. Store it in your application's secret manager or local
environment, not in source control or TraceLedger logs.

```bash
export TRACELEDGER_API_URL=http://127.0.0.1:8011
export TRACELEDGER_API_KEY=tlk_replace_with_the_created_key
```

## Observe a call

```python
import os

from traceledger.sdk import TraceLedgerClient

client = TraceLedgerClient(
    os.getenv("TRACELEDGER_API_URL", "http://127.0.0.1:8011"),
    os.environ["TRACELEDGER_API_KEY"],
)

with client:
    with client.observe(
        provider="openai",
        model="gpt-4.1-mini",
        operation="support-answer",
        environment="production",
        feature="agent-assist",
        team="support-platform",
        tags={"customer_tier": "business"},
    ) as observation:
        response = call_model()
        observation.set_response(response)
        observation.set_result(
            status="success",
            time_to_first_token_ms=180,
        )
        observation.add_quality_signal(
            "task_success",
            0.92,
            source="application",
            evaluator_version="support-outcome-v1",
        )
```

The context manager measures wall-clock start/end and monotonic latency, then emits one immutable
event on exit. It never suppresses a provider exception. An exception is classified into a stable,
content-free `error_type` such as `authentication`, `rate_limit`, `provider_unavailable`, `timeout`,
`connection`, `invalid_request`, or `provider_error`.

The dashboard's aggregate quality contract uses only `task_success` from `application`, normalized
from 0 (unsuccessful) to 1 (fully successful), with higher always meaning better. You may record
other named/evaluator signals such as groundedness, but TraceLedger stores them separately and does
not average unlike metrics into the task-success score.

`set_response()` recognizes common OpenAI-compatible fields (`prompt_tokens`, `completion_tokens`,
`total_tokens`) and Anthropic-style fields (`input_tokens`, `output_tokens`,
`cache_read_input_tokens`). It also reads cached-input and reasoning subcounts when the provider
shape supplies them. If a response has no supported usage object, call `set_usage()` explicitly:

```python
observation.set_usage(
    input_tokens=120,
    output_tokens=42,
    cached_input_tokens=80,
    reasoning_tokens=8,
    total_tokens=162,
)
```

Cached input must not exceed input, reasoning must not exceed output, and total must equal input plus
output.

## Direct and buffered delivery

Direct delivery is the default. `record()`/`send()` posts one `TraceEvent`; `record_batch()` and
`send_batch()` post 1–500 events.

Buffered mode uses a bounded in-memory queue:

```python
with TraceLedgerClient(
    base_url,
    api_key,
    buffered=True,
    max_queue_size=1000,
    batch_size=100,
) as client:
    with client.observe(provider="anthropic", model="model-id", operation="chat") as span:
        response = call_model()
        span.set_response(response)
```

Buffered mode does not create a background delivery thread. Call `flush()` at a safe lifecycle
boundary or use the client context manager, which flushes on close by default. When the queue is
full, `enqueue()` returns `False`, increments `dropped_events`, and logs a content-free warning. A
failed flush preserves the queued batch.

Set `enabled=False` to exercise application code without network traffic. Disabled delivery returns
a `disabled` receipt.

## Failure behavior and retries

The SDK defaults to `raise_on_error=False` so telemetry failure does not replace a successful model
result. Inspect `observation.delivery`, `observation.export_error`, or `client.last_error` when your
application needs telemetry health reporting. Set `raise_on_error=True` only when telemetry delivery
is intentionally part of the request's success contract.

The default timeout has separate connect, pool, write, and read bounds. The SDK retries only
connection, connect-timeout, and pool-timeout failures, at most `max_connect_retries` times. It does
not automatically retry after:

- Any HTTP response, including `429` or `5xx`
- A read timeout
- A write or other transport ambiguity

Those outcomes might have reached the server. Reuse the same caller-supplied `event_id` for an
explicit retry; the ingestion receipt makes replay idempotent.

## Trace and privacy metadata

Use `trace_id`, `span_id`, and `parent_span_id` to correlate an event with an existing tracing
system. `session_hash` and `user_hash` should be irreversible, caller-generated hashes with an
appropriate keyed or salted design for your threat model. Avoid raw email addresses, account IDs,
or other direct identifiers.

`set_hashes()` accepts caller-generated prompt/response hashes. A plain unsalted hash of low-entropy
content may be reversible by guessing; do not treat hashing alone as universal anonymization.

Tag keys are bounded to 80 characters, values to 200, and events to 30 tags. Prefer low-cardinality
dimensions such as feature, team, customer tier, or region. Never put secrets or prompt content in
tags.

## Manual HTTP integration

Applications that cannot install the SDK can post the strict schema directly:

```bash
curl --fail-with-body \
  --request POST \
  --header "Authorization: Bearer $TRACELEDGER_API_KEY" \
  --header "Content-Type: application/json" \
  --data @event.json \
  "$TRACELEDGER_API_URL/api/v1/events"
```

Generate `event_id` before the request and retain it across an explicit retry. See `api.md` for the
complete body and receipt contract.

## Provider examples

- `examples/basic.py` demonstrates a credential-free provider-shaped response.
- `examples/openai_compatible.py` instruments an explicit OpenAI-compatible HTTP call.

The second example sends prompt content only to the configured model provider. TraceLedger receives
usage and operational metadata, not that prompt.
