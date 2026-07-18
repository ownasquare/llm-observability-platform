from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from traceledger.domain.events import FeedbackCreate, LLMEventCreate, TokenUsage


def make_event(**overrides: object) -> LLMEventCreate:
    values: dict[str, object] = {
        "started_at": datetime(2026, 7, 18, tzinfo=UTC),
        "provider": "openai",
        "model": "gpt-4.1-mini",
    }
    values.update(overrides)
    return LLMEventCreate.model_validate(values)


def test_token_total_is_derived_without_double_counting_subsets() -> None:
    usage = TokenUsage(
        input_tokens=100,
        output_tokens=40,
        cached_input_tokens=60,
        reasoning_tokens=10,
    )

    assert usage.total_tokens == 140


def test_token_counts_match_postgresql_integer_boundaries() -> None:
    boundary = TokenUsage(input_tokens=2_147_483_647)

    assert boundary.total_tokens == 2_147_483_647
    with pytest.raises(ValidationError, match="less than or equal to 2147483647"):
        TokenUsage(input_tokens=2_147_483_648)
    with pytest.raises(ValidationError, match="total_tokens cannot exceed 2147483647"):
        TokenUsage(input_tokens=2_147_483_647, output_tokens=1)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("total_tokens", 999, "total_tokens"),
        ("cached_input_tokens", 101, "cached_input_tokens"),
        ("reasoning_tokens", 41, "reasoning_tokens"),
    ],
)
def test_token_invariants_are_enforced(field: str, value: int, message: str) -> None:
    payload = {
        "input_tokens": 100,
        "output_tokens": 40,
        field: value,
    }

    with pytest.raises(ValidationError, match=message):
        TokenUsage.model_validate(payload)


def test_latency_is_derived_from_aware_timestamps() -> None:
    started = datetime(2026, 7, 18, tzinfo=UTC)
    event = make_event(started_at=started, ended_at=started + timedelta(milliseconds=825))

    assert event.latency_ms == 825


def test_derived_latency_cannot_bypass_the_one_day_contract() -> None:
    started = datetime(2026, 7, 18, tzinfo=UTC)

    with pytest.raises(ValidationError, match="latency_ms cannot exceed"):
        make_event(started_at=started, ended_at=started + timedelta(days=1, milliseconds=1))


def test_time_to_first_token_cannot_exceed_latency() -> None:
    with pytest.raises(ValidationError, match="time_to_first_token_ms"):
        make_event(latency_ms=100, time_to_first_token_ms=101)


def test_prompt_and_response_content_are_not_accepted() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        LLMEventCreate.model_validate(
            {
                "started_at": "2026-07-18T00:00:00Z",
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "prompt": "sensitive prompt",
                "response": "sensitive response",
            }
        )


def test_tags_are_bounded() -> None:
    with pytest.raises(ValidationError, match="30 entries"):
        make_event(tags={f"key-{index}": "value" for index in range(31)})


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
def test_event_string_limits_match_persisted_columns(field: str, limit: int) -> None:
    with pytest.raises(ValidationError, match="at most"):
        make_event(**{field: "x" * (limit + 1)})


def test_feedback_comment_limit_matches_persisted_column() -> None:
    with pytest.raises(ValidationError, match="at most"):
        FeedbackCreate(event_id="11111111-1111-1111-1111-111111111111", comment="x" * 501)


def test_provider_reported_cost_matches_postgresql_bigint_boundaries() -> None:
    assert make_event(provider_cost_microusd=9_223_372_036_854_775_807)

    with pytest.raises(ValidationError, match="less than or equal to 9223372036854775807"):
        make_event(provider_cost_microusd=9_223_372_036_854_775_808)
