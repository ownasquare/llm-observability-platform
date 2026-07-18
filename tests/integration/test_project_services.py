from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import select

from traceledger.db.models import APIKey, Workspace
from traceledger.db.session import create_database
from traceledger.domain.projects import APIKeyCreate, ProjectCreate
from traceledger.services.projects import (
    AuthenticationError,
    ConflictError,
    authenticate_project_key,
    create_api_key,
    create_project,
    list_api_keys,
    list_projects,
    revoke_api_key,
)


def test_project_and_key_lifecycle_is_secret_safe() -> None:
    database = create_database("sqlite:///:memory:")
    database.create_schema()
    try:
        with database.session() as session:
            project = create_project(
                session,
                ProjectCreate(name="Production copilot", slug="production-copilot"),
            )
            assert {item.slug for item in list_projects(session)} == {"production-copilot"}
            with pytest.raises(ConflictError, match="already exists"):
                create_project(
                    session,
                    ProjectCreate(name="Duplicate", slug="production-copilot"),
                )

            created = create_api_key(
                session,
                project.id,
                APIKeyCreate(name="Ingestion", scopes=["ingest"]),
            )
            authenticated = authenticate_project_key(session, created.plaintext)
            assert authenticated.project_id == project.id
            assert all(
                "plaintext" not in item.model_dump() for item in list_api_keys(session, project.id)
            )

            revoke_api_key(session, project.id, created.id)
            with pytest.raises(AuthenticationError, match="invalid"):
                authenticate_project_key(session, created.plaintext)
    finally:
        database.dispose()


def test_empty_non_demo_store_does_not_create_demo_credentials() -> None:
    database = create_database("sqlite:///:memory:")
    database.create_schema()
    try:
        with database.session() as session:
            assert list_projects(session) == []
            assert session.scalars(select(Workspace)).all() == []

            created = create_project(
                session,
                ProjectCreate(name="First production project", slug="first-production"),
            )

            assert created.slug == "first-production"
            assert {workspace.slug for workspace in session.scalars(select(Workspace)).all()} == {
                "default-workspace"
            }
            assert session.scalars(select(APIKey)).all() == []
    finally:
        database.dispose()


def test_scope_is_enforced() -> None:
    database = create_database("sqlite:///:memory:")
    database.create_schema()
    try:
        with database.session() as session:
            project = create_project(session, ProjectCreate(name="Feedback", slug="feedback"))
            created = create_api_key(
                session,
                project.id,
                APIKeyCreate(name="Feedback only", scopes=["feedback"]),
            )
            with pytest.raises(AuthenticationError, match="invalid"):
                authenticate_project_key(session, created.plaintext, required_scope="ingest")
            assert (
                authenticate_project_key(session, created.plaintext, required_scope="feedback").id
                == created.id
            )
    finally:
        database.dispose()


def test_key_last_used_accounting_is_coarse_and_does_not_flush_each_authentication() -> None:
    database = create_database("sqlite:///:memory:")
    database.create_schema()
    now = datetime(2026, 7, 18, 12, tzinfo=UTC)
    try:
        with database.session() as session:
            project = create_project(session, ProjectCreate(name="Telemetry", slug="telemetry"))
            created = create_api_key(
                session,
                project.id,
                APIKeyCreate(name="Ingestion", scopes=["ingest"]),
            )

            with patch.object(session, "flush", wraps=session.flush) as flush:
                first = authenticate_project_key(session, created.plaintext, now=now)
                second = authenticate_project_key(
                    session,
                    created.plaintext,
                    now=now + timedelta(minutes=1),
                )
                assert flush.call_count == 0
                assert first.last_used_at == second.last_used_at == now

                refreshed = authenticate_project_key(
                    session,
                    created.plaintext,
                    now=now + timedelta(minutes=6),
                )
                assert flush.call_count == 0
                assert refreshed.last_used_at == now + timedelta(minutes=6)
    finally:
        database.dispose()
