"""Start the durable TraceLedger alert worker."""

from __future__ import annotations

from traceledger.worker.runner import main as run_worker


def main() -> None:
    """Run alert evaluation and notification delivery until terminated."""

    run_worker()


if __name__ == "__main__":
    main()
