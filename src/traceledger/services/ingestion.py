"""Transactional, idempotent telemetry and feedback ingestion."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from traceledger.config import Settings
from traceledger.db.models import Feedback, IngestReceipt, LLMRequest, QualitySignal
from traceledger.domain.events import (
    BatchReceipt,
    EventReceipt,
    FeedbackCreate,
    LLMEventCreate,
)
from traceledger.domain.pricing import TokenUsage as PricingTokenUsage
from traceledger.services.pricing import attribute_cost


class IngestionError(ValueError):
    """A stable, caller-safe rejection reason."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _validate_ingest_window(event: LLMEventCreate, settings: Settings, now: datetime) -> None:
    if event.started_at > now + timedelta(seconds=settings.ingest_max_future_seconds):
        raise IngestionError("timestamp_in_future", "started_at exceeds the future-time allowance")
    if event.started_at < now - timedelta(days=settings.ingest_max_backfill_days):
        raise IngestionError(
            "backfill_too_old", "started_at exceeds the configured backfill window"
        )


def _existing_receipt(session: Session, event_id: UUID, *, project_id: UUID) -> EventReceipt | None:
    claim = session.get(IngestReceipt, event_id)
    if claim is None:
        return None
    if claim.project_id != project_id:
        raise IngestionError("event_id_conflict", "event_id is already owned by another project")
    request = session.scalar(select(LLMRequest).where(LLMRequest.event_id == event_id).limit(1))
    return EventReceipt(
        event_id=event_id,
        status="duplicate",
        request_id=claim.request_row_id,
        pricing_status=request.pricing_status if request is not None else None,
    )


def ingest_event(
    session: Session,
    *,
    project_id: UUID,
    event: LLMEventCreate,
    settings: Settings,
    now: datetime | None = None,
) -> EventReceipt:
    """Persist one event or return its prior receipt without double counting."""

    existing = _existing_receipt(session, event.event_id, project_id=project_id)
    if existing is not None:
        return existing
    observed_now = now or datetime.now(UTC)
    _validate_ingest_window(event, settings, observed_now)
    request_id = uuid4()
    claim = IngestReceipt(
        event_id=event.event_id,
        project_id=project_id,
        schema_version=event.schema_version,
        request_row_id=request_id,
    )
    savepoint = session.begin_nested()
    session.add(claim)
    try:
        session.flush()
    except IntegrityError:
        savepoint.rollback()
        duplicate = _existing_receipt(session, event.event_id, project_id=project_id)
        if duplicate is None:
            raise
        return duplicate
    else:
        savepoint.commit()

    usage = PricingTokenUsage(
        input_tokens=event.usage.input_tokens,
        output_tokens=event.usage.output_tokens,
        cached_input_tokens=event.usage.cached_input_tokens,
        reasoning_tokens=event.usage.reasoning_tokens,
        total_tokens=event.usage.total_tokens,
    )
    cost = attribute_cost(
        session,
        provider=event.provider,
        model=event.model,
        at=event.started_at,
        usage=usage,
        provider_cost_microusd=event.provider_cost_microusd,
    )
    record = LLMRequest(
        id=request_id,
        event_id=event.event_id,
        project_id=project_id,
        started_at=event.started_at,
        ended_at=event.ended_at,
        provider=event.provider.lower(),
        model=event.model,
        operation=event.operation,
        environment=event.environment,
        feature=event.feature,
        team=event.team,
        status=event.status,
        error_category=event.error_type,
        input_tokens=event.usage.input_tokens,
        output_tokens=event.usage.output_tokens,
        cached_input_tokens=event.usage.cached_input_tokens,
        reasoning_tokens=event.usage.reasoning_tokens,
        total_tokens=event.usage.total_tokens or 0,
        latency_ms=event.latency_ms,
        ttft_ms=event.time_to_first_token_ms,
        trace_id=event.trace_id,
        span_id=event.span_id,
        parent_span_id=event.parent_span_id,
        session_hash=event.session_hash,
        user_hash=event.user_hash,
        prompt_hash=event.prompt_hash,
        response_hash=event.response_hash,
        tags=event.tags,
        provider_cost_microusd=cost.provider_cost_microusd,
        calculated_cost_microusd=cost.calculated_cost_microusd,
        pricing_status=cost.pricing_status,
        pricing_rate_id=cost.pricing_rate_id,
    )
    session.add(record)
    for signal in event.quality_signals:
        session.add(
            QualitySignal(
                event_id=event.event_id,
                project_id=project_id,
                metric=signal.name,
                score=signal.value,
                source=signal.source,
                evaluator_version=signal.evaluator_version,
            )
        )
    session.flush()
    return EventReceipt(
        event_id=event.event_id,
        status="accepted",
        request_id=request_id,
        pricing_status=cost.pricing_status,
    )


def ingest_batch(
    session: Session,
    *,
    project_id: UUID,
    events: list[LLMEventCreate],
    settings: Settings,
    now: datetime | None = None,
) -> BatchReceipt:
    """Ingest a bounded batch while reporting each domain-level rejection."""

    if not events or len(events) > settings.ingest_max_batch_size:
        raise IngestionError(
            "batch_size_invalid",
            f"batch must contain between 1 and {settings.ingest_max_batch_size} events",
        )
    receipts: list[EventReceipt] = []
    for event in events:
        try:
            with session.begin_nested():
                receipt = ingest_event(
                    session,
                    project_id=project_id,
                    event=event,
                    settings=settings,
                    now=now,
                )
        except IngestionError as exc:
            receipt = EventReceipt(
                event_id=event.event_id,
                status="rejected",
                error_code=exc.code,
                error_message=str(exc),
            )
        receipts.append(receipt)
    return BatchReceipt(
        accepted=sum(item.status == "accepted" for item in receipts),
        duplicates=sum(item.status == "duplicate" for item in receipts),
        rejected=sum(item.status == "rejected" for item in receipts),
        receipts=receipts,
    )


def record_feedback(
    session: Session,
    *,
    project_id: UUID,
    payload: FeedbackCreate,
) -> Feedback:
    """Attach feedback only to an event owned by the authenticated project."""

    claim = session.get(IngestReceipt, payload.event_id)
    if claim is None or claim.project_id != project_id:
        raise IngestionError("event_not_found", "event was not found for this project")
    record = Feedback(
        event_id=payload.event_id,
        project_id=project_id,
        score=payload.score,
        label=payload.source,
        note=payload.comment,
        created_at=payload.recorded_at,
    )
    session.add(record)
    session.flush()
    return record
