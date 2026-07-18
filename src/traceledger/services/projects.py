"""Workspace, project, and one-time API key management."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from traceledger.auth.api_keys import api_key_prefix, generate_api_key, hash_api_key, verify_api_key
from traceledger.db.models import APIKey, AuditEvent, Project, Workspace
from traceledger.domain.projects import (
    APIKeyCreate,
    APIKeyCreated,
    APIKeyView,
    ProjectCreate,
    ProjectView,
)

DEMO_WORKSPACE_SLUG = "demo-workspace"
DEMO_PROJECT_SLUG = "customer-support"
DEMO_INGEST_KEY = "tlk_demoloca_traceledger-demo-ingest-key"
DEFAULT_WORKSPACE_SLUG = "default-workspace"
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)


class NotFoundError(LookupError):
    """Requested resource is absent inside the active workspace."""


class ConflictError(RuntimeError):
    """Requested state conflicts with an existing unique resource."""


class AuthenticationError(PermissionError):
    """Presented project credential is invalid or unauthorized."""


def ensure_demo_workspace(session: Session) -> tuple[Workspace, Project]:
    """Idempotently create the credential-free local product walkthrough."""

    workspace = session.scalar(select(Workspace).where(Workspace.slug == DEMO_WORKSPACE_SLUG))
    if workspace is None:
        workspace = Workspace(name="TraceLedger Demo", slug=DEMO_WORKSPACE_SLUG)
        session.add(workspace)
        session.flush()
    project = session.scalar(
        select(Project).where(
            Project.workspace_id == workspace.id,
            Project.slug == DEMO_PROJECT_SLUG,
        )
    )
    if project is None:
        project = Project(
            workspace_id=workspace.id,
            name="Customer support",
            slug=DEMO_PROJECT_SLUG,
            description="Deterministic production-telemetry walkthrough",
        )
        session.add(project)
        session.flush()
    prefix = api_key_prefix(DEMO_INGEST_KEY)
    assert prefix is not None
    key = session.scalar(select(APIKey).where(APIKey.prefix == prefix))
    if key is None:
        session.add(
            APIKey(
                project_id=project.id,
                name="Local demo ingest key",
                prefix=prefix,
                key_hash=hash_api_key(DEMO_INGEST_KEY),
                scopes=["ingest", "feedback"],
            )
        )
    return workspace, project


def ensure_default_workspace(session: Session) -> Workspace:
    """Create the neutral primary workspace without demo projects or credentials."""

    workspace = session.scalar(select(Workspace).order_by(Workspace.created_at).limit(1))
    if workspace is None:
        workspace = Workspace(name="TraceLedger Workspace", slug=DEFAULT_WORKSPACE_SLUG)
        session.add(workspace)
        session.flush()
    return workspace


def list_projects(session: Session, workspace_id: UUID | None = None) -> list[ProjectView]:
    if workspace_id is None:
        workspace = session.scalar(select(Workspace).order_by(Workspace.created_at).limit(1))
        if workspace is None:
            return []
        target_id = workspace.id
    else:
        target_id = workspace_id
    records = session.scalars(
        select(Project)
        .where(Project.workspace_id == target_id, Project.archived_at.is_(None))
        .order_by(Project.name)
    ).all()
    return [ProjectView.from_record(record) for record in records]


def create_project(session: Session, payload: ProjectCreate) -> ProjectView:
    workspace = ensure_default_workspace(session)
    record = Project(workspace_id=workspace.id, **payload.model_dump())
    savepoint = session.begin_nested()
    session.add(record)
    try:
        session.flush()
    except IntegrityError as exc:
        savepoint.rollback()
        raise ConflictError(f"project slug '{payload.slug}' already exists") from exc
    else:
        savepoint.commit()
    session.add(
        AuditEvent(
            project_id=record.id,
            action="project.created",
            actor_type="admin",
            details={"slug": record.slug},
        )
    )
    return ProjectView.from_record(record)


def get_project(session: Session, project_id: UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None or project.archived_at is not None:
        raise NotFoundError("project not found")
    return project


def list_api_keys(session: Session, project_id: UUID) -> list[APIKeyView]:
    get_project(session, project_id)
    records = session.scalars(
        select(APIKey).where(APIKey.project_id == project_id).order_by(APIKey.created_at.desc())
    ).all()
    return [APIKeyView.from_record(record) for record in records]


def create_api_key(session: Session, project_id: UUID, payload: APIKeyCreate) -> APIKeyCreated:
    get_project(session, project_id)
    generated = generate_api_key()
    record = APIKey(
        project_id=project_id,
        name=payload.name,
        prefix=generated.prefix,
        key_hash=generated.digest,
        scopes=sorted(set(payload.scopes)),
    )
    session.add(record)
    session.flush()
    session.add(
        AuditEvent(
            project_id=project_id,
            action="api_key.created",
            actor_type="admin",
            actor_key_prefix=record.prefix,
            details={"name": record.name, "scopes": record.scopes},
        )
    )
    return APIKeyCreated(
        **APIKeyView.from_record(record).model_dump(),
        plaintext=generated.plaintext,
    )


def revoke_api_key(session: Session, project_id: UUID, key_id: UUID) -> APIKeyView:
    record = session.scalar(
        select(APIKey).where(APIKey.id == key_id, APIKey.project_id == project_id)
    )
    if record is None:
        raise NotFoundError("API key not found")
    if record.revoked_at is None:
        record.revoked_at = datetime.now(UTC)
        session.add(
            AuditEvent(
                project_id=project_id,
                action="api_key.revoked",
                actor_type="admin",
                actor_key_prefix=record.prefix,
                details={"name": record.name},
            )
        )
    session.flush()
    return APIKeyView.from_record(record)


def authenticate_project_key(
    session: Session,
    plaintext: str,
    *,
    required_scope: str = "ingest",
    now: datetime | None = None,
) -> APIKey:
    prefix = api_key_prefix(plaintext)
    if prefix is None:
        raise AuthenticationError("invalid project API key")
    record = session.scalar(select(APIKey).where(APIKey.prefix == prefix))
    if (
        record is None
        or record.revoked_at is not None
        or required_scope not in record.scopes
        or not verify_api_key(plaintext, record.key_hash)
    ):
        raise AuthenticationError("invalid project API key")
    observed_at = now or datetime.now(UTC)
    if record.last_used_at is None or record.last_used_at < observed_at - LAST_USED_WRITE_INTERVAL:
        # Best-effort, coarse accounting: the surrounding request transaction may persist this
        # update, but authentication never flushes a shared key row on every ingestion request.
        record.last_used_at = observed_at
    return record
