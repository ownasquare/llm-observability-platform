"""Spend attribution, unpriced usage, and budget management."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    format_money,
    format_tokens,
    render_api_error,
    render_chart,
    render_empty,
    render_page_header,
    render_unpriced_notice,
)
from traceledger.dashboard.state import DashboardFilters


def render(client: DashboardApiClient, filters: DashboardFilters) -> None:
    render_page_header(
        "Costs",
        f"Attributed spend, pricing coverage, and budget controls · {filters.scope_label}",
        eyebrow="FinOps",
    )
    try:
        overview = client.overview(filters.to_query())
        series = client.timeseries(filters.to_query())
        by_model = client.breakdown(filters.to_query(), dimension="model")
        by_provider = client.breakdown(filters.to_query(), dimension="provider")
        budgets = client.list_budgets(filters.project_id) if filters.project_id else []
    except DashboardApiError as error:
        render_api_error(error)
        return

    current = overview.current
    metrics = st.columns(4)
    metrics[0].metric("Tracked spend", format_money(current.total_cost_microusd))
    metrics[1].metric("Average request", format_money(current.average_cost_microusd))
    metrics[2].metric("Input tokens", format_tokens(current.input_tokens))
    metrics[3].metric("Unpriced requests", f"{current.unpriced_requests:,}")
    if current.unpriced_requests:
        render_unpriced_notice(current.unpriced_requests, current.unpriced_tokens)

    st.subheader("Spend over time")
    if series.points:
        figure = go.Figure(
            go.Bar(
                x=[point.bucket for point in series.points],
                y=[point.total_cost_microusd / 1_000_000 for point in series.points],
                marker_color="#0f766e",
                hovertemplate="$%{y:,.4f}<extra></extra>",
            )
        )
        figure.update_layout(yaxis={"title": "Spend (USD)", "tickprefix": "$"})
        render_chart(figure, key="cost_spend_trend")
    else:
        render_empty("No priced spend yet", "No priced requests landed in the selected range.")

    breakdown_columns = st.columns(2)
    with breakdown_columns[0]:
        st.subheader("By model")
        st.dataframe(
            [
                {
                    "Model": row.value,
                    "Spend": format_money(row.total_cost_microusd),
                    "Requests": row.request_count,
                    "Tokens": format_tokens(row.total_tokens),
                }
                for row in by_model.rows
            ],
            width="stretch",
            hide_index=True,
        )
        if by_model.metadata.truncated:
            st.caption(
                f"Top {by_model.metadata.count:,} models shown "
                f"(limit {by_model.metadata.limit:,}); additional models are omitted."
            )
    with breakdown_columns[1]:
        st.subheader("By provider")
        st.dataframe(
            [
                {
                    "Provider": row.value,
                    "Spend": format_money(row.total_cost_microusd),
                    "Requests": row.request_count,
                    "Tokens": format_tokens(row.total_tokens),
                }
                for row in by_provider.rows
            ],
            width="stretch",
            hide_index=True,
        )
        if by_provider.metadata.truncated:
            st.caption(
                f"Top {by_provider.metadata.count:,} providers shown "
                f"(limit {by_provider.metadata.limit:,}); additional providers are omitted."
            )

    st.subheader("Budgets")
    if filters.project_id is None:
        render_empty("Select a project", "Budgets are project-scoped.")
        return
    if budgets:
        st.dataframe(
            [
                {
                    "Budget": budget.name,
                    "Period": budget.period.title(),
                    "Limit": format_money(budget.limit_microusd),
                    "Warning": f"{budget.warning_percent}%",
                    "Status": "Enabled" if budget.enabled else "Paused",
                }
                for budget in budgets
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        render_empty("No budget yet", "Add a budget to make spend thresholds explicit.")

    with st.expander("Add budget"):
        with st.form("create_budget_form"):
            name = st.text_input("Budget name", value="Monthly LLM spend")
            period = st.selectbox("Period", ["monthly", "weekly", "daily"])
            limit_dollars = st.number_input("Limit (USD)", min_value=0.01, value=100.0, step=10.0)
            warning_percent = st.slider("Warning threshold", 10, 100, 80, 5)
            submitted = st.form_submit_button("Create budget", type="primary")
        if submitted:
            try:
                client.create_budget(
                    filters.project_id,
                    name=name.strip(),
                    period=period,
                    limit_microusd=round(limit_dollars * 1_000_000),
                    warning_percent=warning_percent,
                )
            except DashboardApiError as error:
                render_api_error(error)
            else:
                st.success("Budget created.")
                st.rerun()

    with st.expander("Pricing coverage details"):
        st.write(
            "Tracked spend uses provider-reported cost when present, otherwise the effective-dated "
            "catalog rate. Unknown prices remain unpriced and are never treated as zero."
        )


__all__ = ["render"]
