"""Streamlit AppTest journeys for the TraceLedger work app."""

from __future__ import annotations

from collections.abc import Callable

from streamlit.testing.v1 import AppTest

from tests.dashboard.conftest import FakeDashboardClient, overview_record
from traceledger.dashboard.client import DashboardApiError


def _visible_text(app: AppTest) -> str:
    collections = (
        app.title,
        app.header,
        app.subheader,
        app.markdown,
        app.caption,
        app.info,
        app.warning,
        app.error,
        app.success,
        app.code,
    )
    return "\n".join(str(element.value) for group in collections for element in group)


def _navigation(app: AppTest):  # type: ignore[no-untyped-def]
    return next(radio for radio in app.radio if radio.label == "Navigation")


def _go(app: AppTest, page: str) -> AppTest:
    _navigation(app).set_value(page)
    return app.run()


def _text_input(app: AppTest, label: str):  # type: ignore[no-untyped-def]
    return next(item for item in app.text_input if item.label == label)


def _button(app: AppTest, label: str):  # type: ignore[no-untyped-def]
    return next(item for item in app.button if item.label == label)


def test_overview_renders_global_navigation_metrics_and_unpriced_disclosure(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    app = run_app(fake_client)

    assert not app.exception
    assert [title.value for title in app.title] == ["Overview"]
    assert _navigation(app).options == [
        "Get started",
        "Overview",
        "Costs",
        "Requests",
        "Performance",
        "Quality",
        "Alerts",
        "Settings",
    ]
    assert [metric.label for metric in app.metric][:5] == [
        "Tracked spend",
        "Requests",
        "P95 latency",
        "Error rate",
        "Feedback",
    ]
    text = _visible_text(app)
    assert "have no matching price" in text
    assert "Model contribution" in text
    assert any(expander.label == "Details" for expander in app.expander)


def test_environment_filter_persists_and_reaches_every_analytics_call(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    app = run_app(fake_client)
    environment = next(item for item in app.selectbox if item.label == "Environment")
    environment.set_value("staging")
    app = app.run()

    assert not app.exception
    assert app.session_state["environment_filter"] == "staging"
    assert fake_client.overview_calls[-1]["environment"] == "staging"


def test_requests_page_keeps_trace_and_pricing_provenance_in_details(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    app = _go(run_app(fake_client), "Requests")

    text = _visible_text(app)
    assert not app.exception
    assert "Request detail" in text
    assert "Prompt and response content are not collected" in text
    assert any(expander.label == "Technical details" for expander in app.expander)
    assert any(selectbox.label == "Inspect request" for selectbox in app.selectbox)


def test_quality_page_distinguishes_missing_feedback_from_zero(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    fake_client.quality_points = []
    overview = overview_record()
    fake_client.overview_response = overview.model_copy(
        update={
            "current": overview.current.model_copy(
                update={"feedback_score": None, "feedback_sample_size": 0}
            )
        }
    )
    app = _go(run_app(fake_client), "Quality")

    text = _visible_text(app)
    assert not app.exception
    assert "No quality or feedback yet" in text
    feedback = next(metric for metric in app.metric if metric.label == "Feedback score")
    assert feedback.value == "—"


def test_quality_page_renders_bucketed_quality_trend(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    app = _go(run_app(fake_client), "Quality")

    text = _visible_text(app)
    assert not app.exception
    assert "Quality trend" in text
    assert "Task success" in [metric.label for metric in app.metric]


def test_quality_page_discloses_truncated_quality_cost_sample(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    fake_client.quality_truncated = True
    fake_client.quality_limit = len(fake_client.quality_points)

    app = _go(run_app(fake_client), "Quality")

    assert not app.exception
    assert "newest 1 scored request" in _visible_text(app)
    assert "Additional matching requests are omitted" in _visible_text(app)


def test_alert_page_discloses_bounded_recent_pages(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    fake_client.alert_total = 51
    fake_client.incident_total = 51
    fake_client.delivery_total = 101

    app = _go(run_app(fake_client), "Alerts")

    text = _visible_text(app)
    assert not app.exception
    assert "Showing 1 of 51 rules" in text
    assert "Showing 1 of 51 incidents" in text
    assert "bounded to the 1 most recent attempts out of 101" in text


def test_alert_page_can_test_channels_and_create_a_rule(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    app = _go(run_app(fake_client), "Alerts")
    _button(app, "Test selected channels").click()
    app = app.run()

    assert not app.exception
    assert fake_client.tested_alerts
    assert "Email:" in _visible_text(app)

    _button(app, "Create alert").click()
    app = app.run()
    assert not app.exception
    assert fake_client.created_alerts
    assert fake_client.created_alerts[-1]["metric"] == "total_cost_microusd"


def test_empty_workspace_leads_with_project_creation(
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    fake = FakeDashboardClient(projects=[])
    app = run_app(fake)

    assert not app.exception
    assert [title.value for title in app.title] == ["Get started"]
    assert "Create your first project" in _visible_text(app)
    _text_input(app, "Project name").set_value("Routing assistant")
    _text_input(app, "Project slug").set_value("routing-assistant")
    _button(app, "Create project").click()
    app = app.run()

    assert not app.exception
    assert fake.created_projects == [
        {"name": "Routing assistant", "slug": "routing-assistant", "description": None}
    ]
    assert "Instrument a request" in _visible_text(app)


def test_initial_api_failure_is_actionable_and_does_not_crash(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    fake_client.list_error = DashboardApiError(
        "The API is unavailable. Check that the service is running.",
        code="unavailable",
        request_id="request-offline",
    )
    app = run_app(fake_client)

    text = _visible_text(app)
    assert not app.exception
    assert "We couldn't load this view" in text
    assert "API is unavailable" in text
    assert "Retry" in [button.label for button in app.button]
    assert any(expander.label == "Details" for expander in app.expander)


def test_stale_fallback_is_disclosed_in_the_rendered_view(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    fake_client.stale = True
    app = run_app(fake_client)

    assert not app.exception
    assert "Showing the last available data" in _visible_text(app)


def test_every_sidebar_page_renders_without_framework_exceptions(
    fake_client: FakeDashboardClient,
    run_app: Callable[[FakeDashboardClient], AppTest],
) -> None:
    app = run_app(fake_client)
    for page in _navigation(app).options:
        app = _go(app, page)
        assert not app.exception, page
        assert page in [title.value for title in app.title]
