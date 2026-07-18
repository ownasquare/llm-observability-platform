from __future__ import annotations

import pytest
from pydantic import ValidationError

from traceledger.config import Settings


def test_defaults_are_loopback_and_use_dedicated_ports() -> None:
    settings = Settings(_env_file=None)

    assert settings.is_loopback is True
    assert settings.api_port == 8011
    assert settings.dashboard_port == 8511
    assert settings.safe_summary()["database_backend"] == "sqlite"


def test_non_loopback_requires_admin_token() -> None:
    with pytest.raises(ValidationError, match="ADMIN_TOKEN"):
        Settings(api_host="192.0.2.1", _env_file=None)


def test_non_loopback_accepts_secret_without_disclosing_it() -> None:
    settings = Settings(api_host="192.0.2.1", admin_token="super-secret", _env_file=None)

    assert settings.is_loopback is False
    assert "super-secret" not in repr(settings)
    assert "admin_token" not in settings.safe_summary()


@pytest.mark.parametrize(
    ("api_host", "demo_mode"),
    [
        ("127.0.0.1", False),
        ("192.0.2.1", True),
        ("192.0.2.1", False),
    ],
)
def test_admin_token_is_required_whenever_the_loopback_demo_bypass_is_inactive(
    api_host: str,
    demo_mode: bool,
) -> None:
    with pytest.raises(ValidationError, match="ADMIN_TOKEN"):
        Settings(api_host=api_host, demo_mode=demo_mode, _env_file=None)


@pytest.mark.parametrize(
    ("api_host", "demo_mode"),
    [
        ("127.0.0.1", False),
        ("192.0.2.1", True),
        ("192.0.2.1", False),
    ],
)
def test_admin_token_allows_every_non_bypass_startup_mode(
    api_host: str,
    demo_mode: bool,
) -> None:
    settings = Settings(
        api_host=api_host,
        demo_mode=demo_mode,
        admin_token="configured-admin-token",
        _env_file=None,
    )

    assert settings.admin_token is not None


def test_production_rejects_demo_mode() -> None:
    with pytest.raises(ValidationError, match="DEMO_MODE"):
        Settings(environment="production", demo_mode=True, _env_file=None)


def test_blank_optional_catalog_path_is_unset() -> None:
    settings = Settings(pricing_catalog_path="", _env_file=None)

    assert settings.pricing_catalog_path is None


def test_log_level_is_normalized_and_rejects_unknown_values() -> None:
    assert Settings(log_level="warning", _env_file=None).log_level == "WARNING"

    with pytest.raises(ValidationError, match="log_level"):
        Settings(log_level="verbose", _env_file=None)


def test_ingest_batch_setting_cannot_exceed_the_public_contract() -> None:
    assert Settings(ingest_max_batch_size=500, _env_file=None).ingest_max_batch_size == 500

    with pytest.raises(ValidationError, match="less than or equal to 500"):
        Settings(ingest_max_batch_size=501, _env_file=None)
