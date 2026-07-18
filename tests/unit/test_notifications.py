from __future__ import annotations

import smtplib
from typing import Any, ClassVar

import httpx
import pytest

from traceledger.config import Settings
from traceledger.services.notifications import Notification, deliver, send_email, send_slack


class FakeSMTP:
    sent: ClassVar[list[Any]] = []
    logged_in: ClassVar[bool] = False

    def __init__(self, host: str, port: int, timeout: int) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout

    def __enter__(self):  # type: ignore[no-untyped-def]
        return self

    def __exit__(self, *args):  # type: ignore[no-untyped-def]
        return None

    def starttls(self) -> None:
        return None

    def login(self, username: str, password: str) -> None:
        del username, password
        self.logged_in = True

    def send_message(self, message) -> None:  # type: ignore[no-untyped-def]
        self.sent.append(message)


def test_email_not_configured_and_success(monkeypatch: pytest.MonkeyPatch) -> None:
    notification = Notification(subject="Cost alert", body="No request content")
    assert send_email(Settings(_env_file=None), notification).classification == "not_configured"

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    settings = Settings(
        smtp_host="mailpit",
        alert_email_to="alerts@example.test",
        smtp_username="user",
        smtp_password="password",
        _env_file=None,
    )
    result = send_email(settings, notification)

    assert result.status == "delivered"
    assert result.classification == "smtp_accepted"
    assert "No request content" in FakeSMTP.sent[-1].get_content()


def test_email_failure_is_sanitized(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingSMTP(FakeSMTP):
        def send_message(self, message) -> None:  # type: ignore[no-untyped-def]
            del message
            raise smtplib.SMTPException("server included private recipient")

    monkeypatch.setattr(smtplib, "SMTP", FailingSMTP)
    settings = Settings(
        smtp_host="mailpit",
        alert_email_to="private@example.test",
        _env_file=None,
    )
    result = send_email(settings, Notification(subject="Alert", body="Safe"))

    assert result.status == "failed"
    assert result.sanitized_error == "SMTPException: delivery failed"
    assert "private@example.test" not in (result.sanitized_error or "")


def test_slack_success_http_error_and_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(slack_webhook_url="https://hooks.example.test/private", _env_file=None)
    notification = Notification(subject="Latency", body="P95 crossed")

    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(200, request=httpx.Request("POST", args[0])),
    )
    assert send_slack(settings, notification).status == "delivered"

    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(503, request=httpx.Request("POST", args[0])),
    )
    unavailable = send_slack(settings, notification)
    assert unavailable.classification == "http_5xx"
    assert "private" not in (unavailable.sanitized_error or "")

    def fail(*args, **kwargs):  # type: ignore[no-untyped-def]
        del args, kwargs
        raise httpx.ConnectError("secret host")

    monkeypatch.setattr(httpx, "post", fail)
    assert send_slack(settings, notification).classification == "network_error"


def test_dispatch_rejects_unsupported_channel() -> None:
    result = deliver(
        Settings(_env_file=None),
        channel="pager",
        notification=Notification(subject="Test", body="Test"),
    )
    assert result.classification == "unsupported_channel"
