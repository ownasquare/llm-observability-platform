"""Engine and transaction lifecycle helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from traceledger.db.base import Base


@dataclass(frozen=True)
class Database:
    """Process-level database resources with explicit transaction ownership."""

    engine: Engine
    session_factory: sessionmaker[Session]

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Commit on success and roll back on every exception."""

        session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def create_schema(self) -> None:
        """Create portable tables for isolated tests.

        Production startup must use Alembic so Timescale-specific operations
        and aggregate views are installed as part of the deployment history.
        """

        import traceledger.db.models  # noqa: F401

        Base.metadata.create_all(self.engine)

    def dispose(self) -> None:
        self.engine.dispose()


def create_database(database_url: str, *, echo: bool = False) -> Database:
    """Create a SQLAlchemy database facade for SQLite or PostgreSQL."""

    ensure_sqlite_parent(database_url)
    kwargs: dict[str, object] = {"pool_pre_ping": True, "echo": echo}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if database_url in {"sqlite://", "sqlite:///:memory:"}:
            kwargs["poolclass"] = StaticPool

    engine = create_engine(database_url, **kwargs)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return Database(engine=engine, session_factory=factory)


def ensure_sqlite_parent(database_url: str) -> None:
    """Create only the explicit parent directory for a file-backed SQLite URL."""

    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return
    path_text = database_url.removeprefix(prefix)
    if path_text in {"", ":memory:"}:
        return
    Path(path_text).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
