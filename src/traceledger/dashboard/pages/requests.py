"""Paginated request explorer and privacy-safe drilldown."""

from __future__ import annotations

from uuid import UUID

import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    format_latency,
    format_money,
    format_tokens,
    render_api_error,
    render_badge,
    render_empty,
    render_page_header,
)
from traceledger.dashboard.state import DashboardFilters
from traceledger.domain.analytics import RequestView


def _request_label(request: RequestView) -> str:
    timestamp = request.started_at.strftime("%b %d · %H:%M:%S")
    return f"{timestamp} · {request.model} · {request.status}"


def _render_detail(request: RequestView) -> None:
    st.subheader("Request detail")
    render_badge(
        request.status.title(),
        tone="success" if request.status == "success" else "danger",
    )
    metrics = st.columns(4)
    metrics[0].metric("Cost", format_money(request.effective_cost_microusd))
    metrics[1].metric("Latency", format_latency(request.latency_ms))
    metrics[2].metric("Tokens", format_tokens(request.total_tokens))
    metrics[3].metric(
        "Quality",
        "—" if request.quality_score is None else f"{request.quality_score:.2f}",
    )
    facts = {
        "Provider": request.provider,
        "Model": request.model,
        "Operation": request.operation,
        "Environment": request.environment,
        "Feature": request.feature or "—",
        "Team": request.team or "—",
        "Pricing": request.pricing_status.replace("_", " ").title(),
        "Input tokens": f"{request.input_tokens:,}",
        "Output tokens": f"{request.output_tokens:,}",
        "Cached input": f"{request.cached_input_tokens:,}",
        "Reasoning": f"{request.reasoning_tokens:,}",
    }
    st.dataframe(
        [{"Field": key, "Value": value} for key, value in facts.items()],
        width="stretch",
        hide_index=True,
    )
    with st.expander("Technical details"):
        st.write(f"Request ID: `{request.id}`")
        st.write(f"Event ID: `{request.event_id}`")
        st.write(f"Trace ID: `{request.trace_id or 'Not provided'}`")
        st.write(f"Span ID: `{request.span_id or 'Not provided'}`")
        st.write(f"Session hash: `{request.session_hash or 'Not provided'}`")
        st.write(f"User hash: `{request.user_hash or 'Not provided'}`")
        st.write(f"Pricing rate ID: `{request.pricing_rate_id or 'Not matched'}`")
        st.write(f"Error type: `{request.error_type or 'None'}`")
        st.write(f"Tags: `{request.tags}`")
        st.caption("Prompt and response content are not collected by TraceLedger.")


def render(client: DashboardApiClient, filters: DashboardFilters) -> None:
    render_page_header(
        "Requests",
        f"Inspect attribution without exposing prompt or response content · {filters.scope_label}",
        eyebrow="Explorer",
    )
    page = int(st.session_state.get("request_page", 1))
    try:
        result = client.list_requests(filters.to_query(), page=page, page_size=50)
    except DashboardApiError as error:
        render_api_error(error)
        return
    if not result.items:
        render_empty(
            "No matching requests",
            "Adjust the global filters or send an instrumented request from your application.",
        )
        return

    summary_columns = st.columns(3)
    summary_columns[0].metric("Matching requests", f"{result.total:,}")
    summary_columns[1].metric("Page", f"{result.page} of {max(result.pages, 1)}")
    summary_columns[2].metric(
        "Unpriced on page",
        f"{sum(item.pricing_status == 'unpriced' for item in result.items):,}",
    )
    st.dataframe(
        [
            {
                "Started": item.started_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
                "Provider": item.provider,
                "Model": item.model,
                "Feature": item.feature or "—",
                "Status": item.status.title(),
                "Tokens": item.total_tokens,
                "Latency": format_latency(item.latency_ms),
                "Cost": format_money(item.effective_cost_microusd),
                "Pricing": item.pricing_status.replace("_", " ").title(),
            }
            for item in result.items
        ],
        width="stretch",
        hide_index=True,
    )
    selected_id = st.selectbox(
        "Inspect request",
        [item.id for item in result.items],
        format_func=lambda request_id: _request_label(
            next(item for item in result.items if item.id == request_id)
        ),
    )
    try:
        detail = client.get_request(UUID(str(selected_id)))
    except DashboardApiError as error:
        render_api_error(error)
    else:
        _render_detail(detail)

    if result.pages > 1:
        selected_page = st.number_input(
            "Page number",
            min_value=1,
            max_value=result.pages,
            value=min(result.page, result.pages),
            step=1,
        )
        if int(selected_page) != page:
            st.session_state["request_page"] = int(selected_page)
            st.rerun()


__all__ = ["render"]
