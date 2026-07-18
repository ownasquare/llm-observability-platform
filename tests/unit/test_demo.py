from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select

from traceledger.config import Settings
from traceledger.db.models import Feedback, LLMRequest
from traceledger.db.session import create_database
from traceledger.demo import generate_demo_events, seed_demo


def test_demo_generation_contains_operational_stories() -> None:
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    events = generate_demo_events(now=now)

    assert len(events) >= 400
    assert any(event.status == "error" for event in events)
    assert any(event.model == "internal-router-v2" for event in events)
    assert any(event.quality_signals for event in events)
    recent = [event for event in events if (now - event.started_at).days == 0]
    assert max(event.usage.output_tokens for event in recent) > 1000


def test_demo_seed_is_idempotent_and_preserves_unpriced_usage() -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    try:
        with database.session() as session:
            first = seed_demo(session, settings, now=now)
            second = seed_demo(session, settings, now=now)

            assert first.generated_events == second.generated_events
            assert first.stored_requests == second.stored_requests
            assert first.feedback_records == second.feedback_records
            assert first.stored_requests >= 400
            assert first.feedback_records > 100
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(LLMRequest)
                    .where(LLMRequest.pricing_status == "unpriced")
                )
                or 0
            ) > 0
            feedback_count = session.scalar(select(func.count()).select_from(Feedback))
            assert feedback_count == first.feedback_records
    finally:
        database.dispose()
