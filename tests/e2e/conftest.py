"""Shared fixtures for browser journeys against the running TraceLedger demo."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import cast

import httpx
import pytest
from playwright.sync_api import ConsoleMessage, Error, Page


@dataclass(frozen=True, slots=True)
class E2EServices:
    """Addresses for an already-running TraceLedger stack."""

    dashboard_url: str
    api_url: str


@pytest.fixture(scope="session")
def e2e_services() -> E2EServices:
    """Resolve opt-in service overrides while keeping portfolio-demo defaults."""

    return E2EServices(
        dashboard_url=os.getenv(
            "TRACELEDGER_E2E_DASHBOARD_URL",
            "http://127.0.0.1:8511",
        ).rstrip("/"),
        api_url=os.getenv(
            "TRACELEDGER_E2E_API_URL",
            "http://127.0.0.1:8011",
        ).rstrip("/"),
    )


@pytest.fixture(scope="session")
def ready_api(e2e_services: E2EServices) -> dict[str, str]:
    """Fail early with an actionable message when the backing API is not ready."""

    endpoint = f"{e2e_services.api_url}/health/ready"
    try:
        response = httpx.get(endpoint, timeout=10.0)
        response.raise_for_status()
    except httpx.HTTPError as error:
        pytest.fail(f"TraceLedger API is not ready at {endpoint}: {error}", pytrace=False)
    payload = cast(dict[str, str], response.json())
    assert payload == {"status": "ready", "database": "reachable"}
    return payload


@pytest.fixture
def browser_errors(page: Page) -> Iterator[list[str]]:
    """Collect uncaught browser and console errors for explicit journey assertions."""

    errors: list[str] = []

    def capture_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            errors.append(f"console: {message.text}")

    def capture_page_error(error: Error) -> None:
        errors.append(f"page: {error}")

    page.on("console", capture_console)
    page.on("pageerror", capture_page_error)
    yield errors
