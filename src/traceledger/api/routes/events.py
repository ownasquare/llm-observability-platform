"""Project-key-authenticated event and feedback ingestion."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from traceledger.api.dependencies import (
    get_container,
    get_session,
    require_feedback_key,
    require_project_key,
)
from traceledger.config import Settings
from traceledger.container import Container
from traceledger.db.models import APIKey
from traceledger.domain.events import (
    BatchReceipt,
    EventBatchCreate,
    EventReceipt,
    FeedbackCreate,
    LLMEventCreate,
)
from traceledger.services.ingestion import ingest_batch, ingest_event, record_feedback

router = APIRouter(prefix="/api/v1", tags=["ingestion"])


def _settings(container: Container = Depends(get_container)) -> Settings:
    return container.settings


@router.post("/events", response_model=EventReceipt, operation_id="ingest_event")
def create_event(
    payload: LLMEventCreate,
    key: APIKey = Depends(require_project_key),
    session: Session = Depends(get_session),
    settings: Settings = Depends(_settings),
) -> EventReceipt:
    return ingest_event(
        session,
        project_id=key.project_id,
        event=payload,
        settings=settings,
    )


@router.post("/events/batch", response_model=BatchReceipt, operation_id="ingest_event_batch")
def create_event_batch(
    payload: EventBatchCreate,
    key: APIKey = Depends(require_project_key),
    session: Session = Depends(get_session),
    settings: Settings = Depends(_settings),
) -> BatchReceipt:
    return ingest_batch(
        session,
        project_id=key.project_id,
        events=payload.events,
        settings=settings,
    )


@router.post("/feedback", operation_id="record_feedback")
def create_feedback(
    payload: FeedbackCreate,
    key: APIKey = Depends(require_feedback_key),
    session: Session = Depends(get_session),
) -> dict[str, str | float]:
    record = record_feedback(session, project_id=key.project_id, payload=payload)
    return {"id": str(record.id), "event_id": str(record.event_id), "score": record.score}
