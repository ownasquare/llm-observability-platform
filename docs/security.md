# Security Architecture

TraceLedger's primary security decision is to collect operational metadata without becoming a
prompt/response store or model proxy. This reduces exposure, but telemetry, tags, hashes, costs, and
trace identifiers can still be sensitive.

## Data minimization

The strict event schema rejects unknown properties, including raw `prompt` and `response` fields.
Stored request data is limited to timing, provider/model, operation, environment, feature/team,
status/error type, token counts, cost, trace identifiers, caller-generated hashes, bounded tags, and
normalized quality signals.

Do not place secrets, personal data, proprietary prompt fragments, or response text in tags,
operation names, error types, trace IDs, feedback comments, or hashes. A plain unsalted hash of
guessable content may be reversible by dictionary attack; applications own an appropriate keyed or
salted hashing design.

## Authentication

### Project keys

Event and feedback routes require `Authorization: Bearer tlk_...`. Keys are high-entropy,
project-scoped credentials with explicit scopes. TraceLedger stores SHA-256 digest and a non-secret
prefix, compares digests in constant time, tracks last use, and honors revocation. Plaintext is
returned once at creation.

Because key entropy supplies resistance to offline guessing, a fast digest is appropriate for this
machine credential; it would not be appropriate for human passwords.

### Management access

Management, analytics, export, budget, pricing, and alert routes use `X-Admin-Token` outside
loopback demo mode. Configuration fails without an admin token whenever the loopback-and-demo
bypass is not active, and production fails when demo mode is enabled.

This is not user-level RBAC, OIDC, or multi-tenant identity. A shared deployment must place
TraceLedger behind a reviewed identity-aware access layer and decide who may view customer-level
telemetry, create keys, alter pricing, export data, and configure alerts.

## API safeguards

- Trusted-host and explicit CORS allowlists
- CORS credentials disabled
- Strict request models and 2 MB default body bound
- Batch, timestamp, cardinality, and length bounds
- UTC-aware time requirements
- Project ownership checks for receipt replay and feedback
- Request IDs and stable, content-limited error envelopes
- Spreadsheet formula neutralization in CSV export
- No user-submitted Slack URL or SMTP destination

The middleware validates declared `Content-Length` and enforces the same cumulative byte bound while
reading chunked or no-length request bodies. Production ingress should still independently enforce
body, connection, and rate limits as defense in depth. The application does not currently provide a
comprehensive edge rate limiter.

## Secret handling

Keep these values in a secret manager or protected runtime environment:

- `TRACELEDGER_ADMIN_TOKEN`
- Project ingest/feedback keys
- Database credentials
- `TRACELEDGER_SMTP_PASSWORD`
- `TRACELEDGER_SLACK_WEBHOOK_URL`

Compose applies a least-privilege environment split. Migration and seed receive database settings
only. The API receives database and admin settings but not SMTP or Slack settings. The worker
receives database and notification settings but no admin token. The dashboard receives the API URL
and admin token but neither database nor notification settings. These are process-boundary controls,
not a replacement for an external secret manager in a hosted deployment.

Rules store only channel names. Delivery history stores classifications and sanitized error types,
not webhook URLs, recipient addresses, SMTP server responses, or request content.

Never send environment dumps, `.env`, Compose-expanded configuration, or credential-bearing URLs to
support. Rotate any credential that reaches logs, screenshots, shell history, artifacts, or commits.

## Network and container posture

Local Compose publishes only on `127.0.0.1`. The shared application image runs as a non-root user;
each process drops all Linux capabilities, sets `no-new-privileges`, uses a read-only root
filesystem, and receives only a temporary writable `/tmp`.

These controls do not provide TLS, firewall policy, image signing, runtime isolation, managed secret
delivery, or host hardening. Mailpit is a development sink and should not be exposed or promoted as
production email infrastructure.

## Database security and retention

Timescale/PostgreSQL contains operational business data. Use encrypted transport and storage,
least-privilege roles, network isolation, monitored backups, tested restores, and audit controls in
a hosted environment.

The current migration does not install automated retention or compression. Operators must verify
actual deletion behavior rather than infer it from `RAW_RETENTION_DAYS`. Backups and exports need a
separate retention/deletion policy.

Alembic owns persistent schema creation. API startup does not create persistent tables, and demo
seeding must run only after `alembic upgrade head`; direct metadata creation is restricted to
isolated test-mode SQLite setup. This prevents an application process from silently bypassing the
reviewed Timescale extension, hypertable, view, and migration history.

An `event_id` is globally claimed. Reusing another project's event UUID returns a conflict instead
of exposing or overwriting the other project's request.

## Outbound notification risk

Slack delivery posts only to the operator-configured environment URL. SMTP sends only to the
operator-configured recipient. Notification text contains project UUID and operational metrics but
no prompt/response content. Treat even that metadata as sensitive.

Delivery confirmation is not exactly-once. A network ambiguity can cause an external service to
accept a notification that TraceLedger records as failed; downstream channels should tolerate
duplicates.

## Logging, metrics, and errors

Access logs contain route templates rather than raw URLs, plus method, status, duration, and request
ID. SDK errors and notification failures are sanitized and bounded. Prometheus labels use method,
route template, and status to avoid high-cardinality request identifiers.

Application and infrastructure logs still require access control, retention, redaction tests, and
alerting. Do not add request bodies or headers to logs during debugging.

## Known boundaries

The repository does not establish:

- Hosted penetration testing or threat-model review
- OIDC/SSO, user RBAC, SCIM, or tenant billing isolation
- Provider invoice authenticity
- External SMTP/Slack deliverability
- Automatic data-subject request workflows
- FIPS validation or regulated-industry certification
- Full OpenTelemetry distributed trace ingestion

Follow the private reporting process in the repository-level `SECURITY.md` for suspected
vulnerabilities.
