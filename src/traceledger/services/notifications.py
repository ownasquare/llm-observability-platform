"""Privacy-safe SMTP and Slack alert delivery adapters."""

from __future__ import annotations

import smtplib
from dataclasses import dataclass
from email.message import EmailMessage

import httpx

from traceledger.config import Settings


@dataclass(frozen=True)
class Notification:
    subject: str
    body: str


@dataclass(frozen=True)
class DeliveryResult:
    status: str
    classification: str
    sanitized_error: str | None = None


def _safe_failure(error: Exception) -> str:
    """Classify failures without persisting URLs, recipients, or server responses."""

    return f"{type(error).__name__}: delivery failed"


def send_email(settings: Settings, notification: Notification) -> DeliveryResult:
    if not settings.smtp_host or not settings.alert_email_to:
        return DeliveryResult(status="skipped", classification="not_configured")
    message = EmailMessage()
    message["Subject"] = notification.subject
    message["From"] = settings.smtp_from
    message["To"] = settings.alert_email_to
    message.set_content(notification.body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_username and settings.smtp_password:
                smtp.starttls()
                smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        return DeliveryResult(
            status="failed",
            classification="smtp_error",
            sanitized_error=_safe_failure(exc),
        )
    return DeliveryResult(status="delivered", classification="smtp_accepted")


def send_slack(settings: Settings, notification: Notification) -> DeliveryResult:
    if settings.slack_webhook_url is None:
        return DeliveryResult(status="skipped", classification="not_configured")
    try:
        response = httpx.post(
            settings.slack_webhook_url.get_secret_value(),
            json={"text": f"*{notification.subject}*\n{notification.body}"},
            timeout=10.0,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return DeliveryResult(
            status="failed",
            classification=f"http_{exc.response.status_code // 100}xx",
            sanitized_error=_safe_failure(exc),
        )
    except httpx.HTTPError as exc:
        return DeliveryResult(
            status="failed",
            classification="network_error",
            sanitized_error=_safe_failure(exc),
        )
    return DeliveryResult(status="delivered", classification="http_2xx")


def deliver(
    settings: Settings,
    *,
    channel: str,
    notification: Notification,
) -> DeliveryResult:
    if channel == "email":
        return send_email(settings, notification)
    if channel == "slack":
        return send_slack(settings, notification)
    return DeliveryResult(status="skipped", classification="unsupported_channel")
