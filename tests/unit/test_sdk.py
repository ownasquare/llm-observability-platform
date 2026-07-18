"""Focused, network-free tests for the provider-neutral Python SDK."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest

from traceledger.domain.events import LLMEventCreate
from traceledger.sdk import TokenUsage, TraceEvent, TraceLedgerClient
from traceledger.sdk.client import TraceLedgerError
from traceledger.sdk.instrumentation import classify_exception, usage_from_response

API_KEY = "tlk_test_do_not_log_this_secret"
STARTED_AT = datetime(2026, 7, 18, 12, 0, tzinfo=UTC)


def _event(*, event_id: UUID | None = None, total_tokens: int | None = None) -> TraceEvent:
    return TraceEvent(
        event_id=event_id or uuid4(),
        provider="openai",
        model="gpt-4.1-mini",
        operation="chat",
        environment="staging",
        feature="support_reply",
        started_at=STARTED_AT,
        ended_at=STARTED_AT + timedelta(milliseconds=125),
        latency_ms=125,
        usage=TokenUsage(input_tokens=120, output_tokens=42, total_tokens=total_tokens),
        tags={"team": "support"},
    )


def _single_receipt(event_id: UUID, *, status: str = "accepted") -> dict[str, object]:
    return {
        "event_id": str(event_id),
        "status": status,
        "request_id": "req-sdk-1",
        "pricing_status": "priced",
        "error_code": None,
        "error_message": None,
    }


def test_single_delivery_uses_bearer_auth_and_content_free_contract() -> None:
    captured: dict[str, object] = {}
    event = _event()

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["authorization"] = request.headers.get("authorization")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(202, json=_single_receipt(event.event_id))

    client = TraceLedgerClient(
        "http://127.0.0.1:8011",
        API_KEY,
        transport=httpx.MockTransport(handler),
    )
    receipt = client.record(event)

    assert receipt.status == "accepted"
    assert receipt.event_id == event.event_id
    assert captured["path"] == "/api/v1/events"
    assert captured["authorization"] == f"Bearer {API_KEY}"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["event_id"] == str(event.event_id)
    assert payload["usage"] == {
        "input_tokens": 120,
        "output_tokens": 42,
        "cached_input_tokens": 0,
        "reasoning_tokens": 0,
    }
    assert "prompt" not in payload
    assert "response" not in payload


def test_caller_supplied_total_tokens_are_preserved() -> None:
    event = _event(total_tokens=162)
    assert event.to_payload()["usage"] == {
        "input_tokens": 120,
        "output_tokens": 42,
        "cached_input_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 162,
    }


def test_sdk_numeric_limits_match_postgresql_storage_boundaries() -> None:
    assert TokenUsage(input_tokens=2_147_483_647).resolved_total_tokens == 2_147_483_647
    with pytest.raises(ValueError, match="cannot exceed 2147483647"):
        TokenUsage(input_tokens=2_147_483_648)
    with pytest.raises(ValueError, match="cannot exceed 2147483647"):
        TokenUsage(input_tokens=2_147_483_647, output_tokens=1)

    boundary = replace(_event(), provider_cost_microusd=9_223_372_036_854_775_807)
    assert LLMEventCreate.model_validate(boundary.to_payload())
    with pytest.raises(ValueError, match="9223372036854775807"):
        replace(_event(), provider_cost_microusd=9_223_372_036_854_775_808)


def test_sdk_payload_validates_against_the_strict_ingestion_contract() -> None:
    event = _event(total_tokens=162)
    validated = LLMEventCreate.model_validate(event.to_payload())

    assert validated.event_id == event.event_id
    assert validated.usage.total_tokens == 162
    assert validated.error_type is None
    assert validated.time_to_first_token_ms is None
    assert validated.quality_signals == []


@pytest.mark.parametrize(
    ("field", "limit"),
    [
        ("provider", 64),
        ("environment", 48),
        ("error_type", 80),
        ("trace_id", 128),
        ("span_id", 128),
        ("parent_span_id", 128),
        ("prompt_hash", 128),
        ("response_hash", 128),
        ("session_hash", 200),
        ("user_hash", 200),
    ],
)
def test_sdk_string_limits_match_the_ingestion_and_persistence_contract(
    field: str, limit: int
) -> None:
    event = _event()
    if field == "error_type":
        event = replace(event, status="error")

    boundary_event = replace(event, **{field: "x" * limit})
    assert LLMEventCreate.model_validate(boundary_event.to_payload())

    with pytest.raises(ValueError):
        replace(event, **{field: "x" * (limit + 1)})


def test_batch_delivery_uses_bounded_envelope_and_reconciles_receipt() -> None:
    events = [_event(), _event()]
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "accepted": 1,
                "duplicates": 1,
                "rejected": 0,
                "receipts": [
                    _single_receipt(events[0].event_id),
                    _single_receipt(events[1].event_id, status="duplicate"),
                ],
            },
        )

    client = TraceLedgerClient("http://testserver", API_KEY, transport=httpx.MockTransport(handler))
    receipt = client.record_batch(events)

    assert captured["path"] == "/api/v1/events/batch"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert [item["event_id"] for item in payload["events"]] == [
        str(event.event_id) for event in events
    ]
    assert receipt.status == "partial"
    assert (receipt.accepted, receipt.duplicates, receipt.rejected) == (1, 1, 0)
    assert [item.status for item in receipt.items] == ["accepted", "duplicate"]


def test_client_retries_only_connection_establishment_failures() -> None:
    event = _event()
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request.content.decode())
        if len(attempts) == 1:
            raise httpx.ConnectError("not connected", request=request)
        return httpx.Response(200, json=_single_receipt(event.event_id))

    client = TraceLedgerClient(
        "http://testserver",
        API_KEY,
        max_connect_retries=1,
        retry_backoff_seconds=0,
        transport=httpx.MockTransport(handler),
    )
    client.record(event)

    assert len(attempts) == 2
    assert attempts[0] == attempts[1]


def test_read_timeout_is_ambiguous_and_never_retried() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("receipt was not readable", request=request)

    client = TraceLedgerClient(
        "http://testserver",
        API_KEY,
        max_connect_retries=3,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(TraceLedgerError, match="did not respond") as raised:
        client.record(_event())

    assert attempts == 1
    assert raised.value.code == "timeout"
    assert raised.value.retryable is False


def test_server_errors_are_checked_and_credentials_are_redacted() -> None:
    exposed = "tlk_server_should_never_echo_this_secret"
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(
            403,
            json={
                "error_code": "invalid_api_key",
                "error_message": f"Authorization: Bearer {exposed} was rejected",
                "request_id": "req-denied",
            },
        )
    )
    client = TraceLedgerClient("http://testserver", API_KEY, transport=transport)

    with pytest.raises(TraceLedgerError) as raised:
        client.record(_event())

    assert raised.value.code == "invalid_api_key"
    assert raised.value.status_code == 403
    assert raised.value.request_id == "req-denied"
    assert exposed not in raised.value.message
    assert "[redacted]" in raised.value.message
    assert API_KEY not in repr(client)


def test_server_error_envelope_preserves_stable_api_details() -> None:
    client = TraceLedgerClient(
        "http://testserver",
        API_KEY,
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                422,
                json={
                    "error": {
                        "code": "backfill_too_old",
                        "message": "started_at exceeds the configured backfill window",
                        "request_id": "req-envelope",
                    }
                },
            )
        ),
    )

    with pytest.raises(TraceLedgerError) as raised:
        client.record(_event())

    assert raised.value.code == "backfill_too_old"
    assert raised.value.message == "started_at exceeds the configured backfill window"
    assert raised.value.request_id == "req-envelope"


def test_rejected_receipt_exposes_only_sanitized_error_details() -> None:
    event = _event()
    exposed = "tlk_receipt_must_not_leak_this_secret"
    client = TraceLedgerClient(
        "http://testserver",
        API_KEY,
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={
                    **_single_receipt(event.event_id, status="rejected"),
                    "pricing_status": "unpriced",
                    "error_code": "invalid_event",
                    "error_message": f"Authorization: Bearer {exposed} was rejected",
                },
            )
        ),
    )

    receipt = client.record(event)

    assert receipt.status == "rejected"
    assert receipt.pricing_status == "unpriced"
    assert receipt.error_code == "invalid_event"
    assert receipt.error_message is not None and "[redacted]" in receipt.error_message
    assert exposed not in str(dict(receipt.payload))


def test_observation_captures_monotonic_latency_and_openai_compatible_usage() -> None:
    event_id = uuid4()
    captured: dict[str, object] = {}
    wall_times: Iterator[datetime] = iter([STARTED_AT, STARTED_AT + timedelta(milliseconds=125)])
    monotonic_times: Iterator[int] = iter([1_000_000_000, 1_125_000_000])

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        LLMEventCreate.model_validate(payload)
        captured.update(payload)
        return httpx.Response(200, json=_single_receipt(event_id))

    client = TraceLedgerClient(
        "http://testserver",
        API_KEY,
        transport=httpx.MockTransport(handler),
        wall_clock=lambda: next(wall_times),
        monotonic_ns=lambda: next(monotonic_times),
    )
    response = SimpleNamespace(
        usage=SimpleNamespace(
            prompt_tokens=120,
            completion_tokens=42,
            total_tokens=162,
            prompt_tokens_details=SimpleNamespace(cached_tokens=30),
            completion_tokens_details=SimpleNamespace(reasoning_tokens=8),
        )
    )

    with client.observe(
        event_id=event_id,
        provider="openai",
        model="gpt-4.1-mini",
        operation="chat",
        feature="support_reply",
    ) as span:
        span.set_response(response)
        span.set_result(time_to_first_token_ms=40, provider_cost_microusd=91)
        span.add_quality_signal("correctness", 0.9, source="evaluator", evaluator_version="v1")

    assert span.event is not None
    assert span.event.latency_ms == 125
    assert span.delivery is not None and span.delivery.status == "accepted"
    assert captured["usage"] == {
        "input_tokens": 120,
        "output_tokens": 42,
        "cached_input_tokens": 30,
        "reasoning_tokens": 8,
        "total_tokens": 162,
    }
    assert captured["time_to_first_token_ms"] == 40
    assert captured["provider_cost_microusd"] == 91
    assert captured["quality_signals"] == [
        {
            "name": "correctness",
            "value": 0.9,
            "source": "evaluator",
            "evaluator_version": "v1",
        }
    ]


def test_observation_classifies_provider_exception_without_swallowing_it() -> None:
    captured: dict[str, object] = {}
    event_id = uuid4()

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        LLMEventCreate.model_validate(payload)
        captured.update(payload)
        return httpx.Response(200, json=_single_receipt(event_id))

    client = TraceLedgerClient("http://testserver", API_KEY, transport=httpx.MockTransport(handler))

    with (
        pytest.raises(TimeoutError, match="provider timed out"),
        client.observe(
            event_id=event_id,
            provider="anthropic",
            model="claude-example",
            operation="messages",
        ),
    ):
        raise TimeoutError("provider timed out")

    assert captured["status"] == "error"
    assert captured["error_type"] == "timeout"
    assert "provider timed out" not in str(captured)


def test_invalid_telemetry_cannot_replace_an_active_provider_exception() -> None:
    client = TraceLedgerClient("http://testserver", enabled=False)
    provider_error = RuntimeError("the provider call failed")

    with (
        pytest.raises(RuntimeError) as raised,
        client.observe(
            provider="p" * 65,
            model="model",
            operation="chat",
        ) as observation,
    ):
        raise provider_error

    assert raised.value is provider_error
    assert observation.event is None
    assert isinstance(observation.export_error, ValueError)
    assert client.last_error is observation.export_error


def test_disabled_mode_makes_no_network_calls() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise AssertionError("disabled SDK must not call the network")

    client = TraceLedgerClient(
        "http://testserver",
        enabled=False,
        transport=httpx.MockTransport(handler),
    )
    receipt = client.record(_event())
    with client.observe(provider="local", model="fixture", operation="generate") as span:
        span.set_usage(input_tokens=2, output_tokens=1)

    assert receipt.status == "disabled"
    assert span.delivery is not None and span.delivery.status == "disabled"
    assert calls == 0


def test_buffered_queue_reports_overflow_and_flushes_without_secret_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    events = [_event(), _event()]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "accepted": 1,
                "duplicates": 0,
                "rejected": 0,
                "receipts": [_single_receipt(events[0].event_id)],
            },
        )

    client = TraceLedgerClient(
        "http://testserver",
        API_KEY,
        buffered=True,
        max_queue_size=1,
        transport=httpx.MockTransport(handler),
    )
    with caplog.at_level(logging.WARNING, logger="traceledger.sdk"):
        assert client.enqueue(events[0]) is True
        assert client.enqueue(events[1]) is False
    receipts = client.flush()

    assert client.dropped_events == 1
    assert client.queue_size == 0
    assert receipts[0].accepted == 1
    assert API_KEY not in caplog.text


def test_failed_flush_preserves_the_queued_batch() -> None:
    client = TraceLedgerClient(
        "http://testserver",
        API_KEY,
        buffered=True,
        max_connect_retries=0,
        transport=httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(httpx.ConnectError("offline", request=request))
        ),
    )
    assert client.enqueue(_event()) is True

    with pytest.raises(TraceLedgerError):
        client.flush()

    assert client.queue_size == 1


def test_usage_mapping_supports_anthropic_style_mappings() -> None:
    usage = usage_from_response(
        {
            "usage": {
                "input_tokens": 20,
                "output_tokens": 5,
                "cache_read_input_tokens": 7,
            }
        }
    )
    assert usage.input_tokens == 20
    assert usage.output_tokens == 5
    assert usage.cached_input_tokens == 7
    assert usage.total_tokens is None


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError(), "timeout"),
        (ConnectionError(), "connection"),
        (ValueError(), "invalid_request"),
        (RuntimeError(), "provider_error"),
    ],
)
def test_exception_classification_is_content_free(error: Exception, expected: str) -> None:
    assert classify_exception(error) == expected
