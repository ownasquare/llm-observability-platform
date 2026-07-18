"""Stable dashboard filter state and time-window resolution."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from traceledger.dashboard.client import QueryValue

TIME_RANGES: Final[dict[str, timedelta]] = {
    "Last 24 hours": timedelta(hours=24),
    "Last 7 days": timedelta(days=7),
    "Last 30 days": timedelta(days=30),
    "Last 90 days": timedelta(days=90),
}


@dataclass(frozen=True, slots=True)
class DashboardFilters:
    """Global filters shared across every analytics and request view."""

    project_id: UUID | None
    environment: str | None
    time_range: str
    start: datetime
    end: datetime
    bucket: str

    @classmethod
    def resolve(
        cls,
        *,
        project_id: UUID | None,
        environment: str | None,
        time_range: str,
        now: datetime | None = None,
    ) -> DashboardFilters:
        end = (now or datetime.now(UTC)).astimezone(UTC)
        duration = TIME_RANGES.get(time_range, TIME_RANGES["Last 7 days"])
        if duration <= timedelta(days=1):
            bucket = "1h"
        elif duration <= timedelta(days=30):
            bucket = "1d"
        else:
            bucket = "1w"
        return cls(
            project_id=project_id,
            environment=environment,
            time_range=time_range if time_range in TIME_RANGES else "Last 7 days",
            start=end - duration,
            end=end,
            bucket=bucket,
        )

    def to_query(self) -> dict[str, QueryValue]:
        query: dict[str, QueryValue] = {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "bucket": self.bucket,
            "quality_metric": "task_success",
            "quality_source": "application",
        }
        if self.project_id is not None:
            query["project_id"] = str(self.project_id)
        if self.environment is not None:
            query["environment"] = self.environment
        return query

    @property
    def scope_label(self) -> str:
        environment = self.environment or "All environments"
        return f"{self.time_range} · {environment}"


__all__ = ["TIME_RANGES", "DashboardFilters"]
