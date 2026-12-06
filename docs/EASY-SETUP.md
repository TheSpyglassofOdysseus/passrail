# Easy setup

Passrail is intentionally simpler to install than Bridger because it has no daemon or network service.

The happy path is:

> **install → initialize → health check → publish/claim**

## Requirements

- Linux with Python 3.10+
- Git for the exact-release installer
- a local filesystem that supports SQLite locking

No API key, cloud account, domain, database server, broker, container runtime, or background daemon is required.

## Install from a public release checkout

Clone the release you want, inspect it, then run:

```bash
./scripts/quick-install.sh
```

The default user-local layout is:

```text
~/.local/share/passrail/
  releases/<commit>/
  current -> releases/<commit>

~/.local/bin/passrail
~/.local/state/passrail/passrail.sqlite3
~/.config/passrail/env
```

The installer uses Passrail's immutable exact-release installer underneath, initializes the database, verifies health, and does not open any network listener.

If `~/.local/bin` is not on your shell `PATH`, it prints the exact export to add.

## Verify

```bash
passrail health
```

A new healthy rail reports JSON and exits 0.

## First item

```bash
cat > /tmp/passrail-work.json <<'JSON'
{
  "project": "demo",
  "message_key": "task-1",
  "kind": "WORK_READY",
  "role": "worker",
  "priority": 0,
  "risk_class": "SAFE_RETRY",
  "payload": {"note": "hello from Passrail"}
}
JSON

passrail publish --file /tmp/passrail-work.json
passrail claim --project demo --role worker --consumer worker-1
```

The claim response contains a short-lived claim capability. Do not put that value in logs, Git, issue comments, screenshots, or prompts that do not need it.

## With Bridger

If Bridger is already installed, install Passrail under the OS account that owns the durable worker/executor and point intended local components at the same Passrail database.

Do not make the SQLite file world-readable or expose it through a public filesystem/share.

See [BRIDGER-INTEGRATION.md](BRIDGER-INTEGRATION.md).

## System/service installation

The user-local installer is deliberately conservative. For a system service, container, or dedicated service account, use [SYSTEM-INSTALL.md](SYSTEM-INSTALL.md) so ownership and backup policy are explicit.

## Remove Passrail

Passrail has no daemon to stop.

To remove only the installed code, remove the user-local release directory and launcher. Keep the database if you may need the coordination/evidence history.

Do not casually delete a rail containing unresolved `UNKNOWN_OUTCOME` or `BLOCKED` items.

## Share your experience

Did your first work item complete? What are you automating, and where did setup get difficult? [Leave a comment in Discussions](https://github.com/TheSpyglassofOdysseus/passrail/discussions/1). Please omit credentials, private data and sensitive infrastructure details.
