.DEFAULT_GOAL := help

.PHONY: help sync lock test coverage contract lint format typecheck security build check \
	migrate seed doctor api ui worker demo compose-config compose-up compose-down \
	compose-ps compose-logs test-timescale test-e2e

help:
	@echo "sync             Install the locked runtime and development environment"
	@echo "test             Run deterministic tests (external suites excluded by markers)"
	@echo "check            Run the complete deterministic quality gate"
	@echo "migrate          Apply database migrations"
	@echo "seed             Load deterministic portfolio demo data"
	@echo "api              Start FastAPI on 127.0.0.1:8011"
	@echo "ui               Start Streamlit on 127.0.0.1:8511"
	@echo "worker           Start the alert worker"
	@echo "demo             Build and start the Timescale-backed local demo"
	@echo "compose-down     Stop the demo without deleting its database volume"

sync:
	uv sync --all-groups --frozen

lock:
	uv lock

test:
	uv run pytest -q

coverage:
	uv run pytest -q --cov=traceledger --cov-branch --cov-report=term-missing

contract:
	uv run pytest -q tests/contract

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy src

security:
	uv run bandit -q -c pyproject.toml -r src scripts
	uv run pip-audit

build:
	uv build

check: lint typecheck security coverage build

migrate:
	uv run alembic upgrade head

seed:
	uv run traceledger seed-demo

doctor:
	uv run traceledger doctor

api:
	uv run python scripts/start_api.py

ui:
	uv run python scripts/start_dashboard.py

worker:
	uv run python scripts/start_worker.py

compose-config:
	docker compose config --quiet

compose-up:
	docker compose up --build -d

demo: compose-config compose-up
	python3 scripts/wait_for_http.py http://127.0.0.1:8011/health/ready --timeout 120
	python3 scripts/wait_for_http.py http://127.0.0.1:8511/_stcore/health --timeout 120
	@echo "TraceLedger: http://127.0.0.1:8511"
	@echo "API docs:    http://127.0.0.1:8011/docs"
	@echo "Mailpit:     http://127.0.0.1:8025"

compose-down:
	docker compose down --remove-orphans

compose-ps:
	docker compose ps

compose-logs:
	docker compose logs --tail=200

test-timescale:
	TRACELEDGER_RUN_TIMESCALE_TESTS=true TRACELEDGER_TEST_DATABASE_URL="postgresql+psycopg://traceledger:traceledger-local@127.0.0.1:5433/traceledger" uv run pytest -q -m timescale tests/integration/test_timescale.py

test-e2e:
	uv run pytest -q -m e2e tests/e2e
