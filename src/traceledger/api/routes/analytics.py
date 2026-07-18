"""Admin-authenticated operational analytics and request drilldowns."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from traceledger.api.dependencies import get_session, require_admin
from traceledger.domain.analytics import (
    AnalyticsFilters,
    BreakdownResponse,
    DimensionsResponse,
    OverviewResponse,
    QualityMetric,
    QualitySource,
    RequestPage,
    RequestView,
    TimeSeriesResponse,
)
from traceledger.services import analytics

router = APIRouter(
    prefix="/api/v1",
    tags=["analytics"],
    dependencies=[Depends(require_admin)],
)


def filters_dependency(
    start: datetime | None = None,
    end: datetime | None = None,
    project_id: UUID | None = None,
    environment: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    feature: str | None = None,
    status: str | None = None,
    bucket: str = "1h",
    quality_metric: QualityMetric = "task_success",
    quality_source: QualitySource = "application",
) -> AnalyticsFilters:
    resolved_end = end or datetime.now(UTC)
    resolved_start = start or resolved_end - timedelta(hours=24)
    return AnalyticsFilters(
        start=resolved_start,
        end=resolved_end,
        project_id=project_id,
        environment=environment,
        provider=provider,
        model=model,
        feature=feature,
        status=status,
        bucket=bucket,
        quality_metric=quality_metric,
        quality_source=quality_source,
    )


Filters = Annotated[AnalyticsFilters, Depends(filters_dependency)]


@router.get("/overview", response_model=OverviewResponse, operation_id="get_overview")
def get_overview(filters: Filters, session: Session = Depends(get_session)) -> OverviewResponse:
    return analytics.overview(session, filters)


@router.get(
    "/analytics/timeseries",
    response_model=TimeSeriesResponse,
    operation_id="get_timeseries",
)
def get_timeseries(filters: Filters, session: Session = Depends(get_session)) -> TimeSeriesResponse:
    return analytics.timeseries(session, filters)


@router.get(
    "/analytics/breakdowns",
    response_model=BreakdownResponse,
    operation_id="get_breakdown",
)
def get_breakdown(
    filters: Filters,
    dimension: str = Query(default="model"),
    limit: int = Query(
        default=analytics.CARDINALITY_DEFAULT_LIMIT,
        ge=1,
        le=analytics.CARDINALITY_MAX_LIMIT,
    ),
    session: Session = Depends(get_session),
) -> BreakdownResponse:
    return analytics.breakdown(session, filters, dimension=dimension, limit=limit)


@router.get(
    "/analytics/model-comparison",
    response_model=BreakdownResponse,
    operation_id="get_model_comparison",
)
def get_model_comparison(
    filters: Filters,
    limit: int = Query(
        default=analytics.CARDINALITY_DEFAULT_LIMIT,
        ge=1,
        le=analytics.CARDINALITY_MAX_LIMIT,
    ),
    session: Session = Depends(get_session),
) -> BreakdownResponse:
    return analytics.model_comparison(session, filters, limit=limit)


@router.get(
    "/analytics/quality-cost",
    response_model=list[dict[str, Any]],
    operation_id="get_quality_cost",
)
def get_quality_cost(
    response: Response,
    filters: Filters,
    limit: int = Query(
        default=analytics.QUALITY_COST_DEFAULT_LIMIT,
        ge=1,
        le=analytics.QUALITY_COST_MAX_LIMIT,
        description="Maximum newest scored requests returned by this bounded endpoint.",
    ),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    page = analytics.quality_cost_page(session, filters, limit=limit)
    response.headers["X-TraceLedger-Result-Limit"] = str(page.limit)
    response.headers["X-TraceLedger-Result-Count"] = str(len(page.items))
    response.headers["X-TraceLedger-Result-Truncated"] = str(page.truncated).lower()
    return page.items


@router.get("/requests", response_model=RequestPage, operation_id="list_requests")
def requests(
    filters: Filters,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    session: Session = Depends(get_session),
) -> RequestPage:
    return analytics.list_requests(session, filters, page=page, page_size=page_size)


@router.get("/requests/{request_id}", response_model=RequestView, operation_id="get_request")
def request_detail(request_id: UUID, session: Session = Depends(get_session)) -> RequestView:
    return analytics.get_request(session, request_id)


@router.get("/dimensions", response_model=DimensionsResponse, operation_id="get_dimensions")
def get_dimensions(
    filters: Filters,
    limit: int = Query(
        default=analytics.CARDINALITY_DEFAULT_LIMIT,
        ge=1,
        le=analytics.CARDINALITY_MAX_LIMIT,
    ),
    session: Session = Depends(get_session),
) -> DimensionsResponse:
    return analytics.dimensions(session, filters, limit=limit)
