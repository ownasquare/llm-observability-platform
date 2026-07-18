"""Public, provider-neutral telemetry contracts used by the TraceLedger SDK."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Literal
from uuid import UUID, uuid4

from traceledger.domain.limits import (
    DIMENSION_MAX_LENGTH,
    ENVIRONMENT_MAX_LENGTH,
    ERROR_TYPE_MAX_LENGTH,
    IDENTIFIER_MAX_LENGTH,
    LONG_IDENTIFIER_MAX_LENGTH,
    MAX_EVENT_LATENCY_MS,
    MODEL_MAX_LENGTH,
    POSTGRES_BIGINT_MAX,
    POSTGRES_INTEGER_MAX,
    PROVIDER_MAX_LENGTH,
    TAG_VALUE_MAX_LENGTH,
)

EventStatus = Literal["success", "error", "cancelled"]
PricingStatus = Literal["priced", "unpriced", "provider_reported"]


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(UTC)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Telemetry timestamps must include a timezone.")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Normalized token counts independent of an LLM provider SDK."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int | None = None

    def __post_init__(self) -> None:
        counts = (
            self.input_tokens,
            self.output_tokens,
            self.cached_input_tokens,
            self.reasoning_tokens,
        )
        if any(type(value) is not int for value in counts):
            raise TypeError("Token counts must be integers.")
        if any(value < 0 for value in counts):
            raise ValueError("Token counts cannot be negative.")
        if any(value > POSTGRES_INTEGER_MAX for value in counts):
            raise ValueError(f"Token counts cannot exceed {POSTGRES_INTEGER_MAX}.")
        expected_total = self.input_tokens + self.output_tokens
        if expected_total > POSTGRES_INTEGER_MAX:
            raise ValueError(f"Total tokens cannot exceed {POSTGRES_INTEGER_MAX}.")
        if self.total_tokens is not None:
            if type(self.total_tokens) is not int:
                raise TypeError("Total tokens must be an integer.")
            if self.total_tokens < 0:
                raise ValueError("Total tokens cannot be negative.")
            if self.total_tokens > POSTGRES_INTEGER_MAX:
                raise ValueError(f"Total tokens cannot exceed {POSTGRES_INTEGER_MAX}.")
            if self.total_tokens != expected_total:
                raise ValueError("Total tokens must equal input plus output tokens.")
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("Cached input tokens cannot exceed input tokens.")
        if self.reasoning_tokens > self.output_tokens:
            raise ValueError("Reasoning tokens cannot exceed output tokens.")

    @property
    def resolved_total_tokens(self) -> int:
        """Return the provider total when supplied, otherwise the observed total."""

        if self.total_tokens is not None:
            return self.total_tokens
        return self.input_tokens + self.output_tokens

    def to_payload(self) -> dict[str, int]:
        payload = {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "reasoning_tokens": self.reasoning_tokens,
        }
        if self.total_tokens is not None:
            payload["total_tokens"] = self.total_tokens
        return payload


@dataclass(frozen=True, slots=True)
class TraceEvent:
    """One content-free LLM request observation ready for ingestion."""

    provider: str
    model: str
    operation: str
    started_at: datetime
    ended_at: datetime
    latency_ms: int
    event_id: UUID = field(default_factory=uuid4)
    schema_version: Literal["1.0"] = "1.0"
    environment: str = "production"
    feature: str | None = None
    team: str | None = None
    status: EventStatus = "success"
    error_type: str | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)
    time_to_first_token_ms: int | None = None
    trace_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    session_hash: str | None = None
    user_hash: str | None = None
    prompt_hash: str | None = None
    response_hash: str | None = None
    provider_cost_microusd: int | None = None
    tags: Mapping[str, str] = field(default_factory=dict)
    quality_signals: tuple[QualitySignal, ...] = ()

    def __post_init__(self) -> None:
        if not all(
            isinstance(value, str)
            for value in (self.provider, self.model, self.operation, self.environment)
        ):
            raise TypeError("Provider, model, operation, and environment must be strings.")
        provider = self.provider.strip()
        model = self.model.strip()
        operation = self.operation.strip()
        environment = self.environment.strip()
        if not provider or not model or not operation or not environment:
            raise ValueError("Provider, model, operation, and environment are required.")
        if len(provider) > PROVIDER_MAX_LENGTH:
            raise ValueError(f"Provider must use at most {PROVIDER_MAX_LENGTH} characters.")
        if len(operation) > DIMENSION_MAX_LENGTH:
            raise ValueError(f"Operation must use at most {DIMENSION_MAX_LENGTH} characters.")
        if len(environment) > ENVIRONMENT_MAX_LENGTH:
            raise ValueError(f"Environment must use at most {ENVIRONMENT_MAX_LENGTH} characters.")
        if len(model) > MODEL_MAX_LENGTH:
            raise ValueError(f"Model must use at most {MODEL_MAX_LENGTH} characters.")
        if self.feature is not None and not isinstance(self.feature, str):
            raise TypeError("Feature must be a string.")
        if self.feature is not None and (
            not self.feature.strip() or len(self.feature) > DIMENSION_MAX_LENGTH
        ):
            raise ValueError(f"Feature must use between 1 and {DIMENSION_MAX_LENGTH} characters.")
        if self.team is not None and not isinstance(self.team, str):
            raise TypeError("Team must be a string.")
        if self.team is not None and (
            not self.team.strip() or len(self.team) > DIMENSION_MAX_LENGTH
        ):
            raise ValueError(f"Team must use between 1 and {DIMENSION_MAX_LENGTH} characters.")
        if type(self.latency_ms) is not int or not 0 <= self.latency_ms <= MAX_EVENT_LATENCY_MS:
            raise ValueError("Latency values must be integers between 0 and one day.")
        if self.time_to_first_token_ms is not None and type(self.time_to_first_token_ms) is not int:
            raise TypeError("Time to first token must be an integer.")
        if self.time_to_first_token_ms is not None and self.time_to_first_token_ms < 0:
            raise ValueError("Time to first token cannot be negative.")
        if (
            self.time_to_first_token_ms is not None
            and self.time_to_first_token_ms > self.latency_ms
        ):
            raise ValueError("Time to first token cannot exceed latency.")
        if self.provider_cost_microusd is not None and (
            type(self.provider_cost_microusd) is not int
            or not 0 <= self.provider_cost_microusd <= POSTGRES_BIGINT_MAX
        ):
            raise ValueError(
                f"Provider cost must be an integer between 0 and {POSTGRES_BIGINT_MAX}."
            )
        if self.schema_version != "1.0":
            raise ValueError("Unsupported telemetry schema version.")
        if self.status not in {"success", "error", "cancelled"}:
            raise ValueError("Unsupported event status.")
        if self.status == "success" and self.error_type is not None:
            raise ValueError("Successful events cannot include an error type.")
        if self.error_type is not None and not isinstance(self.error_type, str):
            raise TypeError("Error type must be a string.")
        if self.error_type is not None and len(self.error_type) > ERROR_TYPE_MAX_LENGTH:
            raise ValueError(f"Error type must use at most {ERROR_TYPE_MAX_LENGTH} characters.")
        identifiers = (
            self.trace_id,
            self.span_id,
            self.parent_span_id,
            self.prompt_hash,
            self.response_hash,
        )
        long_identifiers = (self.session_hash, self.user_hash)
        all_identifiers = (*identifiers, *long_identifiers)
        if any(value is not None and not isinstance(value, str) for value in all_identifiers):
            raise TypeError("Trace identifiers and hashes must be strings.")
        if any(
            value is not None and (not value.strip() or len(value) > IDENTIFIER_MAX_LENGTH)
            for value in identifiers
        ):
            raise ValueError(
                "Trace identifiers and prompt/response hashes must use between 1 and "
                f"{IDENTIFIER_MAX_LENGTH} characters."
            )
        if any(
            value is not None and (not value.strip() or len(value) > LONG_IDENTIFIER_MAX_LENGTH)
            for value in long_identifiers
        ):
            raise ValueError(
                "Session and user hashes must use between 1 and "
                f"{LONG_IDENTIFIER_MAX_LENGTH} characters."
            )
        if len(self.tags) > 30:
            raise ValueError("At most 30 tags may be attached to an event.")
        if len(self.quality_signals) > 20:
            raise ValueError("At most 20 quality signals may be attached to an event.")
        if any(not isinstance(signal, QualitySignal) for signal in self.quality_signals):
            raise TypeError("quality_signals must contain QualitySignal values.")
        normalized_tags: dict[str, str] = {}
        for key, value in self.tags.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("Tag keys and values must be strings.")
            clean_key = key.strip()
            clean_value = value.strip()
            if (
                not clean_key
                or len(clean_key) > DIMENSION_MAX_LENGTH
                or len(clean_value) > TAG_VALUE_MAX_LENGTH
            ):
                raise ValueError("Tags must use non-empty keys and bounded values.")
            normalized_tags[clean_key] = clean_value
        object.__setattr__(self, "provider", provider)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "environment", environment)
        if self.feature is not None:
            object.__setattr__(self, "feature", self.feature.strip())
        if self.team is not None:
            object.__setattr__(self, "team", self.team.strip())
        object.__setattr__(self, "started_at", _utc(self.started_at))
        object.__setattr__(self, "ended_at", _utc(self.ended_at))
        object.__setattr__(self, "tags", MappingProxyType(normalized_tags))
        if self.ended_at < self.started_at:
            raise ValueError("Event end time cannot be before its start time.")

    def to_payload(self) -> dict[str, object]:
        """Serialize using the versioned ingestion contract without prompt content."""

        payload: dict[str, object] = {
            "schema_version": self.schema_version,
            "event_id": str(self.event_id),
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat(),
            "provider": self.provider,
            "model": self.model,
            "operation": self.operation,
            "environment": self.environment,
            "status": self.status,
            "usage": self.usage.to_payload(),
            "latency_ms": self.latency_ms,
            "tags": dict(self.tags),
        }
        optional: dict[str, object | None] = {
            "feature": self.feature,
            "team": self.team,
            "error_type": self.error_type,
            "time_to_first_token_ms": self.time_to_first_token_ms,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "session_hash": self.session_hash,
            "user_hash": self.user_hash,
            "prompt_hash": self.prompt_hash,
            "response_hash": self.response_hash,
            "provider_cost_microusd": self.provider_cost_microusd,
        }
        payload.update({key: value for key, value in optional.items() if value is not None})
        payload["quality_signals"] = [signal.to_payload() for signal in self.quality_signals]
        return payload


@dataclass(frozen=True, slots=True)
class QualitySignal:
    """A normalized quality value with explicit provenance."""

    name: str
    value: float
    source: Literal["application", "evaluator", "user"] = "application"
    evaluator_version: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            raise TypeError("Quality signal names must be strings.")
        clean_name = self.name.strip()
        if not clean_name or len(clean_name) > DIMENSION_MAX_LENGTH:
            raise ValueError(
                f"Quality signal names must contain at most {DIMENSION_MAX_LENGTH} characters."
            )
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise TypeError("Quality signal values must be numeric.")
        if not 0 <= self.value <= 1:
            raise ValueError("Quality signal values must be between 0 and 1.")
        if self.source not in {"application", "evaluator", "user"}:
            raise ValueError("Unsupported quality signal source.")
        if (
            self.evaluator_version is not None
            and len(self.evaluator_version) > DIMENSION_MAX_LENGTH
        ):
            raise ValueError(
                f"Evaluator versions must contain at most {DIMENSION_MAX_LENGTH} characters."
            )
        object.__setattr__(self, "name", clean_name)

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "name": self.name,
            "value": self.value,
            "source": self.source,
        }
        if self.evaluator_version is not None:
            payload["evaluator_version"] = self.evaluator_version
        return payload


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    """Transport-level result returned by direct, batch, or disabled delivery."""

    status: Literal["accepted", "duplicate", "rejected", "partial", "queued", "disabled"]
    event_id: UUID | None = None
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    request_id: str | None = None
    pricing_status: PricingStatus | None = None
    error_code: str | None = None
    error_message: str | None = None
    items: tuple[DeliveryReceipt, ...] = ()
    payload: Mapping[str, object] = field(default_factory=dict, repr=False)
