"""Advisory-locked alert evaluation loop."""

from __future__ import annotations

import signal
import threading
import time
from datetime import datetime
from types import FrameType

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session

from traceledger.config import Settings
from traceledger.container import Container
from traceledger.db.session import Database
from traceledger.domain.alerts import AlertDecision
from traceledger.logging import configure_logging
from traceledger.services.alerts import evaluate_all

ADVISORY_LOCK_ID = 838_427_117
_sqlite_lock = threading.Lock()


class AlertWorker:
    """Evaluate persisted rules with a single authoritative writer."""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self._stop = threading.Event()
        self.logger = structlog.get_logger("traceledger.worker")

    def _try_lock(self, session: Session) -> bool:
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            return bool(
                session.scalar(
                    text("SELECT pg_try_advisory_lock(:lock_id)"),
                    {"lock_id": ADVISORY_LOCK_ID},
                )
            )
        return _sqlite_lock.acquire(blocking=False)

    def _unlock(self, session: Session) -> None:
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            session.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": ADVISORY_LOCK_ID},
            )
        elif _sqlite_lock.locked():
            _sqlite_lock.release()

    def run_once(
        self,
        *,
        now: datetime | None = None,
        send_notifications: bool = True,
    ) -> list[AlertDecision]:
        started = time.perf_counter()
        try:
            with self.database.session() as session:
                backend = session.bind.dialect.name if session.bind is not None else "unknown"
                if not self._try_lock(session):
                    self.logger.info("alert_worker_lock_unavailable", database_backend=backend)
                    return []
                self.logger.debug("alert_worker_lock_acquired", database_backend=backend)
                try:
                    decisions = evaluate_all(
                        session,
                        self.settings,
                        now=now,
                        send_notifications=send_notifications,
                    )
                finally:
                    self._unlock(session)
            self.logger.info(
                "alert_worker_cycle_complete",
                decision_count=len(decisions),
                notifications_enabled=send_notifications,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            return decisions
        except Exception as error:
            self.logger.error(
                "alert_worker_cycle_failed",
                error_type=type(error).__name__[:80],
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            raise

    def stop(self, signum: int | None = None, frame: FrameType | None = None) -> None:
        del frame
        self.logger.info("alert_worker_stop_requested", signal=signum)
        self._stop.set()

    def run_forever(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        self.logger.info(
            "alert_worker_started",
            interval_seconds=self.settings.worker_interval_seconds,
        )
        try:
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception:
                    self.logger.info(
                        "alert_worker_cycle_retry_scheduled",
                        retry_seconds=self.settings.worker_interval_seconds,
                    )
                self._stop.wait(self.settings.worker_interval_seconds)
        finally:
            self.logger.info("alert_worker_stopped")


def main() -> None:
    container = Container.build()
    try:
        configure_logging(container.settings)
        AlertWorker(container.database, container.settings).run_forever()
    finally:
        container.close()
