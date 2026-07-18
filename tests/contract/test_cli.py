from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from traceledger.cli import app
from traceledger.config import get_settings


def configure_database(monkeypatch, path: Path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TRACELEDGER_DATABASE_URL", f"sqlite:///{path}")
    monkeypatch.setenv("TRACELEDGER_ENVIRONMENT", "test")
    monkeypatch.setenv("TRACELEDGER_DEMO_MODE", "true")
    get_settings.cache_clear()


def test_migrate_seed_doctor_and_create_key(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    database_path = tmp_path / "nested" / "traceledger.db"
    configure_database(monkeypatch, database_path)
    runner = CliRunner()

    migrated = runner.invoke(app, ["migrate"])
    assert migrated.exit_code == 0, migrated.output
    assert database_path.exists()

    seeded = runner.invoke(app, ["seed-demo"])
    assert seeded.exit_code == 0, seeded.output
    seed_payload = json.loads(seeded.output.strip().splitlines()[-1])
    assert seed_payload["stored_requests"] >= 400
    assert seed_payload["feedback_records"] > 100

    diagnosed = runner.invoke(app, ["doctor"])
    assert diagnosed.exit_code == 0, diagnosed.output
    assert json.loads(diagnosed.output)["database"] == "reachable"

    created = runner.invoke(
        app,
        [
            "create-key",
            "--project-id",
            seed_payload["project_id"],
            "--name",
            "CLI telemetry",
            "--scope",
            "ingest",
        ],
    )
    assert created.exit_code == 0, created.output
    key_payload = json.loads(created.output)
    assert key_payload["api_key"].startswith("tlk_")
    assert key_payload["scopes"] == ["ingest"]

    get_settings.cache_clear()
