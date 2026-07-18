"""Static contracts for the production-shaped local Compose stack."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = ROOT / "compose.yaml"


def _compose() -> dict[str, Any]:
    document = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _service(document: dict[str, Any], name: str) -> dict[str, Any]:
    service = document["services"][name]
    assert isinstance(service, dict)
    return service


def test_stack_has_expected_services_and_pinned_timescale() -> None:
    document = _compose()

    assert set(document["services"]) == {
        "api",
        "dashboard",
        "db",
        "mailpit",
        "migrate",
        "seed",
        "worker",
    }
    assert _service(document, "db")["image"] == "timescale/timescaledb:2.28.2-pg17"
    assert document["name"] == "traceledger"
    assert "traceledger_db" in document["volumes"]


def test_only_expected_loopback_ports_are_published() -> None:
    document = _compose()
    published = {
        name: _service(document, name).get("ports", [])
        for name in ("db", "api", "dashboard", "mailpit")
    }

    assert published == {
        "db": ["127.0.0.1:5433:5432"],
        "api": ["127.0.0.1:8011:8011"],
        "dashboard": ["127.0.0.1:8511:8511"],
        "mailpit": ["127.0.0.1:8025:8025"],
    }
    assert all(
        binding.startswith("127.0.0.1:") for bindings in published.values() for binding in bindings
    )
    assert _service(document, "worker").get("ports") is None
    assert _service(document, "migrate").get("ports") is None
    assert _service(document, "seed").get("ports") is None


def test_migration_and_seed_are_one_shot_startup_gates() -> None:
    document = _compose()
    migrate = _service(document, "migrate")
    seed = _service(document, "seed")
    api = _service(document, "api")

    assert migrate["command"] == ["alembic", "upgrade", "head"]
    assert migrate["restart"] == "no"
    assert migrate["depends_on"]["db"]["condition"] == "service_healthy"

    assert seed["command"] == ["traceledger", "seed-demo"]
    assert seed["restart"] == "no"
    assert seed["depends_on"]["migrate"]["condition"] == "service_completed_successfully"

    assert api["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert api["depends_on"]["seed"]["condition"] == "service_completed_successfully"


def test_processes_reuse_one_locally_built_application_image() -> None:
    document = _compose()
    api = _service(document, "api")

    assert api["image"] == "traceledger-app:local"
    assert "build" in api
    assert api["build"]["dockerfile"] == "Dockerfile"
    for name in ("migrate", "seed", "worker", "dashboard"):
        service = _service(document, name)
        assert service["image"] == api["image"]
        assert service["pull_policy"] == "never"
        assert "build" not in service

    assert _service(document, "worker")["command"] == [
        "python",
        "scripts/start_worker.py",
    ]
    assert _service(document, "dashboard")["command"] == [
        "python",
        "scripts/start_dashboard.py",
    ]


def test_long_running_services_have_health_gated_dependencies() -> None:
    document = _compose()
    worker = _service(document, "worker")
    dashboard = _service(document, "dashboard")

    assert worker["depends_on"]["api"]["condition"] == "service_healthy"
    assert worker["depends_on"]["mailpit"]["condition"] == "service_healthy"
    assert worker["depends_on"]["seed"]["condition"] == "service_completed_successfully"
    assert dashboard["depends_on"]["api"]["condition"] == "service_healthy"
    assert dashboard["depends_on"]["seed"]["condition"] == "service_completed_successfully"


def test_application_services_are_read_only_and_drop_privileges() -> None:
    document = _compose()

    for name in ("migrate", "seed", "api", "worker", "dashboard"):
        service = _service(document, name)
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in service["security_opt"]
        assert any(mount.startswith("/tmp:") for mount in service["tmpfs"])


def test_shared_image_uses_a_non_root_runtime_and_locked_dependency_cache() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "useradd --uid 10001" in dockerfile
    assert "USER traceledger" in dockerfile
    assert dockerfile.rfind("USER traceledger") < dockerfile.rfind(
        'CMD ["python", "scripts/start_api.py"]'
    )
    assert "HEALTHCHECK" in dockerfile
    assert "--mount=type=cache,id=traceledger-uv,target=/tmp/.cache/uv,sharing=locked" in dockerfile
    assert "uv sync --frozen --no-dev --no-editable" in dockerfile
    assert "--no-cache" not in dockerfile


def test_dashboard_uses_only_the_internal_api_boundary() -> None:
    document = _compose()
    dashboard_environment = _service(document, "dashboard")["environment"]

    assert dashboard_environment["TRACELEDGER_API_URL"] == "http://api:8011"
    assert "TRACELEDGER_DATABASE_URL" not in dashboard_environment
    assert "TRACELEDGER_SLACK_WEBHOOK_URL" not in dashboard_environment
    assert "TRACELEDGER_SMTP_HOST" not in dashboard_environment
    assert "TRACELEDGER_SMTP_PASSWORD" not in dashboard_environment


def test_each_process_receives_only_its_required_credentials() -> None:
    document = _compose()
    migrate_environment = _service(document, "migrate")["environment"]
    seed_environment = _service(document, "seed")["environment"]
    api_environment = _service(document, "api")["environment"]
    worker_environment = _service(document, "worker")["environment"]

    for environment in (migrate_environment, seed_environment):
        assert "TRACELEDGER_DATABASE_URL" in environment
        assert "PGPASSWORD" in environment
        assert "TRACELEDGER_ADMIN_TOKEN" not in environment
        assert "TRACELEDGER_SMTP_HOST" not in environment

    assert "TRACELEDGER_ADMIN_TOKEN" in api_environment
    assert "TRACELEDGER_DATABASE_URL" in api_environment
    assert "PGPASSWORD" in api_environment
    assert "TRACELEDGER_SMTP_HOST" not in api_environment

    assert "TRACELEDGER_DATABASE_URL" in worker_environment
    assert "PGPASSWORD" in worker_environment
    assert "TRACELEDGER_SMTP_HOST" in worker_environment
    assert "TRACELEDGER_ADMIN_TOKEN" not in worker_environment


def test_database_password_is_not_interpolated_into_a_url() -> None:
    document = _compose()

    for name in ("migrate", "seed", "api", "worker"):
        environment = _service(document, name)["environment"]
        assert environment["TRACELEDGER_DATABASE_URL"] == (
            "postgresql+psycopg://traceledger@db:5432/traceledger"
        )
        assert environment["PGPASSWORD"] == "${TRACELEDGER_DB_PASSWORD:-traceledger-local}"
