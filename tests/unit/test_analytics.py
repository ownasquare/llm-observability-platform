from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from traceledger.dashboard.state import TIME_RANGES, DashboardFilters
from traceledger.domain.analytics import AnalyticsFilters, forecast_month_end
from traceledger.services.analytics import TIMESERIES_MAX_POINTS, timeseries_point_count


def test_forecast_uses_labeled_calendar_day_run_rate() -> None:
    forecast = forecast_month_end(16_000_000, datetime(2026, 7, 16, tzinfo=UTC))

    assert forecast.method == "calendar_day_run_rate"
    assert forecast.spent_microusd == 16_000_000
    assert 31_000_000 <= forecast.projected_microusd <= 34_000_000
    assert 0.48 < forecast.elapsed_fraction < 0.49


def test_zero_spend_stays_zero() -> None:
    forecast = forecast_month_end(0, datetime(2026, 7, 16, tzinfo=UTC))

    assert forecast.projected_microusd == 0


def test_forecast_rejects_naive_time_and_negative_money() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        forecast_month_end(10, datetime(2026, 7, 16))
    with pytest.raises(ValueError, match="negative"):
        forecast_month_end(-1, datetime(2026, 7, 16, tzinfo=UTC))


def test_filters_reject_inverted_or_unbounded_windows() -> None:
    end = datetime(2026, 7, 18, tzinfo=UTC)
    with pytest.raises(ValidationError, match="end must be after start"):
        AnalyticsFilters(start=end, end=end)
    with pytest.raises(ValidationError, match="366 days"):
        AnalyticsFilters(start=end - timedelta(days=367), end=end)


def test_timeseries_point_budget_counts_aligned_and_unaligned_windows() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    aligned = AnalyticsFilters(
        start=start,
        end=start + timedelta(minutes=5 * TIMESERIES_MAX_POINTS),
        bucket="5m",
    )
    unaligned = aligned.model_copy(
        update={
            "start": start + timedelta(minutes=1),
            "end": start + timedelta(minutes=1 + 5 * TIMESERIES_MAX_POINTS),
        }
    )
    full_year = AnalyticsFilters(
        start=start,
        end=start + timedelta(days=366),
        bucket="5m",
    )

    assert timeseries_point_count(aligned) == TIMESERIES_MAX_POINTS
    assert timeseries_point_count(unaligned) == TIMESERIES_MAX_POINTS + 1
    assert timeseries_point_count(full_year) == 105_408


def test_every_dashboard_time_range_stays_inside_timeseries_point_budget() -> None:
    now = datetime(2026, 7, 18, 12, tzinfo=UTC)

    for label in TIME_RANGES:
        dashboard_filters = DashboardFilters.resolve(
            project_id=None,
            environment=None,
            time_range=label,
            now=now,
        )
        analytics_filters = AnalyticsFilters.model_validate(dashboard_filters.to_query())
        assert timeseries_point_count(analytics_filters) <= TIMESERIES_MAX_POINTS

    assert (
        DashboardFilters.resolve(
            project_id=None,
            environment=None,
            time_range="Last 7 days",
            now=now,
        ).bucket
        == "1d"
    )
    assert (
        DashboardFilters.resolve(
            project_id=None,
            environment=None,
            time_range="Last 30 days",
            now=now,
        ).bucket
        == "1d"
    )
