from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from traceledger.config import Settings
from traceledger.db.session import create_database
from traceledger.domain.analytics import AnalyticsFilters
from traceledger.domain.events import LLMEventCreate, QualitySignalCreate
from traceledger.services.analytics import (
    breakdown,
    list_requests,
    overview,
    quality_cost_page,
    timeseries,
)
from traceledger.services.ingestion import ingest_event
from traceledger.services.projects import ensure_demo_workspace


def test_quality_score_uses_only_canonical_application_task_success() -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    try:
        with database.session() as session:
            _, project = ensure_demo_workspace(session)
            canonical = LLMEventCreate(
                started_at=now - timedelta(minutes=10),
                provider="custom",
                model="quality-contract",
                provider_cost_microusd=1_000,
                quality_signals=[
                    QualitySignalCreate(name="task_success", value=0.8, source="application"),
                    QualitySignalCreate(name="groundedness", value=0.1, source="evaluator"),
                    QualitySignalCreate(name="rubric", value=0.2, source="application"),
                ],
            )
            unrelated = LLMEventCreate(
                started_at=now - timedelta(minutes=5),
                provider="custom",
                model="quality-contract",
                provider_cost_microusd=2_000,
                quality_signals=[
                    QualitySignalCreate(name="task_success", value=0.9, source="evaluator"),
                    QualitySignalCreate(name="groundedness", value=0.3, source="application"),
                ],
            )
            ingest_event(
                session,
                project_id=project.id,
                event=canonical,
                settings=settings,
                now=now,
            )
            ingest_event(
                session,
                project_id=project.id,
                event=unrelated,
                settings=settings,
                now=now,
            )
            filters = AnalyticsFilters(
                start=now - timedelta(hours=1),
                end=now,
                project_id=project.id,
                bucket="1h",
            )

            summary = overview(session, filters).current
            series = timeseries(session, filters).points
            provider = breakdown(session, filters, dimension="provider").rows[0]
            requests = list_requests(session, filters).items
            scatter = quality_cost_page(session, filters)

            assert summary.quality_score == pytest.approx(0.8)
            assert summary.quality_sample_size == 1
            assert series[0].quality_score == pytest.approx(0.8)
            assert series[0].quality_sample_size == 1
            assert provider.quality_score == pytest.approx(0.8)
            assert provider.quality_sample_size == 1
            by_event = {request.event_id: request for request in requests}
            assert by_event[canonical.event_id].quality_score == pytest.approx(0.8)
            assert by_event[canonical.event_id].quality_sample_size == 1
            assert by_event[canonical.event_id].quality_metric == "task_success"
            assert by_event[canonical.event_id].quality_source == "application"
            assert by_event[unrelated.event_id].quality_score is None
            assert by_event[unrelated.event_id].quality_sample_size == 0
            assert len(scatter.items) == 1
            assert scatter.items[0]["request_id"] == str(by_event[canonical.event_id].id)
            assert scatter.items[0]["quality_metric"] == "task_success"
            assert scatter.items[0]["quality_source"] == "application"
            assert scatter.items[0]["quality_score"] == pytest.approx(0.8)
    finally:
        database.dispose()
