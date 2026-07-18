"""Deterministic, integer-only LLM cost attribution contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from traceledger.domain.limits import POSTGRES_BIGINT_MAX, POSTGRES_INTEGER_MAX

PricingStatus = Literal["priced", "unpriced", "provider_reported"]


@dataclass(frozen=True)
class TokenUsage:
    """Provider-neutral usage where cached/reasoning counts are sub-classes."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int | None = None

    def __post_init__(self) -> None:
        values = {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "reasoning_tokens": self.reasoning_tokens,
        }
        for name, value in values.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value <= POSTGRES_INTEGER_MAX
            ):
                raise ValueError(f"{name} must be an integer between 0 and {POSTGRES_INTEGER_MAX}")
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("cached_input_tokens cannot exceed input_tokens")
        if self.reasoning_tokens > self.output_tokens:
            raise ValueError("reasoning_tokens cannot exceed output_tokens")

        expected_total = self.input_tokens + self.output_tokens
        if expected_total > POSTGRES_INTEGER_MAX:
            raise ValueError(f"total_tokens cannot exceed {POSTGRES_INTEGER_MAX}")
        if self.total_tokens is None:
            object.__setattr__(self, "total_tokens", expected_total)
        elif (
            isinstance(self.total_tokens, bool)
            or not isinstance(self.total_tokens, int)
            or not 0 <= self.total_tokens <= POSTGRES_INTEGER_MAX
        ):
            raise ValueError(
                f"total_tokens must be an integer between 0 and {POSTGRES_INTEGER_MAX}"
            )
        elif self.total_tokens != expected_total:
            raise ValueError("total_tokens must equal input_tokens + output_tokens")


@dataclass(frozen=True)
class PricingRate:
    """Effective-dated rates expressed as micro-USD per million tokens."""

    id: UUID
    provider: str
    model: str
    effective_from: datetime
    effective_to: datetime | None
    input_microusd_per_million: int
    output_microusd_per_million: int
    cached_input_microusd_per_million: int | None = None
    reasoning_microusd_per_million: int | None = None
    source: str = "editable starter catalog"
    source_version: str = "1"

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.model.strip():
            raise ValueError("provider and model are required")
        if self.effective_from.tzinfo is None or self.effective_from.utcoffset() is None:
            raise ValueError("effective_from must include a timezone")
        if self.effective_to is not None:
            if self.effective_to.tzinfo is None or self.effective_to.utcoffset() is None:
                raise ValueError("effective_to must include a timezone")
            if self.effective_to <= self.effective_from:
                raise ValueError("effective_to must be after effective_from")
        for name in (
            "input_microusd_per_million",
            "output_microusd_per_million",
            "cached_input_microusd_per_million",
            "reasoning_microusd_per_million",
        ):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value <= POSTGRES_BIGINT_MAX
            ):
                raise ValueError(
                    f"{name} must be an integer between 0 and {POSTGRES_BIGINT_MAX} or null"
                )

    def is_effective_at(self, at: datetime) -> bool:
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError("pricing timestamp must include a timezone")
        return self.effective_from <= at and (self.effective_to is None or at < self.effective_to)


@dataclass(frozen=True)
class CostAttribution:
    calculated_cost_microusd: int | None
    provider_cost_microusd: int | None
    pricing_status: PricingStatus
    pricing_rate_id: UUID | None


def calculate_cost(
    usage: TokenUsage,
    rate: PricingRate | None,
    *,
    provider_cost_microusd: int | None = None,
) -> CostAttribution:
    """Attribute usage without binary floating-point or hidden zero-cost fallbacks.

    Cached input and reasoning tokens are sub-counts. When a dedicated rate is
    absent they remain billed at their parent input/output rate.
    """

    if provider_cost_microusd is not None and (
        isinstance(provider_cost_microusd, bool)
        or not isinstance(provider_cost_microusd, int)
        or not 0 <= provider_cost_microusd <= POSTGRES_BIGINT_MAX
    ):
        raise ValueError(
            f"provider_cost_microusd must be an integer between 0 and {POSTGRES_BIGINT_MAX} or null"
        )

    if rate is None:
        return CostAttribution(
            calculated_cost_microusd=None,
            provider_cost_microusd=provider_cost_microusd,
            pricing_status=(
                "provider_reported" if provider_cost_microusd is not None else "unpriced"
            ),
            pricing_rate_id=None,
        )

    standard_input_tokens = usage.input_tokens
    cached_tokens = 0
    cached_rate = rate.input_microusd_per_million
    if rate.cached_input_microusd_per_million is not None:
        standard_input_tokens -= usage.cached_input_tokens
        cached_tokens = usage.cached_input_tokens
        cached_rate = rate.cached_input_microusd_per_million

    standard_output_tokens = usage.output_tokens
    reasoning_tokens = 0
    reasoning_rate = rate.output_microusd_per_million
    if rate.reasoning_microusd_per_million is not None:
        standard_output_tokens -= usage.reasoning_tokens
        reasoning_tokens = usage.reasoning_tokens
        reasoning_rate = rate.reasoning_microusd_per_million

    numerator = (
        standard_input_tokens * rate.input_microusd_per_million
        + cached_tokens * cached_rate
        + standard_output_tokens * rate.output_microusd_per_million
        + reasoning_tokens * reasoning_rate
    )
    calculated = (numerator + 500_000) // 1_000_000
    if calculated > POSTGRES_BIGINT_MAX:
        raise ValueError(f"calculated cost cannot exceed {POSTGRES_BIGINT_MAX} micro-USD")
    return CostAttribution(
        calculated_cost_microusd=calculated,
        provider_cost_microusd=provider_cost_microusd,
        pricing_status="provider_reported" if provider_cost_microusd is not None else "priced",
        pricing_rate_id=rate.id,
    )
