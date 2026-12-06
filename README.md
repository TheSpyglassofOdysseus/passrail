# Passrail

**Durable coordination for AI workers and scheduled automation.**

## Share your experience

**[Tell us what you are building](https://github.com/TheSpyglassofOdysseus/passrail/discussions/1)** — questions, criticism, screenshots and unexpected uses are welcome. You do not need to contribute code. [Browse all discussions](https://github.com/TheSpyglassofOdysseus/passrail/discussions) or [report a bug](https://github.com/TheSpyglassofOdysseus/passrail/issues/new/choose). Please omit credentials, private data and sensitive infrastructure details.

Passrail is a small local queue/state rail built from Python's standard library and SQLite. It gives scheduled workers a safe way to publish work, claim it, record outcomes, retry only when allowed, and stop when an execution outcome is ambiguous.

Passrail **coordinates work; your project remains authoritative**.

It does not run models, execute project actions, open network ports, require GitHub at runtime, or replace your application's own database.

## Do I need Passrail?

You probably **do not** need Passrail if your AI only works interactively while you are watching the chat.

Passrail becomes useful when you want work to survive individual chats or processes:

- scheduled or unattended workers;
- producer → engineer → reviewer handoffs;
- work queues that must survive restarts;
- safe retries for idempotent operations;
- explicit fencing for consequential operations that must **not** be replayed after an uncertain result;
- durable evidence of what was claimed, attempted, completed, blocked, or reconciled.

If you use [Bridger](https://github.com/TheSpyglassofOdysseus/bridger), think of the split this way:

> **Bridger gives an AI hands on a machine. Passrail gives durable work a memory.**

Neither project requires the other at runtime.

## What Passrail is

Passrail has no server daemon in v0.1. It is an importable Python library plus a JSON CLI backed by one SQLite database.

The core loop is:

```text
publish work
    ↓
READY
    ↓
claim with a lease + capability token
    ↓
CLAIMED
    ↓
re-read the project's canonical authority
    ↓
act outside Passrail
    ↓
record DONE / FAILED / BLOCKED / UNKNOWN_OUTCOME
```

The two retry classes are deliberately explicit:

- `SAFE_RETRY` — an expired claim may return to `READY` while attempts remain.
- `NO_AUTO_RETRY` — an expired claim becomes `UNKNOWN_OUTCOME`; Passrail will not silently replay potentially consequential work.

## Safety properties

- Stable `(project, message_key)` identity makes exact replay idempotent and conflicting replay a hard error.
- Claims use unguessable capability tokens and finite leases.
- Claim tokens are returned only to the successful claimant and are omitted from inspect/list/replay surfaces.
- State transition + evidence writes are atomic SQLite transactions.
- SQLite runs with WAL, foreign keys, `synchronous=FULL`, and owner-only database/WAL/SHM files.
- `UNKNOWN_OUTCOME` requires explicit evidence-driven reconciliation.
- `BLOCKED` and unresolved `UNKNOWN_OUTCOME` cannot be archived away.
- Runtime code has no network/model/subprocess dependency.
- Payloads and receipts are capped at 256 KiB canonical JSON so Passrail does not become a second project database.

See [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Easy setup

Passrail only requires Python 3.10+ and SQLite support from the Python standard library. The v0.1 easy-install path is release-tested on Linux.

From a cloned public release:

```bash
./scripts/quick-install.sh
```

The user-local installer creates:

```text
~/.local/share/passrail/     immutable versioned releases
~/.local/bin/passrail        user-facing command
~/.local/state/passrail/     default user database
~/.config/passrail/env       PASSRAIL_DB helper
```

It initializes a local rail and runs a health check without opening any port or creating any background service.

Then:

```bash
passrail health
```

See [docs/EASY-SETUP.md](docs/EASY-SETUP.md).

## Five-minute example

Publish:

```bash
cat > /tmp/work.json <<'JSON'
{
  "project": "demo",
  "message_key": "task-001",
  "kind": "REVIEW_REQUIRED",
  "role": "reviewer",
  "priority": 50,
  "risk_class": "SAFE_RETRY",
  "authority_ref": "git:example",
  "authority_version": "abc123",
  "payload": {"summary": "Review the current canonical change"}
}
JSON

passrail publish --file /tmp/work.json
```

Claim:

```bash
passrail claim \
  --project demo \
  --role reviewer \
  --consumer reviewer-1
```

The claimant receives a `claim_token`. Treat it as a short-lived capability secret.

After doing the work and re-checking canonical project state:

```bash
cat > /tmp/receipt.json <<'JSON'
{"result":"review complete","authority_version":"abc123"}
JSON

passrail complete ITEM_ID \
  --token CLAIM_TOKEN \
  --receipt-file /tmp/receipt.json
```

## Project authority rule

Passrail stores **coordination metadata and stable references**, not copies of authoritative project records.

A worker should use `authority_ref` / `authority_version`, re-read the real source of truth, then decide whether it is still safe to act.

## CLI

Commands:

`init`, `publish`, `claim`, `inspect`, `list`, `complete`, `unknown`, `reconcile`, `fail`, `block`, `expire`, `health`, `export-terminal`, and `archive`.

Success is JSON on stdout. Expected validation/conflict/claim errors are JSON on stderr and exit 2. `health` exits 1 when operational attention is required.

## Bridger integration

Passrail can optionally mint short-lived execution grants bound to a live claim and one exact execution request. Bridger can verify and consume those grants as a narrow machine-execution boundary.

That integration is optional. Passrail remains useful with any worker/executor that follows its claim/authority/settlement contract.

See [docs/BRIDGER-INTEGRATION.md](docs/BRIDGER-INTEGRATION.md).

## Backups

Use SQLite's backup API rather than copying a live WAL database:

```bash
python3 scripts/backup.py \
  ~/.local/state/passrail/passrail.sqlite3 \
  /safe/location/passrail-backup.sqlite3
```

The backup script creates the destination exclusively as `0600` and verifies the backup.

See [docs/BACKUP-AND-RECOVERY.md](docs/BACKUP-AND-RECOVERY.md).

## Development

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
./scripts/check.sh
```

The gate includes failure injection, concurrency/idempotency tests, compile/static-boundary checks, a synthetic observation-only shadow proof, and a bounded process-restart/backup/restore soak.

## License

MIT. See [LICENSE](LICENSE).
