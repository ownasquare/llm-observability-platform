"""Liveness, readiness, and Prometheus endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.orm import Session

from traceledger.api.dependencies import get_session

router = APIRouter(tags=["system"])


@router.get("/health/live", operation_id="health_live")
def live() -> dict[str, str]:
    return {"status": "ok", "service": "traceledger-api"}


@router.get("/health/ready", operation_id="health_ready")
def ready(session: Session = Depends(get_session)) -> dict[str, str]:
    session.execute(text("SELECT 1"))
    return {"status": "ready", "database": "reachable"}


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
