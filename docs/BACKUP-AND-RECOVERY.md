# Backup and recovery

Passrail uses SQLite WAL mode. Do not treat a blind copy of a live main database file as a complete backup.

## Create a consistent backup

Run:

```bash
python3 scripts/backup.py \
  /path/to/passrail.sqlite3 \
  /safe/path/passrail-backup.sqlite3
```

The script uses SQLite's backup API, creates the destination exclusively, sets destination permissions to `0600`, and verifies the copy.

It refuses to overwrite an existing destination.

## Restore

1. Stop all Passrail clients/workers.
2. Preserve the current broken/suspect DB and sidecars for investigation.
3. Restore to a **new database path** when possible.
4. Point clients at the restored path.
5. Run `passrail health`.
6. Inspect `BLOCKED`, `DEAD_LETTER`, and especially `UNKNOWN_OUTCOME` items before resuming automation.

Never pair a restored main database with stale WAL/SHM files from another database instance.

## What a backup may contain

A backup can contain work envelopes, authority references, transition history, receipts, current claim capability state, and reconciliation evidence.

Protect backups with the same confidentiality expectations as the live rail.

## Release rollback

Code rollback and data rollback are separate.

The release installer keeps exact immutable code releases. If a future schema-changing release exists, only run an older release against a database schema it explicitly supports.

Preserve a verified DB backup before allowing a new release to open or migrate production data.

## Share your experience

Did the recovery guidance help? What failure or recovery scenario needs a clearer explanation? [Leave a comment in Discussions](https://github.com/TheSpyglassofOdysseus/passrail/discussions/1). Please omit credentials, private data and sensitive infrastructure details.
