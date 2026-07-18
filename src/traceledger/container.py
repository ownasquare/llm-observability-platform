"""Process-level dependency container."""

from __future__ import annotations

from dataclasses import dataclass

from traceledger.config import Settings, get_settings
from traceledger.db.session import Database, create_database


@dataclass(frozen=True)
class Container:
    settings: Settings
    database: Database

    @classmethod
    def build(cls, settings: Settings | None = None) -> Container:
        resolved = settings or get_settings()
        return cls(settings=resolved, database=create_database(resolved.database_url))

    def close(self) -> None:
        self.database.dispose()
