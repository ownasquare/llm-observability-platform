"""Deterministic alert rule contracts and evaluation semantics."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from traceledger.domain.limits import (
    MAX_EVENT_LATENCY_MS,
    POSTGRES_BIGINT_MAX,
    POSTGRES_INTEGER_MAX,
)

AlertMetric = Literal[
    "total_cost_microusd",
    "spend_spike",
    "error_rate",
    "p95_latency_ms",
    "feedback_score",
]


class AlertRuleSpec(BaseModel):
    """A durable rule without notification credentials."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    metric: AlertMetric
    threshold: float = Field(allow_inf_nan=False)
    operator: Literal["above", "below"] = "above"
    window_minutes: int = Field(default=60, ge=5, le=10_080)
    minimum_samples: int = Field(default=10, ge=1, le=POSTGRES_INTEGER_MAX)
    cooldown_minutes: int = Field(default=60, ge=5, le=43_200)
    baseline_multiplier: float | None = Field(
        default=None,
        gt=1.0,
        le=100.0,
        allow_inf_nan=False,
    )
    minimum_increase: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    enabled: bool = True
    channels: list[Literal["email", "slack"]] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def validate_metric_semantics(self) -> Self:
        if self.metric in {"total_cost_microusd", "spend_spike", "p95_latency_ms"}:
            if self.threshold < 0:
                raise ValueError(f"{self.metric} threshold must be nonnegative")
            if self.metric in {"total_cost_microusd", "spend_spike"}:
                if self.threshold > POSTGRES_BIGINT_MAX:
                    raise ValueError(f"{self.metric} threshold cannot exceed {POSTGRES_BIGINT_MAX}")
            elif self.threshold > MAX_EVENT_LATENCY_MS:
                raise ValueError(f"p95_latency_ms threshold cannot exceed {MAX_EVENT_LATENCY_MS}")
        elif self.metric == "error_rate" and not 0 <= self.threshold <= 1:
            raise ValueError("error_rate threshold must be between 0 and 1")
        elif self.metric == "feedback_score" and not -1 <= self.threshold <= 1:
            raise ValueError("feedback_score threshold must be between -1 and 1")
        if self.metric == "spend_spike":
            if self.operator != "above":
                raise ValueError("spend_spike supports only the above operator")
            if self.minimum_increase is not None and self.minimum_increase > POSTGRES_BIGINT_MAX:
                raise ValueError(f"minimum_increase cannot exceed {POSTGRES_BIGINT_MAX}")
        elif self.baseline_multiplier is not None or self.minimum_increase is not None:
            raise ValueError("baseline settings apply only to spend_spike")
        if len(self.channels) != len(set(self.channels)):
            raise ValueError("alert channels must be unique")
        return self


class AlertObservation(BaseModel):
    """The exact metric window passed to a rule evaluator."""

    value: float = Field(allow_inf_nan=False)
    sample_size: int = Field(ge=0, le=POSTGRES_INTEGER_MAX)
    baseline_value: float | None = Field(default=None, allow_inf_nan=False)
    group: str = "all"


class AlertDecision(BaseModel):
    """Explainable alert evaluation result."""

    triggered: bool
    reason: Literal[
        "triggered",
        "rule_disabled",
        "insufficient_samples",
        "missing_baseline",
        "below_multiplier",
        "below_minimum_increase",
        "threshold_not_crossed",
    ]
    observed_value: float = Field(allow_inf_nan=False)
    threshold: float = Field(allow_inf_nan=False)
    sample_size: int = Field(ge=0, le=POSTGRES_INTEGER_MAX)
    baseline_value: float | None = Field(default=None, allow_inf_nan=False)
    group: str


