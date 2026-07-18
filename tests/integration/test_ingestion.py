from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from traceledger.config import Settings
from traceledger.db.models import Feedback, LLMRequest, PricingRateRecord, Project
from traceledger.db.session import create_database
from traceledger.domain.events import FeedbackCreate, LLMEventCreate, TokenUsage
from traceledger.services.ingestion import IngestionError, ingest_batch, record_feedback
from traceledger.services.projects import ensure_demo_workspace


@pytest.fixture
def database():  # type: ignore[no-untyped-def]
    db = create_database("sqlite:///:memory:")
    db.create_schema()
    yield db
    db.dispose()


def make_event(*, event_id=None, model: str = "priced-model") -> LLMEventCreate:  # type: ignore[no-untyped-def]
    return LLMEventCreate(
        event_id=event_id or uuid4(),
        started_at=datetime(2026, 7, 18, 12, tzinfo=UTC),
        provider="demo",
        model=model,
        operation="support-answer",
        latency_ms=420,
        usage=TokenUsage(input_tokens=100, output_tokens=25, cached_input_tokens=20),
    )


def test_ingestion_is_idempotent_and_attributes_cost(database) -> None:  # type: ignore[no-untyped-def]
    settings = Settings(environment="test", _env_file=None)
    event = make_event()
    with database.session() as session:
        _, project = ensure_demo_workspace(session)
        session.add(
            PricingRateRecord(
                id=uuid4(),
                provider="demo",
                model="priced-model",
                effective_from=datetime(2026, 1, 1, tzinfo=UTC),
                input_microusd_per_million=1_000_000,
                output_microusd_per_million=2_000_000,
                source="test",
                source_version="1",
            )
        )
        first = ingest_batch(
            session,
            project_id=project.id,
            events=[event],
            settings=settings,
            now=datetime(2026, 7, 18, 12, tzinfo=UTC),
        )
        replay = ingest_batch(
            session,
            project_id=project.id,
            events=[event],
            settings=settings,
            now=datetime(2026, 7, 18, 12, tzinfo=UTC),
        )

        request = session.query(LLMRequest).one()
        assert first.accepted == 1
        assert replay.duplicates == 1
        assert request.calculated_cost_microusd == 150
        assert request.pricing_status == "priced"


def test_unknown_model_is_visible_as_unpriced(database) -> None:  # type: ignore[no-untyped-def]
    settings = Settings(environment="test", _env_file=None)
    with database.session() as session:
        _, project = ensure_demo_workspace(session)
        receipt = ingest_batch(
            session,
            project_id=project.id,
            events=[make_event(model="unknown-model")],
            settings=settings,
            now=datetime(2026, 7, 18, 12, tzinfo=UTC),
        )

        assert receipt.receipts[0].pricing_status == "unpriced"
        assert session.query(LLMRequest).one().calculated_cost_microusd is None


def test_event_ids_cannot_leak_across_projects(database) -> None:  # type: ignore[no-untyped-def]
    settings = Settings(environment="test", _env_file=None)
    event = make_event()
    with database.session() as session:
        workspace, project = ensure_demo_workspace(session)
        other = Project(workspace_id=workspace.id, name="Other", slug="other")
        session.add(other)
        session.flush()
        ingest_batch(
            session,
            project_id=project.id,
            events=[event],
            settings=settings,
            now=datetime(2026, 7, 18, 12, tzinfo=UTC),
        )

        collision = ingest_batch(
            session,
            project_id=other.id,
            events=[event],
            settings=settings,
            now=datetime(2026, 7, 18, 12, tzinfo=UTC),
        )

        assert collision.rejected == 1
        assert collision.receipts[0].error_code == "event_id_conflict"


def test_feedback_requires_project_ownership(database) -> None:  # type: ignore[no-untyped-def]
    settings = Settings(environment="test", _env_file=None)
    event = make_event()
    with database.session() as session:
        workspace, project = ensure_demo_workspace(session)
        other = Project(workspace_id=workspace.id, name="Other", slug="other")
        session.add(other)
        session.flush()
        ingest_batch(
            session,
            project_id=project.id,
            events=[event],
            settings=settings,
            now=datetime(2026, 7, 18, 12, tzinfo=UTC),
        )
        feedback = record_feedback(
            session,
            project_id=project.id,
            payload=FeedbackCreate(event_id=event.event_id, score=1.0, comment="Helpful"),
        )

        assert session.get(Feedback, feedback.id) is not None
        with pytest.raises(IngestionError, match="not found"):
            record_feedback(
                session,
                project_id=other.id,
                payload=FeedbackCreate(event_id=event.event_id, score=-1.0),
            )
