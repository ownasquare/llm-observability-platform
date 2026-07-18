from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text

from traceledger.config import Settings
from traceledger.db.models import Project, Workspace
from traceledger.db.session import create_database
from traceledger.domain.events import FeedbackCreate, LLMEventCreate, TokenUsage
from traceledger.services.ingestion import ingest_event, record_feedback
from traceledger.services.pricing import load_catalog, sync_catalog

pytestmark = pytest.mark.timescale


def test_extension_hypertable_views_and_idempotent_ingestion() -> None:
    if os.getenv("TRACELEDGER_RUN_TIMESCALE_TESTS") != "true":
        pytest.skip("set TRACELEDGER_RUN_TIMESCALE_TESTS=true against the local Compose database")
    database_url = os.getenv(
        "TRACELEDGER_TEST_DATABASE_URL",
        "postgresql+psycopg://traceledger:traceledger-local@127.0.0.1:5433/traceledger",
    )
    settings = Settings(
        environment="test",
        demo_mode=False,
        admin_token="timescale-test-admin-token",
        database_url=database_url,
        _env_file=None,
    )
    database = create_database(database_url)
    try:
        with database.session() as session:
            extension = session.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")
            )
            hypertable = session.scalar(
                text(
                    "SELECT hypertable_name FROM timescaledb_information.hypertables "
                    "WHERE hypertable_name = 'llm_requests'"
                )
            )
            views = set(
                session.scalars(
                    text(
                        "SELECT table_name FROM information_schema.views "
                        "WHERE table_schema = 'public' AND table_name LIKE 'llm_metrics_%'"
                    )
                ).all()
            )
            assert extension
            assert hypertable == "llm_requests"
            assert {"llm_metrics_5m", "llm_metrics_1h", "llm_metrics_1d"} <= views

            workspace = Workspace(name="Timescale test", slug=f"timescale-{uuid4().hex[:10]}")
            session.add(workspace)
            session.flush()
            project = Project(workspace_id=workspace.id, name="Timescale test", slug="telemetry")
            session.add(project)
            session.flush()
            sync_catalog(session, load_catalog())
            event = LLMEventCreate(
                started_at=datetime.now(UTC),
                provider="openai",
                model="gpt-4.1-mini",
                usage=TokenUsage(input_tokens=100, output_tokens=25),
            )
            first = ingest_event(
                session,
                project_id=project.id,
                event=event,
                settings=settings,
            )
            replay = ingest_event(
                session,
                project_id=project.id,
                event=event,
                settings=settings,
            )
            boundary_event = LLMEventCreate(
                started_at=datetime.now(UTC),
                provider="p" * 64,
                model="model-at-persisted-boundary",
                environment="e" * 48,
                status="error",
                error_type="x" * 80,
                trace_id="t" * 128,
                span_id="s" * 128,
                parent_span_id="p" * 128,
                session_hash="a" * 200,
                user_hash="u" * 200,
                prompt_hash="h" * 128,
                response_hash="r" * 128,
                usage=TokenUsage(input_tokens=2_147_483_647),
                provider_cost_microusd=9_223_372_036_854_775_807,
            )
            boundary = ingest_event(
                session,
                project_id=project.id,
                event=boundary_event,
                settings=settings,
            )
            feedback = record_feedback(
                session,
                project_id=project.id,
                payload=FeedbackCreate(
                    event_id=boundary_event.event_id,
                    score=1.0,
                    comment="f" * 500,
                ),
            )
            persisted_boundaries = session.execute(
                text(
                    "SELECT input_tokens, total_tokens, provider_cost_microusd "
                    "FROM llm_requests WHERE event_id = :event_id"
                ),
                {"event_id": boundary_event.event_id},
            ).one()
            aggregate = session.execute(
                text(
                    "SELECT SUM(request_count), SUM(error_count) FROM llm_metrics_5m "
                    "WHERE project_id = :project_id"
                ),
                {"project_id": project.id},
            ).one()
            assert first.status == "accepted"
            assert replay.status == "duplicate"
            assert boundary.status == "accepted"
            assert persisted_boundaries == (
                2_147_483_647,
                2_147_483_647,
                9_223_372_036_854_775_807,
            )
            assert len(feedback.note or "") == 500
            assert aggregate == (2, 1)
            session.rollback()
    finally:
        database.dispose()
