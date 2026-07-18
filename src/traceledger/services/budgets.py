"""Project-scoped budget policy management."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from traceledger.db.models import AuditEvent, Budget
from traceledger.domain.projects import BudgetCreate, BudgetUpdate, BudgetView
from traceledger.services.projects import NotFoundError, get_project


def list_budgets(session: Session, project_id: UUID) -> list[BudgetView]:
    get_project(session, project_id)
    records = session.scalars(
        select(Budget).where(Budget.project_id == project_id).order_by(Budget.created_at.desc())
    ).all()
    return [BudgetView.from_record(record) for record in records]


def create_budget(session: Session, project_id: UUID, payload: BudgetCreate) -> BudgetView:
    get_project(session, project_id)
    record = Budget(project_id=project_id, **payload.model_dump())
    session.add(record)
    session.flush()
    session.add(
        AuditEvent(
            project_id=project_id,
            action="budget.created",
            actor_type="admin",
            details={"name": record.name, "period": record.period},
        )
    )
    return BudgetView.from_record(record)


def update_budget(
    session: Session,
    project_id: UUID,
    budget_id: UUID,
    payload: BudgetUpdate,
) -> BudgetView:
    record = session.scalar(
        select(Budget).where(Budget.id == budget_id, Budget.project_id == project_id)
    )
    if record is None:
        raise NotFoundError("budget not found")
    updates = payload.model_dump(exclude_none=True)
    for field, value in updates.items():
        setattr(record, field, value)
    session.flush()
    session.add(
        AuditEvent(
            project_id=project_id,
            action="budget.updated",
            actor_type="admin",
            details={"budget_id": str(record.id), "fields": sorted(updates)},
        )
    )
    return BudgetView.from_record(record)


def delete_budget(session: Session, project_id: UUID, budget_id: UUID) -> None:
    record = session.scalar(
        select(Budget).where(Budget.id == budget_id, Budget.project_id == project_id)
    )
    if record is None:
        raise NotFoundError("budget not found")
    session.delete(record)
    session.add(
        AuditEvent(
            project_id=project_id,
            action="budget.deleted",
            actor_type="admin",
            details={"budget_id": str(budget_id), "name": record.name},
        )
    )
    session.flush()
