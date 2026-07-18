"""Alert rule, incident, and delivery management."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from traceledger.api.dependencies import get_container, get_session, require_admin
from traceledger.container import Container
from traceledger.domain.alerts import (
    AlertRulePage,
    AlertRuleSpec,
    AlertRuleView,
    DeliveryPage,
    IncidentPage,
    IncidentView,
)
from traceledger.services import alerts

router = APIRouter(
    prefix="/api/v1",
    tags=["alerts"],
    dependencies=[Depends(require_admin)],
)


@router.get("/alerts", response_model=AlertRulePage, operation_id="list_alert_rules")
def rules(
    project_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
) -> AlertRulePage:
    return alerts.list_rules(session, project_id, page=page, page_size=page_size)


@router.post(
    "/alerts",
    response_model=AlertRuleView,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_alert_rule",
)
def new_rule(
    project_id: UUID,
    payload: AlertRuleSpec,
    session: Session = Depends(get_session),
) -> AlertRuleView:
    return alerts.create_rule(session, project_id, payload)


@router.post("/alerts/{rule_id}/enable", response_model=AlertRuleView, operation_id="enable_alert")
def enable_rule(
    rule_id: UUID,
    project_id: UUID,
    session: Session = Depends(get_session),
) -> AlertRuleView:
    return alerts.set_rule_enabled(session, project_id, rule_id, enabled=True)


@router.post(
    "/alerts/{rule_id}/disable",
    response_model=AlertRuleView,
    operation_id="disable_alert",
)
def disable_rule(
    rule_id: UUID,
    project_id: UUID,
    session: Session = Depends(get_session),
) -> AlertRuleView:
    return alerts.set_rule_enabled(session, project_id, rule_id, enabled=False)


@router.post("/alerts/test", operation_id="test_alert_channels")
def test_rule_channels(
    payload: AlertRuleSpec,
    container: Container = Depends(get_container),
) -> dict[str, dict[str, Any]]:
    results = alerts.test_channels(container.settings, payload)
    return {
        channel: {
            "status": result.status,
            "classification": result.classification,
            "sanitized_error": result.sanitized_error,
        }
        for channel, result in results.items()
    }


@router.get("/incidents", response_model=IncidentPage, operation_id="list_incidents")
def incidents(
    project_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
) -> IncidentPage:
    return alerts.list_incidents(session, project_id, page=page, page_size=page_size)


@router.post(
    "/incidents/{incident_id}/acknowledge",
    response_model=IncidentView,
    operation_id="acknowledge_incident",
)
def acknowledge(
    incident_id: UUID,
    project_id: UUID,
    session: Session = Depends(get_session),
) -> IncidentView:
    return alerts.acknowledge_incident(session, project_id, incident_id)


@router.get(
    "/notification-deliveries",
    response_model=DeliveryPage,
    operation_id="list_notification_deliveries",
)
def deliveries(
    project_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
    session: Session = Depends(get_session),
) -> DeliveryPage:
    return alerts.list_deliveries(session, project_id, page=page, page_size=page_size)
