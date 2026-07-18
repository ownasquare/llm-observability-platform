"""Record one provider-neutral request with TraceLedger."""

from __future__ import annotations

import os
from types import SimpleNamespace

from traceledger.sdk import TraceLedgerClient


def call_model() -> object:
    """Stand-in application call returning the same usage shape as many provider SDKs."""

    return SimpleNamespace(
        text="A concise model response.",
        usage=SimpleNamespace(input_tokens=120, output_tokens=42, total_tokens=162),
    )


def main() -> None:
    api_key = os.environ["TRACELEDGER_API_KEY"]
    base_url = os.getenv("TRACELEDGER_API_URL", "http://127.0.0.1:8011")

    with (
        TraceLedgerClient(base_url, api_key) as ledger,
        ledger.observe(
            provider="example-provider",
            model="example-chat-model",
            operation="chat",
            environment="development",
            feature="sdk_example",
        ) as observation,
    ):
        response = call_model()
        observation.set_response(response)
        observation.set_result(status="success")


if __name__ == "__main__":
    main()
