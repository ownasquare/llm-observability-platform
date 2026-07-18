"""Deterministic, credential-free production telemetry walkthrough."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from traceledger.config import Settings
from traceledger.db.models import AlertRule, Budget, Feedback, LLMRequest
from traceledger.domain.alerts import AlertRuleSpec
from traceledger.domain.events import (
    FeedbackCreate,
    LLMEventCreate,
    QualitySignalCreate,
    TokenUsage,
)
from traceledger.services.alerts import create_rule
from traceledger.services.ingestion import ingest_batch, record_feedback
from traceledger.services.pricing import load_catalog, sync_catalog
from traceledger.services.projects import DEMO_INGEST_KEY, ensure_demo_workspace

DEMO_NAMESPACE = f"{NAMESPACE_URL}:traceledger-demo-v1"


@dataclass(frozen=True)
class DemoSeedSummary:
    project_id: UUID
    generated_events: int
    stored_requests: int
    feedback_records: int
    ingest_key: str


def _event_id(day: datetime, index: int) -> UUID:
    return uuid5(NAMESPACE_URL, f"{DEMO_NAMESPACE}:{day.date().isoformat()}:{index}")


def generate_demo_events(*, now: datetime | None = None) -> list[LLMEventCreate]:
    """Generate 30 days of stable data with visible cost/error/quality stories."""

    observed_now = (now or datetime.now(UTC)).astimezone(UTC)
    models = [
        ("openai", "gpt-4.1-mini"),
        ("openai", "gpt-4o-mini"),
        ("anthropic", "claude-3-5-sonnet-20241022"),
        ("google", "gemini-2.0-flash"),
        ("custom", "internal-router-v2"),
    ]
    features = ["support-copilot", "search-summary", "agent-assist"]
    events: list[LLMEventCreate] = []
    for days_ago in range(29, -1, -1):
        day = observed_now - timedelta(days=days_ago)
        rng = random.Random(int(day.strftime("%Y%m%d")))  # noqa: S311  # nosec B311
        event_count = 14 + day.day % 5
        for index in range(event_count):
            provider, model = models[index % len(models)]
            if days_ago == 0:
                started = observed_now - timedelta(minutes=5 + index * 3)
            else:
                started = day.replace(hour=8 + index % 10, minute=(index * 7) % 60, second=0)
            is_spike = days_ago == 0 and index % 3 == 0
            is_error = index % 17 == 0 or (days_ago == 0 and index % 7 == 0)
            input_tokens = rng.randint(350, 2200) * (4 if is_spike else 1)
            output_tokens = rng.randint(80, 650) * (8 if is_spike else 1)
            cached = input_tokens // 5 if index % 2 == 0 else 0
            latency = rng.randint(280, 2800) * (2 if is_spike else 1)
            quality = max(
                0.15,
                min(0.98, 0.88 - (0.30 if is_error else 0) + rng.uniform(-0.1, 0.08)),
            )
            events.append(
                LLMEventCreate(
                    event_id=_event_id(day, index),
                    started_at=started,
                    ended_at=started + timedelta(milliseconds=latency),
                    provider=provider,
                    model=model,
                    operation="chat.completion",
                    environment="production" if index % 5 else "staging",
                    feature=features[index % len(features)],
                    team="Customer Experience" if index % 2 else "Platform",
                    status="error" if is_error else "success",
                    error_type="provider_timeout" if is_error else None,
                    latency_ms=latency,
                    time_to_first_token_ms=min(latency, max(80, latency // 4)),
                    usage=TokenUsage(
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        cached_input_tokens=cached,
                    ),
                    trace_id=f"demo-trace-{days_ago:02d}-{index:02d}",
                    span_id=f"span-{index:02d}",
                    session_hash=f"session-{(index + days_ago) % 40:02d}",
                    user_hash=f"user-{(index * 3 + days_ago) % 75:02d}",
                    tags={"region": "us-west", "tier": "pro" if index % 3 else "free"},
                    quality_signals=[
                        QualitySignalCreate(
                            name="task_success",
                            value=round(quality, 3),
                            source="application",
                            evaluator_version="demo-v1",
                        )
                    ],
                )
            )
    return events


def seed_demo(
    session: Session,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> DemoSeedSummary:
    """Idempotently load pricing, telemetry, feedback, budget, and alert examples."""

    observed_now = (now or datetime.now(UTC)).astimezone(UTC)
    _, project = ensure_demo_workspace(session)
    sync_catalog(session, load_catalog(settings.pricing_catalog_path))
    events = generate_demo_events(now=observed_now)
    ingest_batch(
        session,
        project_id=project.id,
        events=events,
        settings=settings,
        now=observed_now,
    )
    existing_feedback = set(
        session.scalars(select(Feedback.event_id).where(Feedback.project_id == project.id)).all()
    )
    for index, event in enumerate(events):
        if index % 3 == 0 and event.event_id not in existing_feedback:
            record_feedback(
                session,
                project_id=project.id,
                payload=FeedbackCreate(
                    event_id=event.event_id,
                    score=-1.0 if event.status == "error" else (0.5 if index % 9 == 0 else 1.0),
                    source="user",
                ),
            )
    if session.scalar(select(func.count(Budget.id)).where(Budget.project_id == project.id)) == 0:
        session.add(
            Budget(
                project_id=project.id,
                name="Monthly production budget",
                period="monthly",
                limit_microusd=25_000_000,
                warning_percent=80,
            )
        )
    rule_count = session.scalar(
        select(func.count(AlertRule.id)).where(AlertRule.project_id == project.id)
    )
    if rule_count == 0:
        create_rule(
            session,
            project.id,
            AlertRuleSpec(
                name="Hourly spend guard",
                metric="total_cost_microusd",
                threshold=150_000,
                window_minutes=60,
                minimum_samples=5,
                channels=["email"],
            ),
        )
        create_rule(
            session,
            project.id,
            AlertRuleSpec(
                name="Production error rate",
                metric="error_rate",
                threshold=0.10,
                window_minutes=60,
                minimum_samples=5,
                channels=["email"],
            ),
        )
    session.flush()
    return DemoSeedSummary(
        project_id=project.id,
        generated_events=len(events),
        stored_requests=int(
            session.scalar(
                select(func.count())
                .select_from(LLMRequest)
                .where(LLMRequest.project_id == project.id)
            )
            or 0
        ),
        feedback_records=int(
            session.scalar(
                select(func.count()).select_from(Feedback).where(Feedback.project_id == project.id)
            )
            or 0
        ),
        ingest_key=DEMO_INGEST_KEY,
    )
