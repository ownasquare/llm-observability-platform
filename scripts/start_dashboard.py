"""Start the TraceLedger Streamlit operations console."""

from __future__ import annotations

from pathlib import Path

from streamlit.web import cli as streamlit_cli

from traceledger.config import get_settings


def main() -> None:
    """Launch the canonical dashboard module with validated network settings."""

    settings = get_settings()
    application = Path(__file__).parents[1] / "src/traceledger/dashboard/app.py"
    streamlit_cli.main(
        args=[
            "run",
            str(application),
            f"--server.address={settings.dashboard_host}",
            f"--server.port={settings.dashboard_port}",
            "--server.headless=true",
            "--browser.gatherUsageStats=false",
        ],
        prog_name="streamlit",
    )


if __name__ == "__main__":
    main()
