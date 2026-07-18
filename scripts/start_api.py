"""Start the TraceLedger FastAPI process with validated settings."""

from __future__ import annotations

import uvicorn

from traceledger.config import get_settings
from traceledger.logging import configure_logging


def main() -> None:
    """Run one API worker; horizontal process management belongs to the host."""

    settings = get_settings()
    configure_logging(settings)
    uvicorn.run(
        "traceledger.api.app:app",
        host=settings.api_host,
        port=settings.api_port,
        workers=1,
        access_log=False,
        proxy_headers=False,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
