"""Instrument an OpenAI-compatible HTTP response without a provider SDK dependency."""

from __future__ import annotations

import os

import httpx

from traceledger.sdk import TraceLedgerClient


def main() -> None:
    traceledger_key = os.environ["TRACELEDGER_API_KEY"]
    traceledger_url = os.getenv("TRACELEDGER_API_URL", "http://127.0.0.1:8011")
    provider_key = os.environ["OPENAI_COMPATIBLE_API_KEY"]
    provider_url = os.environ["OPENAI_COMPATIBLE_BASE_URL"].rstrip("/")
    model = os.getenv("OPENAI_COMPATIBLE_MODEL", "example-chat-model")

    with (
        httpx.Client(
            base_url=provider_url,
            headers={"Authorization": f"Bearer {provider_key}"},
            timeout=httpx.Timeout(30.0, connect=5.0),
        ) as provider,
        TraceLedgerClient(traceledger_url, traceledger_key) as ledger,
        ledger.observe(
            provider="openai-compatible",
            model=model,
            operation="chat.completions",
            environment=os.getenv("APP_ENVIRONMENT", "development"),
            feature="sdk_example",
        ) as observation,
    ):
        response = provider.post(
            "/v1/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": "Summarize this request."}],
            },
        )
        response.raise_for_status()
        observation.set_response(response.json())
        observation.set_result(status="success")


if __name__ == "__main__":
    main()
