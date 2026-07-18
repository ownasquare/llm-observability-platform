"""Latency and reliability diagnostics by model."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    format_latency,
    format_percent,
    render_api_error,
    render_chart,
    render_empty,
    render_page_header,
)
from traceledger.dashboard.state import DashboardFilters


def render(client: DashboardApiClient, filters: DashboardFilters) -> None:
    render_page_header(
        "Performance",
        f"Latency, throughput, and error behavior · {filters.scope_label}",
        eyebrow="Reliability",
    )
    try:
        overview = client.overview(filters.to_query())
        series = client.timeseries(filters.to_query())
        comparison = client.model_comparison(filters.to_query())
    except DashboardApiError as error:
        render_api_error(error)
        return
    current = overview.current
    metrics = st.columns(5)
    metrics[0].metric("P50 latency", format_latency(current.p50_latency_ms))
    metrics[1].metric("P95 latency", format_latency(current.p95_latency_ms))
    metrics[2].metric("P99 latency", format_latency(current.p99_latency_ms))
    metrics[3].metric("Error rate", format_percent(current.error_rate))
    metrics[4].metric("Successful", f"{current.successful_requests:,}")
    if current.request_count == 0:
        render_empty("No performance data", "No requests match the selected filters.")
        return

    st.subheader("Latency and errors over time")
    if series.points:
        figure = go.Figure()
        figure.add_trace(
            go.Scatter(
                x=[point.bucket for point in series.points],
                y=[point.p95_latency_ms for point in series.points],
                connectgaps=False,
                line={"color": "#0f766e", "width": 2},
                mode="lines+markers",
                name="P95 latency",
                hovertemplate="%{y:,.0f} ms<extra>P95 latency</extra>",
            )
        )
        figure.add_trace(
            go.Bar(
                x=[point.bucket for point in series.points],
                y=[
                    point.error_count / point.request_count if point.request_count else None
                    for point in series.points
                ],
                marker_color="#c7a35b",
                name="Error rate",
                opacity=0.7,
                yaxis="y2",
                hovertemplate="%{y:.1%}<extra>Error rate</extra>",
            )
        )
        figure.update_layout(
            yaxis={"title": "P95 latency (ms)"},
            yaxis2={
                "title": "Error rate",
                "overlaying": "y",
                "side": "right",
                "showgrid": False,
                "tickformat": ".0%",
            },
        )
        render_chart(figure, key="performance_trend")

    st.subheader("Model comparison")
    if comparison.rows:
        st.dataframe(
            [
                {
                    "Model": row.value,
                    "Requests": row.request_count,
                    "P95 latency": format_latency(row.p95_latency_ms),
                    "Error rate": format_percent(row.error_rate),
                    "Feedback": "—" if row.feedback_score is None else f"{row.feedback_score:.2f}",
                    "Feedback samples": row.feedback_sample_size,
                }
                for row in comparison.rows
            ],
            width="stretch",
            hide_index=True,
        )
        if comparison.metadata.truncated:
            st.caption(
                f"Model comparison shows the top {comparison.metadata.count:,} models "
                f"(limit {comparison.metadata.limit:,}); additional models are omitted."
            )
    with st.expander("Measurement details"):
        st.write("Percentiles are calculated from requests with recorded latency in this scope.")
        st.write("Empty buckets and missing latency are not converted to zero.")


__all__ = ["render"]
