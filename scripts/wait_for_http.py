"""Wait for a local HTTP health endpoint without exposing response content."""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit


def _positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("value must be greater than zero")
    return parsed


def _safe_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise argparse.ArgumentTypeError("URL must be HTTP(S) without credentials or fragments")
    return value


def wait_for_http(url: str, *, timeout: float, interval: float) -> bool:
    """Return when an endpoint responds successfully or the deadline expires."""

    deadline = time.monotonic() + timeout
    # The URL parser above permits only explicit HTTP(S) targets.
    request = urllib.request.Request(  # noqa: S310  # nosec B310
        url,
        headers={"User-Agent": "TraceLedger-readiness/0.1"},
        method="GET",
    )
    while time.monotonic() < deadline:
        try:
            # The request retains the already validated HTTP(S) URL.
            with urllib.request.urlopen(  # noqa: S310  # nosec B310
                request,
                timeout=min(5.0, interval + 1.0),
            ) as response:
                if 200 <= response.status < 400:
                    return True
        except (OSError, urllib.error.HTTPError, urllib.error.URLError):
            pass
        time.sleep(interval)
    return False


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and return a process-friendly readiness status."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", type=_safe_url)
    parser.add_argument("--timeout", type=_positive_float, default=90.0)
    parser.add_argument("--interval", type=_positive_float, default=0.5)
    arguments = parser.parse_args(argv)

    if wait_for_http(arguments.url, timeout=arguments.timeout, interval=arguments.interval):
        print(f"Ready: {arguments.url}")
        return 0
    print(f"Timed out waiting for {arguments.url}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
