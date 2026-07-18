"""Quality, feedback, and cost trade-off exploration."""

from __future__ import annotations

from typing import cast

import plotly.graph_objects as go
import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    format_money,
    render_api_error,
    render_chart,
    render_empty,
    render_page_header,
)
from traceledger.dashboard.state import DashboardFilters


def render(client: DashboardApiClient, filters: DashboardFilters) -> None:
    render_page_header(
        "Quality",
        f"Application signals, user feedback, and their cost trade-offs · {filters.scope_label}",
        eyebrow="Outcome quality",
    )
    try:
        overview = client.overview(filters.to_query())
        series = client.timeseries(filters.to_query())
        quality_cost_result = client.quality_cost(filters.to_query())
        comparison = client.model_comparison(filters.to_query())
    except DashboardApiError as error:
        render_api_error(error)
        return

    current = overview.current
    points = quality_cost_result.items
    metrics = st.columns(5)
    metrics[0].metric(
        "Task success",
        "—" if current.quality_score is None else f"{current.quality_score:.2f}",
    )
    metrics[1].metric("Quality samples", f"{current.quality_sample_size:,}")
    metrics[2].metric(
        "Feedback score",
        "—" if current.feedback_score is None else f"{current.feedback_score:.2f}",
    )
    metrics[3].metric("Feedback samples", f"{current.feedback_sample_size:,}")
    metrics[4].metric("Requests", f"{current.request_count:,}")
    if quality_cost_result.truncated:
        request_label = "request" if quality_cost_result.count == 1 else "requests"
        st.info(
            f"Quality versus cost uses the newest {quality_cost_result.count:,} scored "
            f"{request_label}, the current {quality_cost_result.limit:,}-request limit. "
            "Additional matching requests are omitted; narrow the filters to inspect a "
            "smaller population."
        )
    if not points:
        render_empty(
            "No quality or feedback yet",
            "Attach application quality signals or user feedback to compare outcomes with cost. "
            "Missing quality is not treated as zero.",
        )
        with st.expander("How quality is calculated"):
            st.write(
                "Task success is the application-reported `task_success` signal on a 0 to 1 "
                "scale, normalized so higher values are always better outcomes. Other named or "
                "evaluator signals are stored but are not averaged into this score. User feedback "
                "remains on its native -1 to 1 scale."
            )
        return

    trend_points = [
        point
        for point in series.points
        if point.quality_score is not None or point.feedback_score is not None
    ]
    st.subheader("Quality trend")
    if trend_points:
        trend = go.Figure()
        trend.add_trace(
            go.Scatter(
                x=[point.bucket for point in trend_points],
                y=[point.quality_score for point in trend_points],
                connectgaps=False,
                line={"color": "#0f766e", "width": 2},
                mode="lines+markers",
                name="Task success",
                hovertemplate="%{y:.2f}<extra>Task success</extra>",
            )
        )
        trend.add_trace(
            go.Scatter(
                x=[point.bucket for point in trend_points],
                y=[point.feedback_score for point in trend_points],
                connectgaps=False,
                line={"color": "#c7a35b", "width": 2},
                mode="lines+markers",
                name="User feedback",
                hovertemplate="%{y:.2f}<extra>User feedback</extra>",
            )
        )
        trend.update_layout(yaxis={"title": "Average score", "range": [-1.05, 1.05]})
        render_chart(trend, key="quality_trend")
    else:
        render_empty(
            "No quality trend yet",
            "This time range has no bucketed application-quality or feedback samples.",
        )

    st.subheader("Quality versus cost")
    scored = [point for point in points if point.effective_cost_microusd is not None]
    if scored:
        y_values = [
            point.quality_score if point.quality_score is not None else point.feedback_score
            for point in scored
        ]
        signal_names = [
            "Quality" if point.quality_score is not None else "Feedback" for point in scored
        ]
        figure = go.Figure(
            go.Scatter(
                x=[cast(int, point.effective_cost_microusd) / 1_000_000 for point in scored],
                y=y_values,
                mode="markers",
                marker={"color": "#0f766e", "opacity": 0.75, "size": 9},
                customdata=[
                    [point.model, point.provider, signal, point.feature or "Unspecified"]
                    for point, signal in zip(scored, signal_names, strict=True)
                ],
                hovertemplate=(
                    "%{customdata[0]} · %{customdata[1]}<br>Cost $%{x:,.4f}<br>"
                    "%{customdata[2]} %{y:.2f}<br>%{customdata[3]}<extra></extra>"
                ),
            )
        )
        figure.update_layout(
            xaxis={"title": "Effective cost (USD)", "tickprefix": "$"},
            yaxis={"title": "Score (native scale)", "range": [-1.05, 1.05]},
        )
        render_chart(figure, key="quality_cost_scatter")
    else:
        render_empty(
            "Signals are unpriced",
            "Quality exists, but the associated requests have no effective cost to plot.",
        )

    st.subheader("Model outcome summary")
    st.dataframe(
        [
            {
                "Model": row.value,
                "Spend": format_money(row.total_cost_microusd),
                "Feedback": "—" if row.feedback_score is None else f"{row.feedback_score:.2f}",
                "Feedback samples": row.feedback_sample_size,
                "Quality": "—" if row.quality_score is None else f"{row.quality_score:.2f}",
                "Quality samples": row.quality_sample_size,
                "Requests": row.request_count,
            }
            for row in comparison.rows
        ],
        width="stretch",
        hide_index=True,
    )
    if comparison.metadata.truncated:
        st.caption(
            f"Model outcome summary shows the top {comparison.metadata.count:,} models "
            f"(limit {comparison.metadata.limit:,}); additional models are omitted."
        )
    with st.expander("Quality provenance"):
        st.write(
            "Aggregate quality is limited to the `task_success` metric from the `application` "
            "source, normalized to 0 through 1 with higher values meaning better outcomes. Other "
            "quality metrics and evaluator sources remain stored as separate signals and are not "
            "combined into this score. Request-level task success and feedback retain sample "
            "counts."
        )


__all__ = ["render"]
