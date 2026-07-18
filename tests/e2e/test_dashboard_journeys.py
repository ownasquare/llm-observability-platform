"""Playwright E2E journeys for the running TraceLedger operations console."""

from __future__ import annotations

import re
from typing import Protocol

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


class E2EServices(Protocol):
    """Structural type for the service-address fixture."""

    dashboard_url: str
    api_url: str


def _open_dashboard(page: Page, services: E2EServices) -> None:
    response = page.goto(services.dashboard_url, wait_until="domcontentloaded")
    assert response is not None
    assert response.ok
    expect(page).to_have_title("TraceLedger", timeout=30_000)
    expect(page.get_by_role("heading", name="Overview", exact=True, level=1)).to_be_visible(
        timeout=30_000
    )


def _navigate(page: Page, destination: str) -> None:
    option = page.get_by_role("radio", name=destination, exact=True)
    expect(option).to_be_attached()
    visible_option = page.get_by_test_id("stRadioOption").filter(has_text=destination)
    expect(visible_option).to_have_count(1)
    visible_option.click()
    expect(page.get_by_role("heading", name=destination, exact=True, level=1)).to_be_visible(
        timeout=20_000
    )


def _assert_browser_clean(browser_errors: list[str]) -> None:
    assert browser_errors == [], "Relevant browser errors:\n" + "\n".join(browser_errors)


def test_app_loads_with_traceledger_identity(
    page: Page,
    e2e_services: E2EServices,
    ready_api: dict[str, str],
    browser_errors: list[str],
) -> None:
    page.set_viewport_size({"width": 1440, "height": 1000})
    _open_dashboard(page, e2e_services)

    assert ready_api["status"] == "ready"
    expect(page.get_by_text("TraceLedger", exact=True)).to_be_visible()
    expect(page.get_by_text("LLM cost, reliability, and quality", exact=True)).to_be_visible()
    expect(page.get_by_text("API connected", exact=True)).to_be_visible()
    expect(page.get_by_role("radiogroup", name="Navigation", exact=True)).to_be_visible()
    _assert_browser_clean(browser_errors)


def test_desktop_navigation_exposes_cost_and_quality_truth(
    page: Page,
    e2e_services: E2EServices,
    ready_api: dict[str, str],
    browser_errors: list[str],
) -> None:
    page.set_viewport_size({"width": 1440, "height": 1000})
    _open_dashboard(page, e2e_services)
    assert ready_api["database"] == "reachable"

    _navigate(page, "Costs")
    expect(
        page.get_by_text(re.compile(r"\d[\d,]* request\(s\).*have no matching price", re.DOTALL))
    ).to_be_visible()
    expect(page.get_by_text("Spend totals exclude that usage.", exact=False)).to_be_visible()
    expect(page.get_by_role("heading", name="Spend over time", exact=True)).to_be_visible()

    _navigate(page, "Quality")
    expect(page.get_by_role("heading", name="Quality trend", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", name="Quality versus cost", exact=True)).to_be_visible()
    expect(page.get_by_text("Quality samples", exact=True)).to_be_visible()
    expect(page.get_by_text("Feedback samples", exact=True)).to_be_visible()
    _assert_browser_clean(browser_errors)


def test_request_detail_discloses_metadata_only_privacy_boundary(
    page: Page,
    e2e_services: E2EServices,
    ready_api: dict[str, str],
    browser_errors: list[str],
) -> None:
    page.set_viewport_size({"width": 1440, "height": 1000})
    _open_dashboard(page, e2e_services)
    assert ready_api["status"] == "ready"

    _navigate(page, "Requests")
    expect(
        page.get_by_text(
            "Inspect attribution without exposing prompt or response content",
            exact=False,
        )
    ).to_be_visible()
    expect(page.get_by_role("heading", name="Request detail", exact=True)).to_be_visible()
    technical_details = page.get_by_text("Technical details", exact=True)
    expect(technical_details).to_be_visible()
    technical_details.click()
    expect(
        page.get_by_text(
            "Prompt and response content are not collected by TraceLedger.",
            exact=True,
        )
    ).to_be_visible()
    _assert_browser_clean(browser_errors)


def test_mobile_overview_fits_without_horizontal_page_overflow(
    page: Page,
    e2e_services: E2EServices,
    ready_api: dict[str, str],
    browser_errors: list[str],
) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    _open_dashboard(page, e2e_services)
    assert ready_api["status"] == "ready"

    viewport = page.evaluate(
        """() => ({
            innerWidth: window.innerWidth,
            innerHeight: window.innerHeight,
            scrollWidth: document.documentElement.scrollWidth,
            clientWidth: document.documentElement.clientWidth,
            bodyScrollWidth: document.body.scrollWidth,
        })"""
    )
    assert viewport["innerWidth"] == 390
    assert viewport["innerHeight"] == 844
    assert viewport["clientWidth"] <= 390
    assert viewport["scrollWidth"] <= 392
    assert viewport["bodyScrollWidth"] <= 392
    expect(page.get_by_role("heading", name="Overview", exact=True, level=1)).to_be_visible()
    expect(page.get_by_text("Tracked spend", exact=True)).to_be_visible()
    _assert_browser_clean(browser_errors)


def test_tablet_overview_keeps_api_connected_content_within_viewport(
    page: Page,
    e2e_services: E2EServices,
    ready_api: dict[str, str],
    browser_errors: list[str],
) -> None:
    page.set_viewport_size({"width": 820, "height": 1180})
    _open_dashboard(page, e2e_services)
    assert ready_api == {"status": "ready", "database": "reachable"}

    viewport = page.evaluate(
        """() => ({
            innerWidth: window.innerWidth,
            innerHeight: window.innerHeight,
            documentWidth: document.documentElement.scrollWidth,
            bodyWidth: document.body.scrollWidth,
        })"""
    )
    assert viewport["innerWidth"] == 820
    assert viewport["innerHeight"] == 1180
    assert viewport["documentWidth"] <= 822
    assert viewport["bodyWidth"] <= 822
    expect(page.get_by_text("API connected", exact=True)).to_be_visible()
    expect(page.get_by_text("Tracked spend", exact=True)).to_be_visible()
    _assert_browser_clean(browser_errors)
