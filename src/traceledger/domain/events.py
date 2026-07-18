"""Provider-neutral LLM telemetry and feedback contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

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

ShortName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MODEL_MAX_LENGTH)
]
Dimension = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=DIMENSION_MAX_LENGTH)
]
ProviderName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=PROVIDER_MAX_LENGTH)
]
EnvironmentName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=ENVIRONMENT_MAX_LENGTH),
]
Identifier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=IDENTIFIER_MAX_LENGTH)
]
LongIdentifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=LONG_IDENTIFIER_MAX_LENGTH),
]


class TokenUsage(BaseModel):
    """Token counts with explicit subset semantics."""

    model_config = ConfigDict(extra="forbid")

    input_tokens: int = Field(default=0, ge=0, le=POSTGRES_INTEGER_MAX)
    output_tokens: int = Field(default=0, ge=0, le=POSTGRES_INTEGER_MAX)
    cached_input_tokens: int = Field(default=0, ge=0, le=POSTGRES_INTEGER_MAX)
    reasoning_tokens: int = Field(default=0, ge=0, le=POSTGRES_INTEGER_MAX)
    total_tokens: int | None = Field(default=None, ge=0, le=POSTGRES_INTEGER_MAX)

    @model_validator(mode="after")
    def validate_totals(self) -> Self:
        expected_total = self.input_tokens + self.output_tokens
        if expected_total > POSTGRES_INTEGER_MAX:
            raise ValueError(f"total_tokens cannot exceed {POSTGRES_INTEGER_MAX}")
        if self.total_tokens is None:
            self.total_tokens = expected_total
        elif self.total_tokens != expected_total:
            raise ValueError("total_tokens must equal input_tokens + output_tokens")
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("cached_input_tokens cannot exceed input_tokens")
        if self.reasoning_tokens > self.output_tokens:
            raise ValueError("reasoning_tokens cannot exceed output_tokens")
        return self


class QualitySignalCreate(BaseModel):
    """A normalized quality observation with provenance."""

    model_config = ConfigDict(extra="forbid")

    name: Dimension
    value: float = Field(ge=0.0, le=1.0)
    source: Literal["application", "evaluator", "user"] = "application"
    evaluator_version: str | None = Field(default=None, max_length=80)


class LLMEventCreate(BaseModel):
    """A privacy-first record of one production LLM operation."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    event_id: UUID = Field(default_factory=uuid4)
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    provider: ProviderName
    model: ShortName
    operation: Dimension = "chat"
    environment: EnvironmentName = "production"
    feature: Dimension | None = None
    team: Dimension | None = None
    status: Literal["success", "error", "cancelled"] = "success"
    error_type: str | None = Field(default=None, max_length=ERROR_TYPE_MAX_LENGTH)
    latency_ms: int | None = Field(default=None, ge=0, le=MAX_EVENT_LATENCY_MS)
    time_to_first_token_ms: int | None = Field(default=None, ge=0, le=MAX_EVENT_LATENCY_MS)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    provider_cost_microusd: int | None = Field(default=None, ge=0, le=POSTGRES_BIGINT_MAX)
    trace_id: Identifier | None = None
    span_id: Identifier | None = None
    parent_span_id: Identifier | None = None
    session_hash: LongIdentifier | None = None
    user_hash: LongIdentifier | None = None
    prompt_hash: Identifier | None = None
    response_hash: Identifier | None = None
    tags: dict[Dimension, str] = Field(default_factory=dict)
    quality_signals: list[QualitySignalCreate] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_timing_and_cardinality(self) -> Self:
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("ended_at cannot precede started_at")
        if self.latency_ms is None and self.ended_at is not None:
            delta_ms = int((self.ended_at - self.started_at).total_seconds() * 1000)
            self.latency_ms = max(delta_ms, 0)
        if self.latency_ms is not None and self.latency_ms > MAX_EVENT_LATENCY_MS:
            raise ValueError(f"latency_ms cannot exceed {MAX_EVENT_LATENCY_MS}")
        if (
            self.time_to_first_token_ms is not None
            and self.latency_ms is not None
            and self.time_to_first_token_ms > self.latency_ms
        ):
            raise ValueError("time_to_first_token_ms cannot exceed latency_ms")
        if len(self.tags) > 30:
            raise ValueError("tags cannot contain more than 30 entries")
        for value in self.tags.values():
            if len(value) > TAG_VALUE_MAX_LENGTH:
                raise ValueError(f"tag values cannot exceed {TAG_VALUE_MAX_LENGTH} characters")
        return self


class EventBatchCreate(BaseModel):
    """A bounded ingestion batch."""

    model_config = ConfigDict(extra="forbid")

    events: list[LLMEventCreate] = Field(min_length=1, max_length=500)


class EventReceipt(BaseModel):
    """Durable per-event ingestion outcome."""

    event_id: UUID
    status: Literal["accepted", "duplicate", "rejected"]
    request_id: UUID | None = None
    pricing_status: Literal["priced", "provider_reported", "unpriced"] | None = None
    error_code: str | None = None
    error_message: str | None = None


class BatchReceipt(BaseModel):
    """Aggregate and itemized outcome for a batch."""

    accepted: int
    duplicates: int
    rejected: int
    receipts: list[EventReceipt]


class FeedbackCreate(BaseModel):
    """User or application feedback attached by external event ID."""

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    score: float = Field(ge=-1.0, le=1.0)
    source: Literal["user", "application", "support"] = "user"
    comment: str | None = Field(default=None, max_length=500)
    recorded_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
