# Security policy

Passrail may hold live claim capabilities and evidence about consequential work.

## Supported version

Security fixes target the latest public release and `main`.

## Reporting a vulnerability

Do **not** publish credentials, live claim capabilities, execution-grant keys, database contents, exploit details, or proof-of-concept material in a public issue.

Use GitHub Private Vulnerability Reporting / Security Advisories when available. If private reporting is unavailable, open only a minimal public issue asking maintainers to establish a private reporting channel.

## Deployment rules

- Keep the Passrail DB, WAL, SHM, backups, and grant-signing keys private to the intended OS account(s).
- Do not expose the database through a public share or web server.
- Do not log live claim capabilities.
- Use `SAFE_RETRY` only for operations that are actually safe to replay.
- Use `NO_AUTO_RETRY` for consequential side effects that must be reconciled after ambiguity.
- Re-read canonical project authority before consequential action.
- Treat `UNKNOWN_OUTCOME` as a stop/reconcile state, never as permission to retry.
- Back up with SQLite's backup API and test restores.
- Treat `requires_human` as metadata, not enforcement.

See [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).

## Public/private boundary

The public repository must not include production database files or backups, real claim capabilities, execution-grant signing keys, maintainer host/account identifiers, operational incident logs, private project/adopter details, or internal runbook history.

Public releases are generated from a sanitized release tree rather than by changing the private development repository's visibility in place.
