# Security Policy

## Supported versions

Security fixes target the current `0.1.x` development line. Older snapshots and forks may not
receive coordinated fixes.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability or include credentials, customer data,
prompt content, response content, exploit payloads, or live webhook URLs in a report.

Use the repository host's private security-advisory feature when available. If this copy is not
hosted with private advisories, contact the repository owner through an established private channel
and request a secure reporting path before sending technical details.

Include:

- The affected version or commit
- The affected endpoint, SDK method, worker path, or deployment surface
- Reproduction steps using synthetic data
- Expected and observed behavior
- The impact and any known prerequisites
- A minimal remediation suggestion, if available

Maintainers should acknowledge receipt, reproduce the issue in an isolated environment, agree on a
disclosure timeline, and avoid publishing details before a fix and upgrade path exist.

## Security boundaries

- The default native configuration is a loopback-only development mode.
- Compose publishes local services on `127.0.0.1`; it is not a hosted-production recipe.
- Binding FastAPI beyond loopback requires `TRACELEDGER_ADMIN_TOKEN`.
- Production configuration must disable demo mode.
- Ingest keys are project-scoped bearer credentials. The database stores their hash and prefix, not
  the original key.
- The dashboard communicates with FastAPI and should not receive database, SMTP, or Slack secrets.
- Notification credentials come from environment configuration and must not be persisted in alert
  rules or delivery records.
- Raw prompts and responses are outside the event contract. Caller-generated irreversible hashes
  may be recorded.
- Starter pricing is editable reference data, not provider invoice truth.

## Deployment responsibility

Operators adapting TraceLedger for a shared environment are responsible for TLS termination,
identity and authorization appropriate to their users, secret management, network policy, database
backups, retention decisions, dependency updates, monitoring, and incident response. No hosted or
multi-tenant security assessment is implied by the local test suite.
