"""TraceLedger operational command line."""

from __future__ import annotations

import json
from typing import Annotated
from uuid import UUID

import typer
from alembic.config import Config
from sqlalchemy import text

from alembic import command
from traceledger.config import get_settings
from traceledger.container import Container
from traceledger.demo import seed_demo
from traceledger.domain.projects import APIKeyCreate
from traceledger.logging import configure_logging
from traceledger.services.pricing import load_catalog, sync_catalog
from traceledger.services.projects import (
    create_api_key,
    ensure_default_workspace,
    ensure_demo_workspace,
    list_projects,
)
from traceledger.worker.runner import AlertWorker

app = typer.Typer(
    name="traceledger",
    help="Operate the TraceLedger LLM observability platform.",
    no_args_is_help=True,
)


def _alembic() -> Config:
    return Config("alembic.ini")


@app.command("migrate")
def migrate() -> None:
    """Apply all database migrations."""

    command.upgrade(_alembic(), "head")
    typer.echo("Database migrations are current.")


@app.command("init")
def initialize() -> None:
    """Migrate and create the initial workspace and pricing catalog."""

    migrate()
    settings = get_settings()
    container = Container.build(settings)
    try:
        with container.database.session() as session:
            if settings.demo_mode:
                workspace, project = ensure_demo_workspace(session)
                project_id: str | None = str(project.id)
            else:
                workspace = ensure_default_workspace(session)
                project_id = None
            rates = sync_catalog(session, load_catalog(settings.pricing_catalog_path))
            typer.echo(
                json.dumps(
                    {
                        "workspace_id": str(workspace.id),
                        "project_id": project_id,
                        "pricing_rates": rates,
                    }
                )
            )
    finally:
        container.close()


@app.command("seed-demo")
def seed_demo_command() -> None:
    """Load a deterministic 30-day local telemetry walkthrough."""

    settings = get_settings()
    if not settings.demo_mode:
        raise typer.BadParameter("TRACELEDGER_DEMO_MODE must be true to seed demo data")
    container = Container.build(settings)
    try:
        with container.database.session() as session:
            summary = seed_demo(session, settings)
            typer.echo(
                json.dumps(
                    {
                        "project_id": str(summary.project_id),
                        "generated_events": summary.generated_events,
                        "stored_requests": summary.stored_requests,
                        "feedback_records": summary.feedback_records,
                        "demo_ingest_key": summary.ingest_key,
                    }
                )
            )
    finally:
        container.close()


@app.command("create-key")
def create_key_command(
    project_id: Annotated[UUID, typer.Option("--project-id")],
    name: Annotated[str, typer.Option("--name")] = "Application telemetry",
    scope: Annotated[list[str] | None, typer.Option("--scope")] = None,
) -> None:
    """Create an ingest key and print its secret exactly once."""

    container = Container.build()
    try:
        with container.database.session() as session:
            created = create_api_key(
                session,
                project_id,
                APIKeyCreate(name=name, scopes=scope or ["ingest"]),
            )
            typer.echo(
                json.dumps(
                    {
                        "id": str(created.id),
                        "prefix": created.prefix,
                        "api_key": created.plaintext,
                        "scopes": created.scopes,
                    }
                )
            )
    finally:
        container.close()


@app.command("run-worker")
def run_worker_command() -> None:
    """Run alert evaluation and notification delivery until terminated."""

    container = Container.build()
    try:
        configure_logging(container.settings)
        AlertWorker(container.database, container.settings).run_forever()
    finally:
        container.close()


@app.command("doctor")
def doctor() -> None:
    """Check safe configuration, database connectivity, and project readiness."""

    container = Container.build()
    try:
        with container.database.session() as session:
            session.execute(text("SELECT 1"))
            projects = list_projects(session)
        summary = container.settings.safe_summary()
        summary.update({"database": "reachable", "projects": len(projects)})
        typer.echo(json.dumps(summary, sort_keys=True))
    finally:
        container.close()


if __name__ == "__main__":
    app()
