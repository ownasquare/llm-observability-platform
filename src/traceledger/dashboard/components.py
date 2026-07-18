"""Shared presentational helpers for truthful dashboard states."""

from __future__ import annotations

from html import escape
from typing import Literal

import plotly.graph_objects as go
import streamlit as st

from traceledger.dashboard.client import DashboardApiError


def format_money(microusd: int | None, *, compact: bool = False) -> str:
    if microusd is None:
        return "—"
    dollars = microusd / 1_000_000
    if compact and abs(dollars) >= 1_000:
        return f"${dollars / 1_000:,.1f}k"
    if abs(dollars) < 0.01 and microusd:
        return f"${dollars:,.4f}"
    return f"${dollars:,.2f}"


def format_tokens(value: int | None) -> str:
    if value is None:
        return "—"
    if value >= 1_000_000:
        return f"{value / 1_000_000:,.1f}M"
    if value >= 1_000:
        return f"{value / 1_000:,.1f}k"
    return f"{value:,}"


def format_percent(value: float | None, *, signed: bool = False) -> str:
    if value is None:
        return "—"
    sign = "+" if signed and value > 0 else ""
    return f"{sign}{value * 100:.1f}%"


def format_latency(value: int | None) -> str:
    return "—" if value is None else f"{value:,} ms"


def delta_label(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{format_percent(value, signed=True)} vs prior period"


def render_page_header(title: str, subtitle: str, *, eyebrow: str = "Operations") -> None:
    st.markdown(f'<div class="tl-eyebrow">{escape(eyebrow)}</div>', unsafe_allow_html=True)
    st.title(title)
    st.caption(subtitle)


def render_badge(
    label: str,
    *,
    tone: Literal["neutral", "success", "warning", "danger"] = "neutral",
) -> None:
    modifier = "" if tone == "neutral" else f" tl-badge--{tone}"
    st.markdown(
        f'<span class="tl-badge{modifier}">{escape(label)}</span>',
        unsafe_allow_html=True,
    )


def render_empty(title: str, message: str) -> None:
    with st.container(border=True):
        st.subheader(title)
        st.caption(message)


def render_api_error(error: DashboardApiError) -> None:
    st.error("We couldn't load this view.")
    st.caption(error.message)
    with st.expander("Details"):
        st.write(f"Error code: `{error.code}`")
        if error.request_id:
            st.write(f"Request ID: `{error.request_id}`")


def render_stale_notice() -> None:
    st.warning("Showing the last available data because the API could not be refreshed.")


def render_unpriced_notice(requests: int, tokens: int) -> None:
    st.warning(
        f"{requests:,} request(s) and {tokens:,} token(s) have no matching price. "
        "Spend totals exclude that usage."
    )


def base_chart_layout(*, height: int = 330) -> dict[str, object]:
    return {
        "height": height,
        "margin": {"l": 10, "r": 10, "t": 20, "b": 10},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"color": "#4e5965", "size": 12},
        "hoverlabel": {"bgcolor": "#17212b", "font": {"color": "#ffffff"}},
        "legend": {"orientation": "h", "yanchor": "bottom", "y": 1.01, "x": 0},
        "xaxis": {"gridcolor": "#e8ecef", "zeroline": False},
        "yaxis": {"gridcolor": "#e8ecef", "zeroline": False},
    }


def render_chart(figure: go.Figure, *, key: str) -> None:
    figure.update_layout(**base_chart_layout())
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False}, key=key)


__all__ = [
    "base_chart_layout",
    "delta_label",
    "format_latency",
    "format_money",
    "format_percent",
    "format_tokens",
    "render_api_error",
    "render_badge",
    "render_chart",
    "render_empty",
    "render_page_header",
    "render_stale_notice",
    "render_unpriced_notice",
]
