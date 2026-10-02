# Changelog

## 0.1.0

Initial public release.

- SQLite-backed durable work identity, queues, claims, leases, and receipts.
- Idempotent exact publication with conflicting replay rejection.
- `SAFE_RETRY` and `NO_AUTO_RETRY` semantics.
- Explicit `UNKNOWN_OUTCOME` fencing and evidence-driven reconciliation.
- Dead-letter/blocked visibility and safe archival.
- Owner-only DB/WAL/SHM hardening.
- Optional request-bound HMAC execution grants for external executors such as Bridger.
- JSON CLI and importable standard-library-only Python package.
- Immutable exact-release installer, SQLite backup helper, synthetic shadow proof, and restart/restore soak tests.
