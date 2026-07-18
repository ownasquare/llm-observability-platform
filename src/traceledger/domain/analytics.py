"""Typed analytics read models and deterministic forecast math."""

from __future__ import annotations

import calendar
from datetime import UTC, datetime, timedelta
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

QualityMetric = Literal["task_success"]
QualitySource = Literal["application"]


class AnalyticsFilters(BaseModel):
    """Validated filters shared by every analytics route."""

    start: AwareDatetime
    end: AwareDatetime
    project_id: UUID | None = None
    environment: str | None = None
    provider: str | None = None
    model: str | None = None
    feature: str | None = None
    status: Literal["success", "error", "cancelled"] | None = None
    bucket: Literal["5m", "1h", "1d", "1w"] = "1h"
    quality_metric: QualityMetric = "task_success"
    quality_source: QualitySource = "application"

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        if self.end - self.start > timedelta(days=366):
            raise ValueError("analytics window cannot exceed 366 days")
        return self


class OverviewMetrics(BaseModel):
    """Top-line operational metrics with explicit missing-data semantics."""

    request_count: int = Field(ge=0)
    successful_requests: int = Field(ge=0)
    error_count: int = Field(ge=0)
    total_cost_microusd: int = Field(ge=0)
    average_cost_microusd: int | None = Field(default=None, ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    p50_latency_ms: int | None = Field(default=None, ge=0)
    p95_latency_ms: int | None = Field(default=None, ge=0)
    p99_latency_ms: int | None = Field(default=None, ge=0)
    error_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    feedback_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    feedback_sample_size: int = Field(default=0, ge=0)
    quality_score: float | None = Field(default=None, ge=0.0, le=1.0)
    quality_sample_size: int = Field(default=0, ge=0)
    unpriced_requests: int = Field(default=0, ge=0)
    unpriced_tokens: int = Field(default=0, ge=0)


class TimeSeriesPoint(BaseModel):
    """One reconciled time bucket."""

    bucket: AwareDatetime
    request_count: int = Field(ge=0)
    successful_requests: int = Field(ge=0)
    error_count: int = Field(ge=0)
    total_cost_microusd: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    p95_latency_ms: int | None = Field(default=None, ge=0)
    feedback_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    feedback_sample_size: int = Field(default=0, ge=0)
    quality_score: float | None = Field(default=None, ge=0.0, le=1.0)
    quality_sample_size: int = Field(default=0, ge=0)
    unpriced_requests: int = Field(default=0, ge=0)


class BreakdownRow(BaseModel):
    """A metric contribution grouped by one operational dimension."""

    dimension: str
    value: str
    request_count: int = Field(ge=0)
    total_cost_microusd: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    error_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    p95_latency_ms: int | None = Field(default=None, ge=0)
    feedback_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    feedback_sample_size: int = Field(default=0, ge=0)
    quality_score: float | None = Field(default=None, ge=0.0, le=1.0)
    quality_sample_size: int = Field(default=0, ge=0)


class SpendForecast(BaseModel):
    """A labeled straight-line month-end forecast."""

    as_of: AwareDatetime
    spent_microusd: int = Field(ge=0)
    projected_microusd: int = Field(ge=0)
    elapsed_fraction: float = Field(gt=0.0, le=1.0)
    method: Literal["calendar_day_run_rate"] = "calendar_day_run_rate"


class OverviewResponse(BaseModel):
    generated_at: AwareDatetime
    start: AwareDatetime
    end: AwareDatetime
    current: OverviewMetrics
    previous: OverviewMetrics | None = None
    changes: dict[str, float | None] = Field(default_factory=dict)


class TimeSeriesResponse(BaseModel):
    start: AwareDatetime
    end: AwareDatetime
    bucket: str
    points: list[TimeSeriesPoint]


class ResultMetadata(BaseModel):
    """Truthful bounds for a limited analytics collection."""

    limit: int = Field(ge=1)
    count: int = Field(ge=0)
    truncated: bool

    @model_validator(mode="after")
    def validate_count(self) -> Self:
        if self.count > self.limit:
            raise ValueError("count cannot exceed limit")
        return self


class BreakdownResponse(BaseModel):
    dimension: str
    rows: list[BreakdownRow]
    metadata: ResultMetadata

    @model_validator(mode="after")
    def validate_metadata(self) -> Self:
        if self.metadata.count != len(self.rows):
            raise ValueError("breakdown metadata count must match returned rows")
        return self


class RequestView(BaseModel):
    id: UUID
    event_id: UUID
    project_id: UUID
    started_at: AwareDatetime
    ended_at: AwareDatetime | None
    provider: str
    model: str
    operation: str
    environment: str
    feature: str | None
    team: str | None
    status: str
    error_type: str | None
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    total_tokens: int
    latency_ms: int | None
    time_to_first_token_ms: int | None
    calculated_cost_microusd: int | None
    provider_cost_microusd: int | None
    effective_cost_microusd: int | None
    pricing_status: str
    pricing_rate_id: UUID | None
    trace_id: str | None
    span_id: str | None
    parent_span_id: str | None
    session_hash: str | None
    user_hash: str | None
    prompt_hash: str | None
    response_hash: str | None
    tags: dict[str, str]
    quality_metric: QualityMetric = "task_success"
    quality_source: QualitySource = "application"
    quality_score: float | None = None
    quality_sample_size: int = 0
    feedback_score: float | None = None
    feedback_sample_size: int = 0


class RequestPage(BaseModel):
    items: list[RequestView]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    pages: int = Field(ge=0)


DimensionName = Literal["providers", "models", "environments", "features", "statuses"]


class DimensionsResponse(BaseModel):
    providers: list[str]
    models: list[str]
    environments: list[str]
    features: list[str]
    statuses: list[str]
    metadata: dict[DimensionName, ResultMetadata]

    @model_validator(mode="after")
    def validate_metadata(self) -> Self:
        values: dict[DimensionName, list[str]] = {
            "providers": self.providers,
            "models": self.models,
            "environments": self.environments,
            "features": self.features,
            "statuses": self.statuses,
        }
        if set(self.metadata) != set(values):
            raise ValueError("dimension metadata must cover every returned dimension")
        for name, items in values.items():
            if self.metadata[name].count != len(items):
                raise ValueError(f"dimension metadata count must match {name}")
        return self


def forecast_month_end(spent_microusd: int, as_of: datetime) -> SpendForecast:
    """Project spend using elapsed calendar-day fraction in the display month."""

    if spent_microusd < 0:
        raise ValueError("spent_microusd cannot be negative")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    normalized = as_of.astimezone(UTC)
    days_in_month = calendar.monthrange(normalized.year, normalized.month)[1]
    start = datetime(normalized.year, normalized.month, 1, tzinfo=UTC)
    end = datetime(normalized.year, normalized.month, days_in_month, tzinfo=UTC) + timedelta(days=1)
    elapsed = (normalized - start).total_seconds()
    duration = (end - start).total_seconds()
    fraction = min(max(elapsed / duration, 1 / duration), 1.0)
    projected = round(spent_microusd / fraction)
    return SpendForecast(
        as_of=normalized,
        spent_microusd=spent_microusd,
        projected_microusd=max(spent_microusd, projected),
        elapsed_fraction=fraction,
    )
