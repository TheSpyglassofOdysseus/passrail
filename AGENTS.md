# Passrail engineering contract

Passrail is coordination infrastructure. Safety, reproducibility, and boring operation outrank feature count.

## Start

- Fetch and inspect `origin/main`, open PRs/worktrees, and active processes.
- Record the exact base SHA before editing.
- Preserve existing dirty or unique work; never reset it away.
- Prefer one issue / branch / worktree per change.

## Invariants

- Identical publication is idempotent; conflicting publication under the same identity is rejected.
- Claim acquisition is serialized and exactly one consumer can own a current claim.
- A stale/wrong claim capability can never finalize work.
- Live claim capabilities are returned only by successful claim; inspection/list/replay surfaces must never reveal another worker's capability.
- Consequential (`NO_AUTO_RETRY`) work never auto-replays after uncertain execution.
- State transition + receipt/audit evidence is atomic.
- `BLOCKED` and `UNKNOWN_OUTCOME` remain machine-visible and cannot be archived away.
- Core Passrail does not mutate project state, invoke models, depend on GitHub at runtime, or own network transport.
- Project adapters must re-read canonical project authority before consequential action.
- One fact has one authoritative home. Passrail stores coordination state and references, not copies of project records, issue bodies, diffs, logs, or test reports.
- Payloads and completion receipts remain bounded coordination metadata.

## Evidence

Every merge candidate requires focused tests, full tests, compile/static checks, `git diff --check`, failure injection for altered safety boundaries, and independent/counter-review for consequential changes.

Completion claims should name the exact SHA and exact evidence.
