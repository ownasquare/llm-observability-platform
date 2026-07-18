"""FastAPI dependency boundaries for sessions and authentication."""

from __future__ import annotations

import hmac
from collections.abc import Iterator

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from traceledger.container import Container
from traceledger.db.models import APIKey
from traceledger.services.projects import AuthenticationError, authenticate_project_key


def get_container(request: Request) -> Container:
    return request.app.state.container  # type: ignore[no-any-return]


def get_session(container: Container = Depends(get_container)) -> Iterator[Session]:
    with container.database.session() as session:
        yield session


def require_admin(
    container: Container = Depends(get_container),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    settings = container.settings
    if settings.is_loopback and settings.demo_mode:
        return
    expected = settings.admin_token
    if (
        expected is None
        or x_admin_token is None
        or not hmac.compare_digest(x_admin_token, expected.get_secret_value())
    ):
        raise AuthenticationError("invalid admin token")


def require_project_key(
    authorization: str | None = Header(default=None, alias="Authorization"),
    session: Session = Depends(get_session),
) -> APIKey:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("project ingest key is required")
    plaintext = authorization.removeprefix("Bearer ").strip()
    return authenticate_project_key(session, plaintext, required_scope="ingest")


def require_feedback_key(
    authorization: str | None = Header(default=None, alias="Authorization"),
    session: Session = Depends(get_session),
) -> APIKey:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("project feedback key is required")
    plaintext = authorization.removeprefix("Bearer ").strip()
    return authenticate_project_key(session, plaintext, required_scope="feedback")
