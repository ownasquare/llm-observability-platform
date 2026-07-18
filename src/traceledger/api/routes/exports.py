"""Bounded CSV export endpoint."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from traceledger.api.dependencies import get_session, require_admin
from traceledger.api.routes.analytics import filters_dependency
from traceledger.db.models import AuditEvent
from traceledger.domain.analytics import AnalyticsFilters
from traceledger.services.exports import REQUEST_EXPORT_LIMIT, requests_csv

router = APIRouter(
    prefix="/api/v1/exports",
    tags=["exports"],
    dependencies=[Depends(require_admin)],
)

Filters = Annotated[AnalyticsFilters, Depends(filters_dependency)]


@router.get("/requests.csv", operation_id="export_requests_csv")
def export_requests(filters: Filters, session: Session = Depends(get_session)) -> Response:
    export = requests_csv(session, filters, limit=REQUEST_EXPORT_LIMIT)
    session.add(
        AuditEvent(
            project_id=filters.project_id,
            action="requests.exported",
            actor_type="admin",
            details={
                "format": "csv",
                "start": str(filters.start),
                "end": str(filters.end),
                "limit": export.limit,
                "result_count": export.result_count,
                "truncated": export.truncated,
            },
        )
    )
    return Response(
        export.content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=traceledger-requests.csv",
            "X-TraceLedger-Result-Limit": str(export.limit),
            "X-TraceLedger-Result-Count": str(export.result_count),
            "X-TraceLedger-Result-Truncated": str(export.truncated).lower(),
        },
    )
