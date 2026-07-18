from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import event

from traceledger.config import Settings
from traceledger.db.session import create_database
from traceledger.demo import seed_demo
from traceledger.domain.analytics import AnalyticsFilters
from traceledger.services.analytics import (
    breakdown,
    dimensions,
    overview,
    quality_cost_page,
    timeseries,
)
from traceledger.services.projects import DEMO_INGEST_KEY


def test_summary_surfaces_use_aggregate_selects_and_quality_cost_is_bounded() -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    statements: list[str] = []

    def capture_statement(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    try:
        with database.session() as session:
            summary = seed_demo(session, settings, now=now)
            filters = AnalyticsFilters(
                start=now - timedelta(days=31),
                end=now + timedelta(minutes=1),
                project_id=summary.project_id,
                bucket="1d",
            )
            event.listen(database.engine, "before_cursor_execute", capture_statement)
            top_line = overview(session, filters)
            series = timeseries(session, filters)
            providers = breakdown(session, filters, dimension="provider")
            available = dimensions(session, filters)
            quality_page = quality_cost_page(session, filters, limit=3)

            assert top_line.current.request_count == summary.stored_requests
            assert len(series.points) == 30
            assert providers.rows
            assert available.models
            assert len(quality_page.items) == 3
            assert quality_page.limit == 3
            assert quality_page.truncated is True
            assert statements
            # A full LLMRequest ORM materialization necessarily selects this raw field.
            assert all("prompt_hash" not in statement for statement in statements)
    finally:
        event.remove(database.engine, "before_cursor_execute", capture_statement)
        database.dispose()


def _scored_event() -> dict[str, object]:
    started = datetime.now(UTC) - timedelta(minutes=5)
    return {
        "schema_version": "1.0",
        "event_id": str(uuid4()),
        "started_at": started.isoformat(),
        "ended_at": (started + timedelta(milliseconds=500)).isoformat(),
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "operation": "support-answer",
        "environment": "production",
        "feature": "copilot",
        "status": "success",
        "usage": {"input_tokens": 100, "output_tokens": 25},
        "quality_signals": [{"name": "task_success", "value": 0.9}],
    }


def test_quality_cost_route_exposes_truthful_bound_headers(api_client: TestClient) -> None:
    headers = {"Authorization": f"Bearer {DEMO_INGEST_KEY}"}
    for _ in range(2):
        response = api_client.post("/api/v1/events", headers=headers, json=_scored_event())
        assert response.status_code == 200

    project_id = api_client.get("/api/v1/projects").json()[0]["id"]
    response = api_client.get(
        "/api/v1/analytics/quality-cost",
        params={"project_id": project_id, "limit": 1},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.headers["x-traceledger-result-limit"] == "1"
    assert response.headers["x-traceledger-result-count"] == "1"
    assert response.headers["x-traceledger-result-truncated"] == "true"


def test_breakdowns_and_dimensions_expose_bounded_result_metadata(
    api_client: TestClient,
) -> None:
    headers = {"Authorization": f"Bearer {DEMO_INGEST_KEY}"}
    for index in range(4):
        payload = _scored_event()
        payload["model"] = f"bounded-model-{index}"
        payload["environment"] = f"environment-{index}"
        response = api_client.post("/api/v1/events", headers=headers, json=payload)
        assert response.status_code == 200

    project_id = api_client.get("/api/v1/projects").json()[0]["id"]
    breakdown_response = api_client.get(
        "/api/v1/analytics/breakdowns",
        params={"project_id": project_id, "dimension": "model", "limit": 2},
    )
    dimensions_response = api_client.get(
        "/api/v1/dimensions",
        params={"project_id": project_id, "limit": 2},
    )

    assert breakdown_response.status_code == 200
    breakdown_payload = breakdown_response.json()
    assert len(breakdown_payload["rows"]) == 2
    assert breakdown_payload["metadata"] == {"limit": 2, "count": 2, "truncated": True}
    assert dimensions_response.status_code == 200
    dimensions_payload = dimensions_response.json()
    assert len(dimensions_payload["models"]) == 2
    assert dimensions_payload["metadata"]["models"] == {
        "limit": 2,
        "count": 2,
        "truncated": True,
    }
    assert dimensions_payload["metadata"]["environments"] == {
        "limit": 2,
        "count": 2,
        "truncated": True,
    }


def test_timeseries_route_rejects_a_window_over_the_point_budget(
    api_client: TestClient,
) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    response = api_client.get(
        "/api/v1/analytics/timeseries",
        params={
            "start": start.isoformat(),
            "end": (start + timedelta(days=366)).isoformat(),
            "bucket": "5m",
        },
    )

    assert response.status_code == 422
    payload = response.json()
    assert payload["error"]["code"] == "invalid_request"
    assert "at most 10,000 points" in payload["error"]["message"]
    assert "105,408" in payload["error"]["message"]


def test_quality_provenance_is_explicit_and_fixed_in_query_contract(
    api_client: TestClient,
) -> None:
    supported = api_client.get(
        "/api/v1/analytics/quality-cost",
        params={
            "quality_metric": "task_success",
            "quality_source": "application",
        },
    )
    unsupported_metric = api_client.get(
        "/api/v1/analytics/quality-cost",
        params={"quality_metric": "groundedness"},
    )
    unsupported_source = api_client.get(
        "/api/v1/analytics/quality-cost",
        params={"quality_source": "evaluator"},
    )

    assert supported.status_code == 200
    assert unsupported_metric.status_code == 422
    assert unsupported_source.status_code == 422
