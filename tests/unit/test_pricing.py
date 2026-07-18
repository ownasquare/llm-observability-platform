from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from traceledger.db.session import create_database
from traceledger.domain.pricing import PricingRate, TokenUsage, calculate_cost
from traceledger.services.pricing import (
    choose_effective_rate,
    get_effective_rate,
    load_catalog,
    sync_catalog,
)

NOW = datetime(2026, 7, 18, 12, tzinfo=UTC)


def rate(
    *,
    effective_from: datetime = NOW - timedelta(days=1),
    effective_to: datetime | None = None,
) -> PricingRate:
    return PricingRate(
        id=uuid4(),
        provider="openai",
        model="test-model",
        effective_from=effective_from,
        effective_to=effective_to,
        input_microusd_per_million=1_000_000,
        output_microusd_per_million=2_000_000,
        cached_input_microusd_per_million=250_000,
        reasoning_microusd_per_million=3_000_000,
        source="test",
        source_version="v1",
    )


def test_calculates_all_token_classes_with_integer_math() -> None:
    usage = TokenUsage(
        input_tokens=1_000,
        output_tokens=300,
        cached_input_tokens=400,
        reasoning_tokens=100,
    )

    result = calculate_cost(usage, rate())

    assert result.calculated_cost_microusd == 1_400
    assert result.provider_cost_microusd is None
    assert result.pricing_status == "priced"
    assert result.pricing_rate_id is not None
    assert usage.total_tokens == 1_300


def test_dedicated_subclass_rates_are_optional() -> None:
    standard_rate = PricingRate(
        id=uuid4(),
        provider="provider",
        model="model",
        effective_from=NOW,
        effective_to=None,
        input_microusd_per_million=1_000_000,
        output_microusd_per_million=2_000_000,
    )
    usage = TokenUsage(
        input_tokens=1_000,
        output_tokens=500,
        cached_input_tokens=900,
        reasoning_tokens=400,
    )

    assert calculate_cost(usage, standard_rate).calculated_cost_microusd == 2_000


def test_rounds_half_a_microusd_away_from_zero() -> None:
    tiny_rate = PricingRate(
        id=uuid4(),
        provider="provider",
        model="model",
        effective_from=NOW,
        effective_to=None,
        input_microusd_per_million=500_000,
        output_microusd_per_million=0,
    )

    assert calculate_cost(TokenUsage(input_tokens=1), tiny_rate).calculated_cost_microusd == 1


def test_unknown_pricing_is_visible_and_not_zero() -> None:
    result = calculate_cost(TokenUsage(input_tokens=100), None)

    assert result.calculated_cost_microusd is None
    assert result.pricing_status == "unpriced"
    assert result.pricing_rate_id is None


def test_provider_reported_cost_is_preserved_alongside_calculation() -> None:
    selected = rate()
    result = calculate_cost(
        TokenUsage(input_tokens=1_000),
        selected,
        provider_cost_microusd=1_234,
    )

    assert result.calculated_cost_microusd == 1_000
    assert result.provider_cost_microusd == 1_234
    assert result.pricing_status == "provider_reported"
    assert result.pricing_rate_id == selected.id


def test_provider_reported_cost_survives_unknown_model() -> None:
    result = calculate_cost(TokenUsage(output_tokens=10), None, provider_cost_microusd=77)

    assert result.calculated_cost_microusd is None
    assert result.provider_cost_microusd == 77
    assert result.pricing_status == "provider_reported"


def test_pricing_numbers_match_postgresql_storage_boundaries() -> None:
    boundary_rate = replace(
        rate(),
        input_microusd_per_million=9_223_372_036_854_775_807,
        output_microusd_per_million=0,
        cached_input_microusd_per_million=None,
        reasoning_microusd_per_million=None,
    )

    result = calculate_cost(TokenUsage(input_tokens=1_000_000), boundary_rate)
    assert result.calculated_cost_microusd == 9_223_372_036_854_775_807
    with pytest.raises(ValueError, match="calculated cost cannot exceed"):
        calculate_cost(TokenUsage(input_tokens=1_000_001), boundary_rate)
    with pytest.raises(ValueError, match="9223372036854775807"):
        replace(boundary_rate, input_microusd_per_million=9_223_372_036_854_775_808)
    assert (
        calculate_cost(
            TokenUsage(),
            None,
            provider_cost_microusd=9_223_372_036_854_775_807,
        ).provider_cost_microusd
        == 9_223_372_036_854_775_807
    )
    with pytest.raises(ValueError, match="9223372036854775807"):
        calculate_cost(
            TokenUsage(),
            None,
            provider_cost_microusd=9_223_372_036_854_775_808,
        )


@pytest.mark.parametrize(
    "usage, message",
    [
        (lambda: TokenUsage(input_tokens=-1), "input_tokens"),
        (
            lambda: TokenUsage(input_tokens=2, cached_input_tokens=3),
            "cached_input_tokens",
        ),
        (
            lambda: TokenUsage(output_tokens=2, reasoning_tokens=3),
            "reasoning_tokens",
        ),
        (
            lambda: TokenUsage(input_tokens=2, output_tokens=3, total_tokens=4),
            "total_tokens",
        ),
    ],
)
def test_rejects_invalid_token_invariants(usage: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        usage()  # type: ignore[operator]


def test_effective_date_boundaries_are_start_inclusive_end_exclusive() -> None:
    old = rate(effective_from=NOW - timedelta(days=2), effective_to=NOW)
    current = rate(effective_from=NOW)

    assert (
        choose_effective_rate([old, current], provider="OPENAI", model="test-model", at=NOW)
        == current
    )
    assert choose_effective_rate([old], provider="openai", model="test-model", at=NOW) is None


def test_catalog_is_versioned_and_clearly_provider_diverse() -> None:
    catalog_path = (
        Path(__file__).parents[2] / "src" / "traceledger" / "data" / "pricing_catalog.yaml"
    )
    rates = load_catalog(catalog_path)

    assert {item.provider for item in rates} >= {"openai", "anthropic", "google"}
    assert all(item.source_version == "2026-07-18-starter-v1" for item in rates)
    assert all("starter" in item.source for item in rates)


def test_catalog_sync_and_database_lookup_are_idempotent() -> None:
    database = create_database("sqlite://")
    database.create_schema()
    selected = rate()

    with database.session() as session:
        assert sync_catalog(session, [selected]) == 1
        assert sync_catalog(session, [selected]) == 1

    with database.session() as session:
        loaded = get_effective_rate(session, provider="openai", model="test-model", at=NOW)

    assert loaded is not None
    assert loaded.id == selected.id
    assert loaded.input_microusd_per_million == 1_000_000
    database.dispose()


def test_pricing_rate_requires_aware_effective_dates() -> None:
    with pytest.raises(ValueError, match="timezone"):
        PricingRate(
            id=UUID("00000000-0000-0000-0000-000000000001"),
            provider="provider",
            model="model",
            effective_from=datetime(2026, 1, 1),
            effective_to=None,
            input_microusd_per_million=1,
            output_microusd_per_million=1,
        )
