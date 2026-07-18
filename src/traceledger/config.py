"""Typed, secret-safe application configuration."""

from __future__ import annotations

from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings shared by API, dashboard, worker, and CLI."""

    model_config = SettingsConfigDict(
        env_prefix="TRACELEDGER_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    environment: Literal["development", "test", "production"] = "development"
    demo_mode: bool = True
    database_url: str = "sqlite:///./.data/traceledger.db"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8011, ge=1, le=65535)
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = Field(default=8511, ge=1, le=65535)
    api_url: str = "http://127.0.0.1:8011"
    admin_token: SecretStr | None = None
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:8511", "http://localhost:8511"]
    )
    trusted_hosts: list[str] = Field(
        default_factory=lambda: ["127.0.0.1", "localhost", "testserver"]
    )

    ingest_max_batch_size: int = Field(default=500, ge=1, le=500)
    ingest_max_body_bytes: int = Field(default=2_000_000, ge=1024, le=10_000_000)
    ingest_max_backfill_days: int = Field(default=90, ge=1, le=3650)
    ingest_max_future_seconds: int = Field(default=300, ge=0, le=3600)
    raw_retention_days: int = Field(default=90, ge=7, le=3650)
    analytics_cache_seconds: int = Field(default=15, ge=0, le=300)
    pricing_catalog_path: Path | None = None

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    json_logs: bool = False
    worker_interval_seconds: int = Field(default=60, ge=5, le=3600)
    worker_delivery_attempts: int = Field(default=3, ge=1, le=5)

    smtp_host: str | None = None
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "traceledger@localhost"
    alert_email_to: str | None = None
    slack_webhook_url: SecretStr | None = None

    @field_validator("pricing_catalog_path", mode="before")
    @classmethod
    def empty_catalog_path_is_unset(cls, value: object) -> object:
        """Allow copy-ready environment templates to leave the override blank."""

        return None if value == "" else value

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        """Accept conventional casing while rejecting unknown or numeric levels."""

        return value.strip().upper() if isinstance(value, str) else value

    @property
    def is_loopback(self) -> bool:
        """Whether the API is restricted to a loopback interface."""

        if self.api_host == "localhost":
            return True
        try:
            return ip_address(self.api_host).is_loopback
        except ValueError:
            return False

    @model_validator(mode="after")
    def validate_security_boundary(self) -> Settings:
        """Fail closed when an externally reachable API lacks shared-mode controls."""

        if self.environment == "production" and self.demo_mode:
            raise ValueError("TRACELEDGER_DEMO_MODE must be false in production")
        if not (self.is_loopback and self.demo_mode) and self.admin_token is None:
            raise ValueError(
                "TRACELEDGER_ADMIN_TOKEN is required unless loopback demo mode is active"
            )
        return self

    def safe_summary(self) -> dict[str, object]:
        """Return diagnostics that intentionally omit all credential values."""

        return {
            "environment": self.environment,
            "demo_mode": self.demo_mode,
            "database_backend": self.database_url.split(":", maxsplit=1)[0],
            "api_host": self.api_host,
            "api_port": self.api_port,
            "dashboard_port": self.dashboard_port,
            "smtp_configured": bool(self.smtp_host and self.alert_email_to),
            "slack_configured": self.slack_webhook_url is not None,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and memoize process configuration."""

    return Settings()