class AlertRuleView(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    metric: AlertMetric
    threshold: float = Field(allow_inf_nan=False)
    operator: Literal["above", "below"]
    window_minutes: int
    minimum_samples: int = Field(ge=1, le=POSTGRES_INTEGER_MAX)
    cooldown_minutes: int
    baseline_multiplier: float | None
    minimum_increase: float | None
    channels: list[str]
    enabled: bool
    last_evaluated_at: AwareDatetime | None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class PageMetadata(BaseModel):
    """Read-model bounds for one stable page."""

    total: int = Field(ge=0)
    count: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=200)
    pages: int = Field(ge=0)
    truncated: bool

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.count > self.page_size or self.count > self.total:
            raise ValueError("page count exceeds its bounds")
        if self.truncated != (self.total > self.count):
            raise ValueError("truncated must disclose omitted rows")
        return self


class AlertRulePage(BaseModel):
    items: list[AlertRuleView]
    metadata: PageMetadata

    @model_validator(mode="after")
    def validate_count(self) -> Self:
        if self.metadata.count != len(self.items):
            raise ValueError("alert rule count must match returned items")
        return self


class IncidentView(BaseModel):
    id: UUID
    rule_id: UUID
    project_id: UUID
    status: str
    observed_value: float = Field(allow_inf_nan=False)
    threshold_value: float = Field(allow_inf_nan=False)
    sample_size: int = Field(ge=0, le=POSTGRES_INTEGER_MAX)
    group_value: str | None
    rationale: str
    window_start: AwareDatetime
    window_end: AwareDatetime
    opened_at: AwareDatetime
    acknowledged_at: AwareDatetime | None
    recovered_at: AwareDatetime | None

    @classmethod
    def from_record(cls, record: object) -> IncidentView:
        return cls.model_validate(record, from_attributes=True)


class IncidentPage(BaseModel):
    items: list[IncidentView]
    metadata: PageMetadata

    @model_validator(mode="after")
    def validate_count(self) -> Self:
        if self.metadata.count != len(self.items):
            raise ValueError("incident count must match returned items")
        return self


class DeliveryView(BaseModel):
    id: UUID
    incident_id: UUID
    channel: str
    attempt: int
    status: str
    response_classification: str | None
    sanitized_error: str | None
    attempted_at: datetime
    delivered_at: datetime | None

    @classmethod
    def from_record(cls, record: object) -> DeliveryView:
        return cls.model_validate(record, from_attributes=True)


class DeliveryPage(BaseModel):
    items: list[DeliveryView]
    metadata: PageMetadata

    @model_validator(mode="after")
    def validate_count(self) -> Self:
        if self.metadata.count != len(self.items):
            raise ValueError("delivery count must match returned items")
        return self


def evaluate_alert(rule: AlertRuleSpec, observation: AlertObservation) -> AlertDecision:
    """Evaluate one rule without clock, database, or delivery side effects."""

    common = {
        "observed_value": observation.value,
        "threshold": rule.threshold,
        "sample_size": observation.sample_size,
        "baseline_value": observation.baseline_value,
        "group": observation.group,
    }
    if not rule.enabled:
        return AlertDecision(triggered=False, reason="rule_disabled", **common)
    if observation.sample_size < rule.minimum_samples:
        return AlertDecision(triggered=False, reason="insufficient_samples", **common)
    if rule.metric == "spend_spike":
        if observation.baseline_value is None:
            return AlertDecision(triggered=False, reason="missing_baseline", **common)
        multiplier = rule.baseline_multiplier or 2.0
        minimum_increase = (
            rule.minimum_increase if rule.minimum_increase is not None else rule.threshold
        )
        if observation.value < observation.baseline_value * multiplier:
            return AlertDecision(triggered=False, reason="below_multiplier", **common)
        if observation.value - observation.baseline_value < minimum_increase:
            return AlertDecision(triggered=False, reason="below_minimum_increase", **common)
        return AlertDecision(triggered=True, reason="triggered", **common)
    crossed = (
        observation.value > rule.threshold
        if rule.operator == "above"
        else observation.value < rule.threshold
    )
    return AlertDecision(
        triggered=crossed,
        reason="triggered" if crossed else "threshold_not_crossed",
        **common,
    )
