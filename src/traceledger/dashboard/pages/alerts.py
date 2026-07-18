"""Budget, reliability, and quality alert operations."""

from __future__ import annotations

import streamlit as st

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError
from traceledger.dashboard.components import (
    render_api_error,
    render_badge,
    render_empty,
    render_page_header,
)
from traceledger.domain.limits import POSTGRES_INTEGER_MAX
from traceledger.domain.projects import ProjectView

_METRICS = {
    "Spend threshold": "total_cost_microusd",
    "Spend spike": "spend_spike",
    "Error rate": "error_rate",
    "P95 latency": "p95_latency_ms",
    "Feedback score": "feedback_score",
}


def _threshold_input(metric: str) -> float:
    if metric in {"total_cost_microusd", "spend_spike"}:
        dollars = st.number_input("Threshold (USD)", min_value=0.01, value=10.0, step=1.0)
        return float(round(dollars * 1_000_000))
    if metric == "error_rate":
        percent = st.number_input(
            "Threshold (%)", min_value=0.0, max_value=100.0, value=5.0, step=1.0
        )
        return float(percent / 100)
    if metric == "p95_latency_ms":
        return float(st.number_input("Threshold (ms)", min_value=1, value=2_000, step=100))
    return float(
        st.number_input("Threshold score", min_value=-1.0, max_value=1.0, value=0.5, step=0.1)
    )


def _render_rule_form(client: DashboardApiClient, project: ProjectView) -> None:
    with st.expander("Create alert"):
        with st.form("create_alert_form"):
            name = st.text_input("Alert name", value="Production cost guardrail")
            metric_label = st.selectbox("Metric", list(_METRICS))
            metric = _METRICS[metric_label]
            operator_options = ["above"] if metric == "spend_spike" else ["above", "below"]
            operator = st.selectbox("Trigger when", operator_options)
            threshold = _threshold_input(metric)
            window_minutes = st.selectbox("Window", [15, 60, 360, 1_440], index=1)
            minimum_samples = st.number_input(
                "Minimum samples",
                min_value=1,
                max_value=POSTGRES_INTEGER_MAX,
                value=10,
                step=1,
            )
            cooldown_minutes = st.selectbox("Cooldown", [15, 60, 360, 1_440], index=1)
            channels = st.multiselect("Notification channels", ["email", "slack"])
            create = st.form_submit_button("Create alert", type="primary")
            test = st.form_submit_button("Test selected channels")
        payload: dict[str, object] = {
            "name": name.strip(),
            "metric": metric,
            "threshold": threshold,
            "operator": operator,
            "window_minutes": window_minutes,
            "minimum_samples": int(minimum_samples),
            "cooldown_minutes": cooldown_minutes,
            "enabled": True,
            "channels": channels,
        }
        if metric == "spend_spike":
            payload["baseline_multiplier"] = 2.0
            payload["minimum_increase"] = threshold
        if create:
            try:
                client.create_alert(project.id, payload)
            except DashboardApiError as error:
                render_api_error(error)
            else:
                st.success("Alert created.")
                st.rerun()
        if test:
            try:
                results = client.test_alert_channels(payload)
            except DashboardApiError as error:
                render_api_error(error)
            else:
                if not results:
                    st.info("No notification channels were selected.")
                for channel, result in results.items():
                    status = str(result.get("status", "unknown"))
                    st.write(f"{channel.title()}: **{status.replace('_', ' ').title()}**")


