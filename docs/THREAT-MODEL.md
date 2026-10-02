# Threat model

Passrail is coordination infrastructure. It may hold live claim capability tokens and durable evidence about consequential work.

## Assets

Protect:

- the SQLite database and WAL/SHM sidecars;
- live claim tokens;
- execution-grant signing keys used by an external executor integration;
- immutable envelope/transition/receipt evidence;
- authority references and versions used for reconciliation.

## Trust boundaries

Passrail trusts the local OS account/process that can read/write its database.

Passrail does **not** authenticate remote users because Passrail exposes no network service.

Network/API authentication belongs to whichever transport or executor a deployment chooses.

## Capability tokens

A claim token authorizes settlement of one current claim.

It is cryptographically random, returned only on successful claim, hidden from inspect/list/replay surfaces, rejected after lease expiry, replaced on a later claim, and unusable after the item leaves `CLAIMED`.

Treat claim tokens like short-lived secrets.

## Database file safety

For file-backed SQLite rails, Passrail:

- opens the DB/sidecars with owner-only mode;
- uses `O_NOFOLLOW` where the OS supports it;
- rejects non-regular DB/sidecar targets;
- forces existing DB/WAL/SHM files to `0600`;
- uses WAL + `synchronous=FULL` + foreign keys.

Do not put the database on a broadly shared filesystem or make it readable by unrelated users.

## Replay safety

Exact duplicate publication is intentionally idempotent.

Changed content under the same `(project, message_key)` identity is rejected.

For external side effects:

- choose `SAFE_RETRY` only when replay is truly safe;
- use `NO_AUTO_RETRY` when duplicate execution could be consequential;
- reconcile `UNKNOWN_OUTCOME` from canonical evidence rather than guessing.

## Project authority

Passrail cannot know whether an external action is still authorized.

Workers must re-read canonical project state before consequential execution.

`requires_human` is metadata, not an authorization engine.

## Execution grants

Passrail can mint an HMAC grant from a live claim for an external executor.

The signing key is not managed by core Passrail and must be at least 32 random bytes, readable only by intended local components, rotated if exposed, and separate from unrelated credentials.

An executor must independently verify signature, audience, expiry, exact request digest, and its own local policy before acting.

## Denial of service / storage growth

Envelope payloads and completion receipts are bounded to 256 KiB canonical JSON.

Deployments should still monitor disk space and archive safe terminal history according to policy.

## Local compromise

If an attacker has arbitrary code execution as the same OS account that owns the Passrail DB, Passrail cannot protect itself from that attacker.

The security boundary is:

> OS account/filesystem authority first; Passrail invariants second.

## Backups

Backups can contain coordination evidence and, depending on timing, live claim capability state.

Treat backups like the live DB: restrict permissions, encrypt at rest where appropriate, keep them outside the same failure domain, and restore-test them.

Use `scripts/backup.py`, which uses SQLite's backup API and creates the destination `0600`.

## Vulnerability reporting

See [../SECURITY.md](../SECURITY.md).
