"""Admin-authenticated project and ingest-key management."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from traceledger.api.dependencies import get_session, require_admin
from traceledger.domain.projects import (
    APIKeyCreate,
    APIKeyCreated,
    APIKeyView,
    ProjectCreate,
    ProjectView,
)
from traceledger.services.projects import (
    create_api_key,
    create_project,
    list_api_keys,
    list_projects,
    revoke_api_key,
)

router = APIRouter(
    prefix="/api/v1/projects",
    tags=["projects"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=list[ProjectView], operation_id="list_projects")
def projects(session: Session = Depends(get_session)) -> list[ProjectView]:
    return list_projects(session)


@router.post(
    "",
    response_model=ProjectView,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_project",
)
def new_project(payload: ProjectCreate, session: Session = Depends(get_session)) -> ProjectView:
    return create_project(session, payload)


@router.get("/{project_id}/keys", response_model=list[APIKeyView], operation_id="list_project_keys")
def keys(project_id: UUID, session: Session = Depends(get_session)) -> list[APIKeyView]:
    return list_api_keys(session, project_id)


@router.post(
    "/{project_id}/keys",
    response_model=APIKeyCreated,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_project_key",
)
def new_key(
    project_id: UUID,
    payload: APIKeyCreate,
    session: Session = Depends(get_session),
) -> APIKeyCreated:
    return create_api_key(session, project_id, payload)


@router.post(
    "/{project_id}/keys/{key_id}/revoke",
    response_model=APIKeyView,
    operation_id="revoke_project_key",
)
def revoke_key(
    project_id: UUID,
    key_id: UUID,
    session: Session = Depends(get_session),
) -> APIKeyView:
    return revoke_api_key(session, project_id, key_id)
