"""Project budget management."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from traceledger.api.dependencies import get_session, require_admin
from traceledger.domain.projects import BudgetCreate, BudgetUpdate, BudgetView
from traceledger.services.budgets import create_budget, delete_budget, list_budgets, update_budget

router = APIRouter(
    prefix="/api/v1/budgets",
    tags=["budgets"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[BudgetView], operation_id="list_budgets")
def budgets(project_id: UUID, session: Session = Depends(get_session)) -> list[BudgetView]:
    return list_budgets(session, project_id)


@router.post(
    "",
    response_model=BudgetView,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_budget",
)
def new_budget(
    project_id: UUID,
    payload: BudgetCreate,
    session: Session = Depends(get_session),
) -> BudgetView:
    return create_budget(session, project_id, payload)


@router.patch("/{budget_id}", response_model=BudgetView, operation_id="update_budget")
def edit_budget(
    budget_id: UUID,
    project_id: UUID,
    payload: BudgetUpdate,
    session: Session = Depends(get_session),
) -> BudgetView:
    return update_budget(session, project_id, budget_id, payload)


@router.delete("/{budget_id}", status_code=status.HTTP_204_NO_CONTENT, operation_id="delete_budget")
def remove_budget(
    budget_id: UUID,
    project_id: UUID,
    session: Session = Depends(get_session),
) -> Response:
    delete_budget(session, project_id, budget_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