def render(client: DashboardApiClient, project: ProjectView | None) -> None:
    render_page_header(
        "Alerts",
        "Define guardrails, inspect incidents, and verify privacy-safe delivery outcomes.",
        eyebrow="Response",
    )
    if project is None:
        render_empty("Select a project", "Alert rules and incidents are project-scoped.")
        return
    try:
        rule_page = client.list_alerts(project.id, page=1, page_size=50)
        incident_page = client.list_incidents(project.id, page=1, page_size=50)
        delivery_page = client.list_notification_deliveries(project.id, page=1, page_size=100)
    except DashboardApiError as error:
        render_api_error(error)
        return
    rules = rule_page.items
    incidents = incident_page.items
    deliveries = delivery_page.items

    summary = st.columns(3)
    summary[0].metric("Rules", f"{rule_page.metadata.total:,}")
    summary[1].metric("Incidents", f"{incident_page.metadata.total:,}")
    summary[2].metric("Delivery attempts", f"{delivery_page.metadata.total:,}")

    st.subheader("Rules")
    if rules:
        st.dataframe(
            [
                {
                    "Rule": rule.name,
                    "Metric": rule.metric.replace("_", " ").title(),
                    "Condition": f"{rule.operator} {rule.threshold:g}",
                    "Window": f"{rule.window_minutes} min",
                    "Channels": ", ".join(rule.channels) or "None",
                    "Status": "Enabled" if rule.enabled else "Paused",
                }
                for rule in rules
            ],
            width="stretch",
            hide_index=True,
        )
        if rule_page.metadata.truncated:
            st.caption(
                f"Showing {rule_page.metadata.count:,} of {rule_page.metadata.total:,} rules "
                "on the most recent page."
            )
        with st.expander("Enable or pause a rule"):
            selected_rule_id = st.selectbox(
                "Rule",
                [rule.id for rule in rules],
                format_func=lambda rule_id: next(rule.name for rule in rules if rule.id == rule_id),
            )
            selected_rule = next(rule for rule in rules if rule.id == selected_rule_id)
            action_label = "Pause rule" if selected_rule.enabled else "Enable rule"
            if st.button(action_label):
                try:
                    client.set_alert_enabled(
                        project.id,
                        selected_rule.id,
                        enabled=not selected_rule.enabled,
                    )
                except DashboardApiError as error:
                    render_api_error(error)
                else:
                    st.success("Rule updated.")
                    st.rerun()
    else:
        render_empty("No alert rules", "Create a guardrail for spend, errors, latency, or quality.")
    _render_rule_form(client, project)

    st.subheader("Incidents")
    if incidents:
        st.dataframe(
            [
                {
                    "Opened": incident.opened_at.strftime("%Y-%m-%d %H:%M UTC"),
                    "Status": incident.status.title(),
                    "Observed": incident.observed_value,
                    "Threshold": incident.threshold_value,
                    "Samples": incident.sample_size,
                    "Group": incident.group_value or "All",
                }
                for incident in incidents
            ],
            width="stretch",
            hide_index=True,
        )
        if incident_page.metadata.truncated:
            st.caption(
                f"Showing {incident_page.metadata.count:,} of "
                f"{incident_page.metadata.total:,} incidents on the most recent page."
            )
        open_incidents = [incident for incident in incidents if incident.status == "open"]
        if open_incidents:
            selected_incident_id = st.selectbox(
                "Open incident",
                [incident.id for incident in open_incidents],
                format_func=lambda incident_id: str(incident_id)[:8],
            )
            if st.button("Acknowledge incident"):
                try:
                    client.acknowledge_incident(project.id, selected_incident_id)
                except DashboardApiError as error:
                    render_api_error(error)
                else:
                    st.success("Incident acknowledged.")
                    st.rerun()
    else:
        render_badge("No incidents", tone="success")

    if delivery_page.metadata.truncated:
        st.caption(
            f"Delivery history is bounded to the {delivery_page.metadata.count:,} most recent "
            f"attempts out of {delivery_page.metadata.total:,}."
        )

    with st.expander("Notification delivery details"):
        if deliveries:
            st.dataframe(
                [
                    {
                        "Channel": delivery.channel.title(),
                        "Attempt": delivery.attempt,
                        "Status": delivery.status.title(),
                        "Classification": delivery.response_classification or "—",
                        "Error": delivery.sanitized_error or "—",
                    }
                    for delivery in deliveries
                ],
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("No notification deliveries have been attempted.")
        st.caption(
            "Delivery records contain sanitized classifications—not webhook URLs, SMTP "
            "credentials, or request content."
        )


__all__ = ["render"]
