from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta

from traceledger.config import Settings
from traceledger.db.session import create_database
from traceledger.demo import seed_demo
from traceledger.domain.analytics import AnalyticsFilters
from traceledger.domain.events import LLMEventCreate
from traceledger.domain.projects import BudgetCreate, BudgetUpdate
from traceledger.services.analytics import (
    breakdown,
    dimensions,
    get_request,
    list_requests,
    model_comparison,
    overview,
    quality_cost,
    timeseries,
)
from traceledger.services.budgets import create_budget, delete_budget, list_budgets, update_budget
from traceledger.services.exports import requests_csv, safe_cell
from traceledger.services.ingestion import ingest_event


def test_analytics_budget_and_export_read_models() -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    try:
        with database.session() as session:
            summary = seed_demo(session, settings, now=now)
            filters = AnalyticsFilters(
                start=now - timedelta(days=31),
                end=now + timedelta(minutes=1),
                project_id=summary.project_id,
                bucket="1d",
            )
            top_line = overview(session, filters)
            series = timeseries(session, filters)
            providers = breakdown(session, filters, dimension="provider")
            models = model_comparison(session, filters)
            page = list_requests(session, filters, page=1, page_size=20)
            detail = get_request(session, page.items[0].id)
            available = dimensions(session, filters)
            quality = quality_cost(session, filters)

            assert top_line.current.request_count == summary.stored_requests
            assert top_line.current.unpriced_requests > 0
            assert len(series.points) == 30
            assert any(point.quality_score is not None for point in series.points)
            assert top_line.current.quality_sample_size > 0
            assert providers.rows[0].request_count > 0
            assert models.rows[0].dimension == "model"
            assert any(row.quality_score is not None for row in models.rows)
            assert page.total == summary.stored_requests
            assert detail.id == page.items[0].id
            assert "openai" in available.providers
            assert quality

            budget = create_budget(
                session,
                summary.project_id,
                BudgetCreate(name="Weekly cap", period="weekly", limit_microusd=1_000_000),
            )
            assert len(list_budgets(session, summary.project_id)) == 2
            updated = update_budget(
                session,
                summary.project_id,
                budget.id,
                BudgetUpdate(warning_percent=90, enabled=False),
            )
            assert updated.warning_percent == 90
            assert updated.enabled is False
            delete_budget(session, summary.project_id, budget.id)
            assert len(list_budgets(session, summary.project_id)) == 1

            ingest_event(
                session,
                project_id=summary.project_id,
                settings=settings,
                now=now,
                event=LLMEventCreate(
                    started_at=now - timedelta(minutes=2),
                    provider="custom",
                    model="internal-router-v2",
                    feature="=FORMULA()",
                ),
            )
            ingest_event(
                session,
                project_id=summary.project_id,
                settings=settings,
                now=now,
                event=LLMEventCreate(
                    started_at=now - timedelta(minutes=1),
                    provider="custom",
                    model="internal-router-v2",
                    status="error",
                    error_type='\t=HYPERLINK("https://invalid.example")',
                ),
            )
            exported = requests_csv(session, filters, limit=10)
            rows = list(csv.DictReader(io.StringIO(exported.content)))
            assert any(row["feature"] == "'=FORMULA()" for row in rows)
            assert any(row["error_type"].startswith("'\t=") for row in rows)
            assert exported.limit == 10
            assert exported.result_count == 10
            assert exported.truncated is True
            assert safe_cell("+SUM(A1:A2)").startswith("'")
            for prefix in (" ", "\t", "\r", "\n", "\x00", "\ufeff"):
                assert safe_cell(f"{prefix}@SUM(A1:A2)").startswith("'")
    finally:
        database.dispose()
