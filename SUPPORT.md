# TraceLedger Support

## Start here

For setup or runtime problems, review `README.md` and `docs/troubleshooting.md`, then run:

```bash
uv run traceledger doctor
docker compose config --quiet
docker compose ps
```

`doctor` and Compose status output should describe configuration and service health without
printing credential values.

## Bug reports

Open a repository issue with:

- TraceLedger version or commit
- Operating system, Python version, and Docker/Compose versions when relevant
- Native or Compose launch mode
- Exact command that failed
- Sanitized error output
- Minimal synthetic reproduction
- Expected and observed behavior

Remove bearer tokens, database URLs containing passwords, Slack webhooks, SMTP credentials,
customer identifiers, prompt/response content, and proprietary tags before sharing logs.

## Feature requests

Describe the operator job, the decision the feature should enable, the expected scale, and the
required proof boundary. For pricing or provider integrations, explain how rate provenance and
effective dates will remain auditable.

## Security issues

Do not file suspected vulnerabilities publicly. Follow `SECURITY.md`.

## Scope of support

The repository documents a local portfolio deployment. Hosted operations, identity-provider
configuration, external SMTP/Slack delivery, provider invoice reconciliation, and model-provider
availability are operator-owned unless a separate support agreement states otherwise.
