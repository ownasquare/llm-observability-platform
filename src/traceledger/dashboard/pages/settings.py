"""Project keys, pricing provenance, and connection diagnostics."""

from __future__ import annotations

import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    format_money,
    render_api_error,
    render_badge,
    render_empty,
    render_page_header,
)
from traceledger.domain.projects import ProjectView


def _render_new_key() -> None:
    plaintext = st.session_state.get("_settings_new_key")
    if not isinstance(plaintext, str):
        return
    st.warning("Copy this key now. TraceLedger stores only its hash and cannot show it again.")
    st.code(plaintext, language=None)
    if st.button("I've saved the key", type="primary", key="settings_dismiss_key"):
        st.session_state.pop("_settings_new_key", None)
        st.rerun()


def render(
    client: DashboardApiClient,
    project: ProjectView | None,
    *,
    api_url: str,
) -> None:
    render_page_header(
        "Settings",
        "Manage project access and inspect pricing provenance without exposing service secrets.",
        eyebrow="Workspace",
    )
    _render_new_key()
    if project is None:
        render_empty("Select a project", "Keys and budgets are isolated by project.")
    else:
        st.subheader("Project")
        with st.container(border=True):
            st.write(f"**{project.name}**")
            st.caption(project.description or "No description")
            st.write(f"Slug: `{project.slug}`")
            st.write(f"Created: {project.created_at.strftime('%Y-%m-%d')}")
        try:
            keys = client.list_project_keys(project.id)
        except DashboardApiError as error:
            render_api_error(error)
            keys = []

        st.subheader("Ingest keys")
        if keys:
            st.dataframe(
                [
                    {
                        "Name": key.name,
                        "Prefix": key.prefix,
                        "Scopes": ", ".join(key.scopes),
                        "Last used": (
                            key.last_used_at.strftime("%Y-%m-%d %H:%M UTC")
                            if key.last_used_at
                            else "Never"
                        ),
                        "Status": "Revoked" if key.revoked_at else "Active",
                    }
                    for key in keys
                ],
                width="stretch",
                hide_index=True,
            )
        else:
            render_empty("No keys", "Create an ingest key to connect an application.")
        with st.expander("Create key"):
            with st.form("settings_key_form"):
                name = st.text_input("Key name", value="Production SDK")
                scopes = st.multiselect("Scopes", ["ingest", "feedback"], default=["ingest"])
                submitted = st.form_submit_button("Create key", type="primary")
            if submitted:
                if not scopes:
                    st.warning("Select at least one scope.")
                else:
                    try:
                        created = client.create_project_key(project.id, name=name, scopes=scopes)
                    except DashboardApiError as error:
                        render_api_error(error)
                    else:
                        st.session_state["_settings_new_key"] = created.plaintext
                        st.rerun()
        active_keys = [key for key in keys if key.revoked_at is None]
        if active_keys:
            with st.expander("Revoke key"):
                selected_key_id = st.selectbox(
                    "Active key",
                    [key.id for key in active_keys],
                    format_func=lambda key_id: next(
                        key.name for key in active_keys if key.id == key_id
                    ),
                )
                st.caption("Revocation is immediate and cannot be undone.")
                if st.button("Revoke selected key"):
                    try:
                        client.revoke_project_key(project.id, selected_key_id)
                    except DashboardApiError as error:
                        render_api_error(error)
                    else:
                        st.success("Key revoked.")
                        st.rerun()

    st.subheader("Pricing catalog")
    try:
        rates = client.list_pricing()
    except DashboardApiError as error:
        render_api_error(error)
        rates = []
    if rates:
        st.dataframe(
            [
                {
                    "Provider": rate.provider,
                    "Model": rate.model,
                    "Input / 1M": format_money(rate.input_microusd_per_million),
                    "Output / 1M": format_money(rate.output_microusd_per_million),
                    "Effective": rate.effective_from.strftime("%Y-%m-%d"),
                    "Source": f"{rate.source} · {rate.source_version}",
                }
                for rate in rates
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        render_empty("No pricing rates", "Sync the starter catalog before attributing model cost.")
    if st.button("Sync pricing catalog"):
        try:
            result = client.sync_pricing()
        except DashboardApiError as error:
            render_api_error(error)
        else:
            st.success(f"Pricing catalog synced · {result.get('rates', 0)} rate(s) changed.")
            st.rerun()

    with st.expander("Connection details"):
        st.write(f"API: `{api_url}`")
        try:
            health = client.health_ready()
        except DashboardApiError as error:
            render_badge("API unavailable", tone="danger")
            st.caption(error.message)
        else:
            render_badge("API ready", tone="success")
            st.caption(f"Database: {health.get('database', 'reachable')}")
        st.caption("Admin tokens and notification credentials are never rendered in this console.")


__all__ = ["render"]
