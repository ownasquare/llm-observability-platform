"""Create the relational model and Timescale request telemetry hypertable."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid() -> sa.Uuid:
    return sa.Uuid()


def _timestamp() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")

    op.create_table(
        "workspaces",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_workspaces"),
        sa.UniqueConstraint("slug", name="uq_workspaces_slug"),
    )
    op.create_table(
        "projects",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("workspace_id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.Column("archived_at", _timestamp(), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_projects_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_projects"),
        sa.UniqueConstraint("workspace_id", "slug", name="uq_projects_workspace_id"),
    )
    op.create_index("ix_projects_workspace_id", "projects", ["workspace_id"])
    op.create_table(
        "api_keys",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("prefix", sa.String(length=32), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.Column("last_used_at", _timestamp(), nullable=True),
        sa.Column("revoked_at", _timestamp(), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_api_keys_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_api_keys"),
        sa.UniqueConstraint("prefix", name="uq_api_keys_prefix"),
        sa.UniqueConstraint("key_hash", name="uq_api_keys_key_hash"),
    )
    op.create_index("ix_api_keys_project_id", "api_keys", ["project_id"])
    op.create_table(
        "ingest_receipts",
        sa.Column("event_id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("received_at", _timestamp(), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("request_row_id", _uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_ingest_receipts_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("event_id", name="pk_ingest_receipts"),
    )
    op.create_index("ix_ingest_receipts_project_id", "ingest_receipts", ["project_id"])
    op.create_table(
        "pricing_rates",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("effective_from", _timestamp(), nullable=False),
        sa.Column("effective_to", _timestamp(), nullable=True),
        sa.Column("input_microusd_per_million", sa.BigInteger(), nullable=False),
        sa.Column("output_microusd_per_million", sa.BigInteger(), nullable=False),
        sa.Column("cached_input_microusd_per_million", sa.BigInteger(), nullable=True),
        sa.Column("reasoning_microusd_per_million", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.String(length=255), nullable=False),
        sa.Column("source_version", sa.String(length=64), nullable=False),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.CheckConstraint(
            "input_microusd_per_million >= 0", name="ck_pricing_rates_input_rate_nonnegative"
        ),
        sa.CheckConstraint(
            "output_microusd_per_million >= 0", name="ck_pricing_rates_output_rate_nonnegative"
        ),
        sa.CheckConstraint(
            "cached_input_microusd_per_million IS NULL OR cached_input_microusd_per_million >= 0",
            name="ck_pricing_rates_cached_rate_nonnegative",
        ),
        sa.CheckConstraint(
            "reasoning_microusd_per_million IS NULL OR reasoning_microusd_per_million >= 0",
            name="ck_pricing_rates_reasoning_rate_nonnegative",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_pricing_rates"),
        sa.UniqueConstraint(
            "provider", "model", "effective_from", name="uq_pricing_rates_provider"
        ),
    )
    op.create_index("ix_pricing_rates_provider", "pricing_rates", ["provider"])
    op.create_index("ix_pricing_rates_model", "pricing_rates", ["model"])
    op.create_table(
        "llm_requests",
        sa.Column("started_at", _timestamp(), nullable=False),
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("event_id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("ended_at", _timestamp(), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("operation", sa.String(length=80), nullable=False),
        sa.Column("environment", sa.String(length=48), nullable=False),
        sa.Column("feature", sa.String(length=120), nullable=True),
        sa.Column("team", sa.String(length=80), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_category", sa.String(length=80), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cached_input_tokens", sa.Integer(), nullable=False),
        sa.Column("reasoning_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("ttft_ms", sa.Float(), nullable=True),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column("span_id", sa.String(length=128), nullable=True),
        sa.Column("parent_span_id", sa.String(length=128), nullable=True),
        sa.Column("session_hash", sa.String(length=200), nullable=True),
        sa.Column("user_hash", sa.String(length=200), nullable=True),
        sa.Column("prompt_hash", sa.String(length=128), nullable=True),
        sa.Column("response_hash", sa.String(length=128), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("provider_cost_microusd", sa.BigInteger(), nullable=True),
        sa.Column("calculated_cost_microusd", sa.BigInteger(), nullable=True),
        sa.Column("pricing_status", sa.String(length=32), nullable=False),
        sa.Column("pricing_rate_id", _uuid(), nullable=True),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.CheckConstraint("input_tokens >= 0", name="ck_llm_requests_input_tokens_nonnegative"),
        sa.CheckConstraint("output_tokens >= 0", name="ck_llm_requests_output_tokens_nonnegative"),
        sa.CheckConstraint(
            "cached_input_tokens >= 0", name="ck_llm_requests_cached_tokens_nonnegative"
        ),
        sa.CheckConstraint(
            "reasoning_tokens >= 0", name="ck_llm_requests_reasoning_tokens_nonnegative"
        ),
        sa.CheckConstraint("total_tokens >= 0", name="ck_llm_requests_total_tokens_nonnegative"),
        sa.CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0", name="ck_llm_requests_latency_nonnegative"
        ),
        sa.CheckConstraint(
            "ttft_ms IS NULL OR ttft_ms >= 0", name="ck_llm_requests_ttft_nonnegative"
        ),
        sa.CheckConstraint(
            "provider_cost_microusd IS NULL OR provider_cost_microusd >= 0",
            name="ck_llm_requests_provider_cost_nonnegative",
        ),
        sa.CheckConstraint(
            "calculated_cost_microusd IS NULL OR calculated_cost_microusd >= 0",
            name="ck_llm_requests_calculated_cost_nonnegative",
        ),
        sa.PrimaryKeyConstraint("started_at", "id", name="pk_llm_requests"),
    )
    op.create_index("ix_llm_requests_event_id", "llm_requests", ["event_id"])
    op.create_index("ix_llm_requests_project_id", "llm_requests", ["project_id"])
    op.create_index("ix_llm_requests_trace_id", "llm_requests", ["trace_id"])
    op.create_index("ix_llm_requests_project_started", "llm_requests", ["project_id", "started_at"])
    op.create_index(
        "ix_llm_requests_provider_model_started",
        "llm_requests",
        ["provider", "model", "started_at"],
    )
    op.create_index("ix_llm_requests_status_started", "llm_requests", ["status", "started_at"])
    op.create_table(
        "quality_signals",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("event_id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("metric", sa.String(length=80), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("evaluator_version", sa.String(length=80), nullable=True),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.CheckConstraint(
            "score >= 0 AND score <= 1", name="ck_quality_signals_score_unit_interval"
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["ingest_receipts.event_id"],
            name="fk_quality_signals_event_id_ingest_receipts",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_quality_signals"),
    )
    op.create_index(
        "ix_quality_signals_project_metric_created",
        "quality_signals",
        ["project_id", "metric", "created_at"],
    )
    op.create_table(
        "feedback",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("event_id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.CheckConstraint("score >= -1 AND score <= 1", name="ck_feedback_score_supported_range"),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["ingest_receipts.event_id"],
            name="fk_feedback_event_id_ingest_receipts",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_feedback"),
    )
    op.create_index("ix_feedback_project_created", "feedback", ["project_id", "created_at"])
    op.create_table(
        "budgets",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("period", sa.String(length=32), nullable=False),
        sa.Column("limit_microusd", sa.BigInteger(), nullable=False),
        sa.Column("warning_percent", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.Column("updated_at", _timestamp(), nullable=False),
        sa.CheckConstraint("limit_microusd > 0", name="ck_budgets_limit_positive"),
        sa.CheckConstraint(
            "warning_percent > 0 AND warning_percent <= 100",
            name="ck_budgets_warning_percent_range",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_budgets_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_budgets"),
    )
    op.create_index("ix_budgets_project_id", "budgets", ["project_id"])
    op.create_table(
        "alert_rules",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("rule_type", sa.String(length=48), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("window_minutes", sa.Integer(), nullable=False),
        sa.Column("cooldown_minutes", sa.Integer(), nullable=False),
        sa.Column("minimum_samples", sa.Integer(), nullable=False),
        sa.Column("channels", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_evaluated_at", _timestamp(), nullable=True),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.Column("updated_at", _timestamp(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_alert_rules_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_alert_rules"),
    )
    op.create_index("ix_alert_rules_project_id", "alert_rules", ["project_id"])
    op.create_table(
        "alert_incidents",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("rule_id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=False),
        sa.Column("fingerprint", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("observed_value", sa.Float(), nullable=False),
        sa.Column("threshold_value", sa.Float(), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("group_value", sa.String(length=160), nullable=True),
        sa.Column("rationale", sa.String(length=500), nullable=False),
        sa.Column("window_start", _timestamp(), nullable=False),
        sa.Column("window_end", _timestamp(), nullable=False),
        sa.Column("opened_at", _timestamp(), nullable=False),
        sa.Column("acknowledged_at", _timestamp(), nullable=True),
        sa.Column("recovered_at", _timestamp(), nullable=True),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["alert_rules.id"],
            name="fk_alert_incidents_rule_id_alert_rules",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_alert_incidents"),
        sa.UniqueConstraint("rule_id", "fingerprint", name="uq_alert_incidents_rule_id"),
    )
    op.create_index("ix_alert_incidents_rule_id", "alert_incidents", ["rule_id"])
    op.create_index(
        "ix_alert_incidents_project_status_opened",
        "alert_incidents",
        ["project_id", "status", "opened_at"],
    )
    op.create_table(
        "alert_deliveries",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("incident_id", _uuid(), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("response_classification", sa.String(length=80), nullable=True),
        sa.Column("sanitized_error", sa.String(length=300), nullable=True),
        sa.Column("attempted_at", _timestamp(), nullable=False),
        sa.Column("delivered_at", _timestamp(), nullable=True),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["alert_incidents.id"],
            name="fk_alert_deliveries_incident_id_alert_incidents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_alert_deliveries"),
        sa.UniqueConstraint(
            "incident_id", "channel", "attempt", name="uq_alert_deliveries_incident_id"
        ),
    )
    op.create_index("ix_alert_deliveries_incident_id", "alert_deliveries", ["incident_id"])
    op.create_table(
        "audit_events",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("project_id", _uuid(), nullable=True),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("actor_type", sa.String(length=48), nullable=False),
        sa.Column("actor_key_prefix", sa.String(length=32), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("created_at", _timestamp(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_audit_events"),
    )
    op.create_index("ix_audit_events_project_created", "audit_events", ["project_id", "created_at"])

    if bind.dialect.name == "postgresql":
        op.execute(
            "SELECT create_hypertable("
            "'llm_requests', by_range('started_at', INTERVAL '1 day'), if_not_exists => TRUE"
            ")"
        )
    _create_analytics_views(bind.dialect.name)


def _create_analytics_views(dialect_name: str) -> None:
    if dialect_name == "postgresql":
        statements = [
            """
            CREATE VIEW llm_metrics_5m AS
            SELECT
                time_bucket(INTERVAL '5 minutes', started_at) AS bucket,
                project_id, provider, model, environment, feature,
                COUNT(*) AS request_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(total_tokens) AS total_tokens,
                SUM(COALESCE(provider_cost_microusd, calculated_cost_microusd, 0)) AS cost_microusd,
                SUM(CASE WHEN provider_cost_microusd IS NULL AND calculated_cost_microusd IS NULL THEN 1 ELSE 0 END) AS unpriced_request_count,
                AVG(latency_ms) AS average_latency_ms
            FROM llm_requests
            GROUP BY 1, 2, 3, 4, 5, 6
            """,
            """
            CREATE VIEW llm_metrics_1h AS
            SELECT
                time_bucket(INTERVAL '1 hour', started_at) AS bucket,
                project_id, provider, model, environment, feature,
                COUNT(*) AS request_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(total_tokens) AS total_tokens,
                SUM(COALESCE(provider_cost_microusd, calculated_cost_microusd, 0)) AS cost_microusd,
                SUM(CASE WHEN provider_cost_microusd IS NULL AND calculated_cost_microusd IS NULL THEN 1 ELSE 0 END) AS unpriced_request_count,
                AVG(latency_ms) AS average_latency_ms
            FROM llm_requests
            GROUP BY 1, 2, 3, 4, 5, 6
            """,
            """
            CREATE VIEW llm_metrics_1d AS
            SELECT
                time_bucket(INTERVAL '1 day', started_at) AS bucket,
                project_id, provider, model, environment, feature,
                COUNT(*) AS request_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(total_tokens) AS total_tokens,
                SUM(COALESCE(provider_cost_microusd, calculated_cost_microusd, 0)) AS cost_microusd,
                SUM(CASE WHEN provider_cost_microusd IS NULL AND calculated_cost_microusd IS NULL THEN 1 ELSE 0 END) AS unpriced_request_count,
                AVG(latency_ms) AS average_latency_ms
            FROM llm_requests
            GROUP BY 1, 2, 3, 4, 5, 6
            """,
        ]
    else:
        statements = [
            """
            CREATE VIEW llm_metrics_5m AS
            SELECT
                datetime((CAST(strftime('%s', started_at) AS INTEGER) / 300) * 300, 'unixepoch') AS bucket,
                project_id, provider, model, environment, feature,
                COUNT(*) AS request_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(total_tokens) AS total_tokens,
                SUM(COALESCE(provider_cost_microusd, calculated_cost_microusd, 0)) AS cost_microusd,
                SUM(CASE WHEN provider_cost_microusd IS NULL AND calculated_cost_microusd IS NULL THEN 1 ELSE 0 END) AS unpriced_request_count,
                AVG(latency_ms) AS average_latency_ms
            FROM llm_requests
            GROUP BY 1, 2, 3, 4, 5, 6
            """,
            """
            CREATE VIEW llm_metrics_1h AS
            SELECT
                strftime('%Y-%m-%d %H:00:00', started_at) AS bucket,
                project_id, provider, model, environment, feature,
                COUNT(*) AS request_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(total_tokens) AS total_tokens,
                SUM(COALESCE(provider_cost_microusd, calculated_cost_microusd, 0)) AS cost_microusd,
                SUM(CASE WHEN provider_cost_microusd IS NULL AND calculated_cost_microusd IS NULL THEN 1 ELSE 0 END) AS unpriced_request_count,
                AVG(latency_ms) AS average_latency_ms
            FROM llm_requests
            GROUP BY 1, 2, 3, 4, 5, 6
            """,
            """
            CREATE VIEW llm_metrics_1d AS
            SELECT
                strftime('%Y-%m-%d 00:00:00', started_at) AS bucket,
                project_id, provider, model, environment, feature,
                COUNT(*) AS request_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(total_tokens) AS total_tokens,
                SUM(COALESCE(provider_cost_microusd, calculated_cost_microusd, 0)) AS cost_microusd,
                SUM(CASE WHEN provider_cost_microusd IS NULL AND calculated_cost_microusd IS NULL THEN 1 ELSE 0 END) AS unpriced_request_count,
                AVG(latency_ms) AS average_latency_ms
            FROM llm_requests
            GROUP BY 1, 2, 3, 4, 5, 6
            """,
        ]

    for statement in statements:
        op.execute(statement)


def downgrade() -> None:
    for suffix in ("1d", "1h", "5m"):
        op.execute(f"DROP VIEW IF EXISTS llm_metrics_{suffix}")
    for table in (
        "audit_events",
        "alert_deliveries",
        "alert_incidents",
        "alert_rules",
        "budgets",
        "feedback",
        "quality_signals",
        "llm_requests",
        "pricing_rates",
        "ingest_receipts",
        "api_keys",
        "projects",
        "workspaces",
    ):
        op.drop_table(table)
