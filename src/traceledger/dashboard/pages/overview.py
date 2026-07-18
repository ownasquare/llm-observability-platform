"""Executive operating summary for the selected telemetry scope."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    delta_label,
    format_latency,
    format_money,
    format_percent,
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
        "Overview",
        f"Spend, traffic, reliability, and user signal · {filters.scope_label}",
    )
    try:
        overview = client.overview(filters.to_query())
        series = client.timeseries(filters.to_query())
        models = client.model_comparison(filters.to_query())
    except DashboardApiError as error:
        render_api_error(error)
        return

    current = overview.current
    if current.request_count == 0:
        render_empty(
            "No requests in this range",
            "Send an instrumented LLM call or widen the time range. Nothing is counted as "
            "zero spend.",
        )
        return

    metrics = st.columns(5)
    metrics[0].metric(
        "Tracked spend",
        format_money(current.total_cost_microusd),
        delta_label(overview.changes.get("total_cost_microusd")),
    )
    metrics[1].metric(
        "Requests",
        f"{current.request_count:,}",
        delta_label(overview.changes.get("request_count")),
    )
    metrics[2].metric(
        "P95 latency",
        format_latency(current.p95_latency_ms),
        delta_label(overview.changes.get("p95_latency_ms")),
        delta_color="inverse",
    )
    metrics[3].metric(
        "Error rate",
        format_percent(current.error_rate),
        delta_label(overview.changes.get("error_rate")),
        delta_color="inverse",
    )
    metrics[4].metric(
        "Feedback",
        "—" if current.feedback_score is None else f"{current.feedback_score:.2f}",
        delta_label(overview.changes.get("feedback_score")),
    )
    if current.unpriced_requests:
        render_unpriced_notice(current.unpriced_requests, current.unpriced_tokens)

    st.subheader("Operating trend")
    if series.points:
        figure = go.Figure()
        figure.add_trace(
            go.Bar(
                x=[point.bucket for point in series.points],
                y=[point.total_cost_microusd / 1_000_000 for point in series.points],
                name="Spend",
                marker_color="#0f766e",
                yaxis="y",
                hovertemplate="$%{y:,.4f}<extra>Spend</extra>",
            )
        )
        figure.add_trace(
            go.Scatter(
                x=[point.bucket for point in series.points],
                y=[point.request_count for point in series.points],
                name="Requests",
                line={"color": "#52606d", "width": 2},
                mode="lines+markers",
                yaxis="y2",
                hovertemplate="%{y:,}<extra>Requests</extra>",
            )
        )
        figure.update_layout(
            yaxis={"title": "Spend (USD)", "tickprefix": "$"},
            yaxis2={"title": "Requests", "overlaying": "y", "side": "right", "showgrid": False},
        )
        render_chart(figure, key="overview_operating_trend")
    else:
        render_empty("No trend points", "The selected filters contain no completed time buckets.")

    st.subheader("Model contribution")
    if models.rows:
        st.dataframe(
            [
                {
                    "Model": row.value,
                    "Requests": row.request_count,
                    "Spend": format_money(row.total_cost_microusd),
                    "Tokens": format_tokens(row.total_tokens),
                    "Error rate": format_percent(row.error_rate),
                    "P95 latency": format_latency(row.p95_latency_ms),
                }
                for row in models.rows
            ],
            width="stretch",
            hide_index=True,
        )
        if models.metadata.truncated:
            st.caption(
                f"Model contribution shows the top {models.metadata.count:,} models "
                f"(limit {models.metadata.limit:,}); additional models are omitted."
            )
    with st.expander("Details"):
        st.write(f"Generated at: `{overview.generated_at.isoformat()}`")
        st.write(f"Window: `{overview.start.isoformat()}` to `{overview.end.isoformat()}`")
        st.write(
            "Spend excludes unpriced requests. Feedback averages expose their sample size: "
            f"{current.feedback_sample_size:,}."
        )


__all__ = ["render"]
