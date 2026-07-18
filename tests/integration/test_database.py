from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from sqlalchemy import inspect, select, text

from alembic import command
from traceledger.config import get_settings
from traceledger.db.models import LLMRequest, Project, Workspace
from traceledger.db.session import create_database

EXPECTED_TABLES = {
    "workspaces",
    "projects",
    "api_keys",
    "ingest_receipts",
    "llm_requests",
    "quality_signals",
    "feedback",
    "pricing_rates",
    "budgets",
    "alert_rules",
    "alert_incidents",
    "alert_deliveries",
    "audit_events",
}
EXPECTED_VIEWS = {"llm_metrics_5m", "llm_metrics_1h", "llm_metrics_1d"}


def _config() -> Config:
    return Config(str(Path(__file__).parents[2] / "alembic.ini"))


def test_sqlite_migration_creates_complete_portable_schema(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "traceledger.db"
    monkeypatch.setenv("TRACELEDGER_DATABASE_URL", f"sqlite:///{database_path}")
    get_settings.cache_clear()
    try:
        command.upgrade(_config(), "head")
        command.check(_config())

        database = create_database(f"sqlite:///{database_path}")
        inspector = inspect(database.engine)
        assert set(inspector.get_table_names()) >= EXPECTED_TABLES
        assert set(inspector.get_view_names()) >= EXPECTED_VIEWS

        primary_key = inspector.get_pk_constraint("llm_requests")
        assert primary_key["constrained_columns"] == ["started_at", "id"]
        api_key_columns = {column["name"] for column in inspector.get_columns("api_keys")}
        assert {"prefix", "key_hash"} <= api_key_columns
        assert not {"secret", "raw_key", "webhook_url", "smtp_password"} & api_key_columns

        with database.session() as session:
            session.add(
                LLMRequest(
                    started_at=datetime(2026, 7, 18, 12, 3, tzinfo=UTC),
                    id=uuid4(),
                    event_id=uuid4(),
                    project_id=uuid4(),
                    provider="openai",
                    model="gpt-4.1-mini",
                    operation="chat",
                    environment="test",
                    status="success",
                    input_tokens=10,
                    output_tokens=5,
                    total_tokens=15,
                    calculated_cost_microusd=7,
                    pricing_status="priced",
                )
            )
        with database.session() as session:
            aggregate = session.execute(
                text("SELECT request_count, total_tokens, cost_microusd FROM llm_metrics_5m")
            ).one()
        assert tuple(aggregate) == (1, 15, 7)
        database.dispose()

        command.downgrade(_config(), "base")
        downgraded = create_database(f"sqlite:///{database_path}")
        assert not (set(inspect(downgraded.engine).get_table_names()) & EXPECTED_TABLES)
        downgraded.dispose()
    finally:
        get_settings.cache_clear()


def test_database_transaction_and_utc_round_trip() -> None:
    database = create_database("sqlite://")
    database.create_schema()
    workspace_id = uuid4()
    project_id = uuid4()
    created_at = datetime(2026, 7, 18, 12, tzinfo=UTC)

    with database.session() as session:
        session.add(
            Workspace(id=workspace_id, name="Example", slug="example", created_at=created_at)
        )
        session.add(
            Project(
                id=project_id,
                workspace_id=workspace_id,
                name="Production",
                slug="production",
                created_at=created_at,
            )
        )

    with database.session() as session:
        project = session.scalar(select(Project).where(Project.id == project_id))

    assert project is not None
    assert project.created_at == created_at
    assert project.created_at.tzinfo == UTC
    database.dispose()


def test_postgresql_offline_migration_contains_timescale_contract(monkeypatch, capsys) -> None:
    monkeypatch.setenv("TRACELEDGER_DATABASE_URL", "postgresql+psycopg://localhost/traceledger")
    get_settings.cache_clear()
    try:
        command.upgrade(_config(), "head", sql=True)
        migration_sql = capsys.readouterr().out
    finally:
        get_settings.cache_clear()

    assert "CREATE EXTENSION IF NOT EXISTS timescaledb" in migration_sql
    assert "create_hypertable" in migration_sql
    assert "by_range('started_at', INTERVAL '1 day')" in migration_sql
    assert "llm_metrics_5m" in migration_sql
    assert "llm_metrics_1h" in migration_sql
    assert "llm_metrics_1d" in migration_sql
