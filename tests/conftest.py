from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from traceledger.api.app import create_app
from traceledger.config import Settings


@pytest.fixture
def api_client() -> Iterator[TestClient]:
    settings = Settings(
        environment="test",
        demo_mode=True,
        database_url="sqlite:///:memory:",
        _env_file=None,
    )
    with TestClient(create_app(settings)) as client:
        yield client
