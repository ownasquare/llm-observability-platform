# Changelog

All notable changes to TraceLedger are documented here. The project follows semantic versioning and
the structure of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- Validation and product hardening continue toward the first portfolio release.

## [0.1.0] - 2026-07-18

### Added

- Provider-neutral, content-free LLM event and feedback contracts.
- Project-scoped ingest-key primitives and idempotent receipt storage.
- Effective-dated, integer micro-USD cost attribution with explicit unpriced usage.
- PostgreSQL/TimescaleDB schema, portable SQLite support, and time-bucketed analytics views.
- Deterministic alert decision contracts for spend, reliability, latency, and quality.
- Synchronous Python instrumentation with direct and bounded-buffer delivery modes.
- FastAPI, Streamlit, worker, TimescaleDB, and Mailpit local packaging.
- Credential-free unit and Compose contract tests.

### Security

- Metadata-only telemetry excludes raw prompts and responses.
- Ingest-key storage retains only a digest and non-secret prefix.
- Local Compose ports bind to loopback and application containers run read-only without Linux
  capabilities.

### Proof boundary

- This source release does not by itself establish hosted deployment, production TLS, external
  identity-provider login, live Slack/SMTP delivery, provider billing reconciliation, or paid-model
  calibration.
