from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import event

from traceledger.config import Settings
from traceledger.db.models import AlertRule
from traceledger.db.session import create_database
from traceledger.domain.alerts import AlertMetric, AlertRuleSpec
from traceledger.domain.events import FeedbackCreate, LLMEventCreate
from traceledger.services.alerts import create_rule, observe_rule
from traceledger.services.ingestion import ingest_event, record_feedback
from traceledger.services.projects import ensure_demo_workspace


def _rule(session, project_id: UUID, metric: AlertMetric) -> AlertRule:  # type: ignore[no-untyped-def]
    view = create_rule(
        session,
        project_id,
        AlertRuleSpec(
            name=f"SQL {metric}",
            metric=metric,
            threshold=1,
            minimum_samples=1,
            window_minutes=60,
        ),
    )
    record = session.get(AlertRule, view.id)
    assert record is not None
    return record


def test_alert_windows_use_sql_aggregates_without_materializing_request_rows() -> None:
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
        statements.append(statement.lower())

    try:
        with database.session() as session:
            _, project = ensure_demo_workspace(session)
            current_event_ids = []
            for index, (cost, latency) in enumerate(
                [(100, 100), (200, 200), (300, 300), (400, 400)]
            ):
                payload = LLMEventCreate(
                    started_at=now - timedelta(minutes=10 * (index + 1)),
                    provider="custom",
                    model="alert-sql",
                    status="error" if index == 0 else "success",
                    error_type="timeout" if index == 0 else None,
                    latency_ms=latency,
                    provider_cost_microusd=cost,
                )
                ingest_event(
                    session,
                    project_id=project.id,
                    event=payload,
                    settings=settings,
                    now=now,
                )
                current_event_ids.append(payload.event_id)
            record_feedback(
                session,
                project_id=project.id,
                payload=FeedbackCreate(event_id=current_event_ids[0], score=1.0),
            )
            record_feedback(
                session,
                project_id=project.id,
                payload=FeedbackCreate(event_id=current_event_ids[1], score=-1.0),
            )
            for offset, cost in enumerate([100, 200, 300, 400, 500, 600, 700], start=1):
                ingest_event(
                    session,
                    project_id=project.id,
                    event=LLMEventCreate(
                        started_at=now - timedelta(minutes=60 * (offset + 0.5)),
                        provider="custom",
                        model="alert-sql",
                        provider_cost_microusd=cost,
                    ),
                    settings=settings,
                    now=now,
                )

            rules = {
                metric: _rule(session, project.id, metric)
                for metric in (
                    "total_cost_microusd",
                    "spend_spike",
                    "error_rate",
                    "p95_latency_ms",
                    "feedback_score",
                )
            }
            event.listen(database.engine, "before_cursor_execute", capture_statement)

            spike = observe_rule(session, rules["spend_spike"], now=now)
            spike_queries = [sql for sql in statements if "llm_requests" in sql]
            assert spike.value == 1_000
            assert spike.sample_size == 4
            assert spike.baseline_value == 400
            assert len(spike_queries) == 2

            statements.clear()
            cost = observe_rule(session, rules["total_cost_microusd"], now=now)
            errors = observe_rule(session, rules["error_rate"], now=now)
            latency = observe_rule(session, rules["p95_latency_ms"], now=now)
            feedback = observe_rule(session, rules["feedback_score"], now=now)

            assert cost.value == 1_000
            assert cost.sample_size == 4
            assert errors.value == pytest.approx(0.25)
            assert errors.sample_size == 4
            assert latency.value == 400
            assert latency.sample_size == 4
            assert feedback.value == 0
            assert feedback.sample_size == 2
            telemetry_queries = [sql for sql in statements if "llm_requests" in sql]
            assert len(telemetry_queries) == 4
            assert all("prompt_hash" not in sql for sql in telemetry_queries)
            assert all("response_hash" not in sql for sql in telemetry_queries)
    finally:
        event.remove(database.engine, "before_cursor_execute", capture_statement)
        database.dispose()
