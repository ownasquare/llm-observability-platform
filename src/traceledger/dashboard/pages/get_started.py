"""First-run project and instrumentation onboarding."""

from __future__ import annotations

import re

import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import render_api_error, render_page_header
from traceledger.domain.projects import ProjectView


def _slug(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return normalized[:80]


def _render_new_key() -> None:
    plaintext = st.session_state.get("_new_ingest_key")
    if not isinstance(plaintext, str):
        return
    st.success("Ingest key created. Copy it now—it will not be shown again.")
    st.code(plaintext, language=None)
    if st.button("I've saved this key", type="primary", key="dismiss_new_key"):
        st.session_state.pop("_new_ingest_key", None)
        st.rerun()


def _render_project_form(client: DashboardApiClient) -> None:
    with st.form("create_project_form", border=True):
        st.subheader("Create your first project")
        st.caption("Projects keep keys, budgets, alerts, and request telemetry isolated.")
        name = st.text_input("Project name", placeholder="Customer support")
        suggested_slug = _slug(name) if name else ""
        slug = st.text_input("Project slug", value=suggested_slug, placeholder="customer-support")
        description = st.text_area(
            "Description (optional)",
            placeholder="Production assistant used by the support team",
        )
        submitted = st.form_submit_button("Create project", type="primary")
    if not submitted:
        return
    if len(name.strip()) < 2 or len(slug.strip()) < 2:
        st.warning("Enter a project name and a URL-safe slug.")
        return
    try:
        created = client.create_project(
            name=name.strip(),
            slug=slug.strip(),
            description=description.strip() or None,
        )
    except DashboardApiError as error:
        render_api_error(error)
        return
    st.session_state["selected_project_id"] = str(created.id)
    st.success(f"{created.name} is ready.")
    st.rerun()


def render(client: DashboardApiClient, project: ProjectView | None) -> None:
    render_page_header(
        "Get started",
        "Connect one application, send a request, and verify that cost and performance arrive.",
        eyebrow="Setup",
    )
    _render_new_key()
    if project is None:
        _render_project_form(client)
        return

    columns = st.columns(3)
    with columns[0], st.container(border=True):
        st.markdown("**1 · Create an ingest key**")
        st.caption("Use a project-scoped key in your application—not the admin token.")
    with columns[1], st.container(border=True):
        st.markdown("**2 · Instrument one call**")
        st.caption("The SDK records usage and timing without prompt or response content.")
    with columns[2], st.container(border=True):
        st.markdown("**3 · Verify the request**")
        st.caption("Open Requests and confirm pricing, latency, and status attribution.")

    st.subheader("Create an ingest key")
    with st.form("onboarding_key_form", border=True):
        key_name = st.text_input("Key name", value="Development SDK")
        submitted = st.form_submit_button("Create ingest key", type="primary")
    if submitted:
        try:
            created_key = client.create_project_key(
                project.id,
                name=key_name.strip(),
                scopes=["ingest"],
            )
        except DashboardApiError as error:
            render_api_error(error)
        else:
            st.session_state["_new_ingest_key"] = created_key.plaintext
            st.rerun()

    st.subheader("Instrument a request")
    st.code(
        """from traceledger.sdk import TraceLedgerClient

ledger = TraceLedgerClient("http://127.0.0.1:8011", "tlk_...")

with ledger.observe(
    provider="openai",
    model="gpt-4.1-mini",
    operation="chat",
    feature="support_reply",
) as observation:
    response = call_model()
    observation.set_response(response)
""",
        language="python",
    )
    with st.expander("Privacy and delivery details"):
        st.write(
            "TraceLedger accepts token counts, timing, status, hashes, bounded tags, and quality "
            "signals. The SDK has no field for raw prompt or response content."
        )
        st.write("Event IDs are idempotent, so explicit retries cannot double-count spend.")


__all__ = ["render"]
