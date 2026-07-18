"""TraceLedger's calm, API-only Streamlit operations console."""

from __future__ import annotations

from typing import cast

import streamlit as st

from traceledger.config import Settings, get_settings
from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    render_api_error,
    render_badge,
    render_stale_notice,
)
from traceledger.dashboard.pages import (
    alerts,
    costs,
    get_started,
    overview,
    performance,
    quality,
    requests,
)
from traceledger.dashboard.pages import (
    settings as settings_page,
)
from traceledger.dashboard.state import TIME_RANGES, DashboardFilters
from traceledger.dashboard.theme import APP_STYLES
from traceledger.domain.projects import ProjectView

PAGES = (
    "Get started",
    "Overview",
    "Costs",
    "Requests",
    "Performance",
    "Quality",
    "Alerts",
    "Settings",
)


def _api_client(settings: Settings) -> DashboardApiClient:
    existing = st.session_state.get("_dashboard_client")
    if existing is not None:
        return cast(DashboardApiClient, existing)
    admin_token = (
        settings.admin_token.get_secret_value() if settings.admin_token is not None else None
    )
    client = DashboardApiClient(
        settings.api_url,
        admin_token=admin_token,
        cache_seconds=settings.analytics_cache_seconds,
    )
    st.session_state["_dashboard_client"] = client
    return client


def _selected_project(projects: list[ProjectView]) -> ProjectView | None:
    if not projects:
        st.sidebar.caption("No projects yet")
        return None
    valid_ids = [str(project.id) for project in projects]
    current = st.session_state.get("selected_project_id")
    if current not in valid_ids:
        st.session_state["selected_project_id"] = valid_ids[0]
    selected_id = st.sidebar.selectbox(
        "Project",
        valid_ids,
        format_func=lambda project_id: next(
            project.name for project in projects if str(project.id) == project_id
        ),
        key="selected_project_id",
    )
    return next(project for project in projects if str(project.id) == selected_id)


def _render_sidebar(
    client: DashboardApiClient,
    projects: list[ProjectView],
) -> tuple[str, ProjectView | None, DashboardFilters]:
    st.sidebar.markdown(
        '<div class="tl-brand-kicker">FinOps workspace</div>', unsafe_allow_html=True
    )
    st.sidebar.markdown('<div class="tl-brand">TraceLedger</div>', unsafe_allow_html=True)
    st.sidebar.caption("LLM cost, reliability, and quality")
    st.sidebar.divider()
    project = _selected_project(projects)
    time_range = st.sidebar.selectbox(
        "Time range",
        list(TIME_RANGES),
        index=1,
        key="time_range",
    )
    base_filters = DashboardFilters.resolve(
        project_id=project.id if project else None,
        environment=None,
        time_range=time_range,
    )
    environments: list[str] = []
    environments_truncated = False
    environment_limit = 0
    if project is not None:
        try:
            dimension_values = client.dimensions(base_filters.to_query())
            environments = dimension_values.environments
            environment_metadata = dimension_values.metadata["environments"]
            environments_truncated = environment_metadata.truncated
            environment_limit = environment_metadata.limit
        except DashboardApiError:
            environments = []
    environment_options = ["All environments", *environments]
    environment_label = st.sidebar.selectbox(
        "Environment",
        environment_options,
        key="environment_filter",
    )
    if environments_truncated:
        st.sidebar.caption(
            f"Environment filter shows the {len(environments):,} most-used values "
            f"(limit {environment_limit:,}); additional values are omitted."
        )
    filters = DashboardFilters.resolve(
        project_id=project.id if project else None,
        environment=None if environment_label == "All environments" else environment_label,
        time_range=time_range,
    )
    st.sidebar.divider()
    default_page = "Overview" if projects else "Get started"
    if st.session_state.get("active_page") not in PAGES:
        st.session_state["active_page"] = default_page
    active_page = st.sidebar.radio("Navigation", PAGES, key="active_page")
    st.sidebar.divider()
    with st.sidebar:
        render_badge("API connected", tone="success")
    if st.sidebar.button("Refresh data", width="stretch"):
        client.clear_cache()
        st.rerun()
    return active_page, project, filters


def _render_active_page(
    active_page: str,
    client: DashboardApiClient,
    project: ProjectView | None,
    filters: DashboardFilters,
    settings: Settings,
) -> None:
    if active_page == "Get started":
        get_started.render(client, project)
    elif active_page == "Overview":
        overview.render(client, filters)
    elif active_page == "Costs":
        costs.render(client, filters)
    elif active_page == "Requests":
        requests.render(client, filters)
    elif active_page == "Performance":
        performance.render(client, filters)
    elif active_page == "Quality":
        quality.render(client, filters)
    elif active_page == "Alerts":
        alerts.render(client, project)
    else:
        settings_page.render(client, project, api_url=settings.api_url)


def main() -> None:
    st.set_page_config(
        page_title="TraceLedger",
        page_icon="TL",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.html(APP_STYLES)
    settings = get_settings()
    client = _api_client(settings)
    try:
        with st.spinner("Loading workspace…"):
            projects = client.list_projects()
    except DashboardApiError as error:
        st.markdown('<div class="tl-brand-kicker">FinOps workspace</div>', unsafe_allow_html=True)
        st.title("TraceLedger")
        render_api_error(error)
        if st.button("Retry", type="primary"):
            client.clear_cache()
            st.rerun()
        return
    active_page, project, filters = _render_sidebar(client, projects)
    _render_active_page(active_page, client, project, filters, settings)
    if client.consume_stale_read():
        render_stale_notice()


if __name__ == "__main__":
    main()
