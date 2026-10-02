# Passrail architecture

## Mission

Passrail is a durable local coordination rail for scheduled workers and automation.

It answers a narrow question:

> **What work is waiting, who currently owns the claim, and what durable outcome was recorded?**

It intentionally does **not** decide whether a deployment is correct, whether an external action is authorized, or whether project-specific business state is valid.

## Boundary

Passrail owns coordination truth:

- immutable work identity and envelope hashes;
- role/project queues;
- deterministic priority ordering;
- claims and leases;
- retry policy;
- explicit ambiguous outcomes;
- transition and receipt evidence;
- dead-letter visibility;
- health and archival.

Passrail does not own:

- source control or Git history;
- application/business data;
- model prompts or model execution;
- machine execution;
- project authorization;
- canonical project-state validation;
- network transport.

Projects and workers must re-read their canonical authority before consequential action.

## Runtime model

```text
producer / scheduler
        |
     publish
        |
    Passrail SQLite
        |
       claim
        |
worker / reviewer / executor
        |
re-read canonical project authority
        |
perform external action
        |
record durable outcome
```

Passrail is useful even while every worker is asleep. SQLite remains the coordination authority on disk.

## No runtime transport dependency

Passrail has no HTTP service and no networking code in its runtime package.

A caller may reach the machine through SSH, Tailscale, Bridger, a local process, a scheduler, a container, or another access mechanism. Changing that access mechanism requires no Passrail database migration.

## Identity and publication

Every envelope has stable identity:

`(project, message_key)`

The complete canonical envelope is hashed.

- publishing the identical envelope again is idempotent;
- publishing changed content under the same identity raises `Conflict`;
- identity remains protected after archival.

This lets producers safely repeat publication after uncertain client/network outcomes without creating duplicate work.

## Envelope

Required fields:

- `project`
- `message_key`
- `kind`
- `role`
- `priority`
- `risk_class`
- `payload`

Optional fields:

- `authority_ref`
- `authority_version`
- `correlation_id`
- `requires_human`
- `available_at`
- `expires_at`
- `max_attempts`

Payloads are coordination metadata only and are limited to 256 KiB canonical JSON.

## State machine

Normal path:

```text
READY → CLAIMED → DONE
```

Other states:

- `FAILED`
- `BLOCKED`
- `DEAD_LETTER`
- `UNKNOWN_OUTCOME`
- `CANCELLED`

Passrail does not add project-specific states to the core state machine. Put workflow meaning in `kind`, `role`, and follow-on work items.

## Claims and capability tokens

Claim selection is serialized with SQLite `BEGIN IMMEDIATE`.

Selection order is:

1. project/role eligibility;
2. priority descending;
3. availability time;
4. creation/insertion order.

A successful claim gets a consumer identity, lease, attempt number, and unguessable capability token.

Only the matching, unexpired token may settle that claim. Inspect/list/idempotent-publish responses never disclose the live token.

## Retry classes

### SAFE_RETRY

When the lease expires, the item returns to `READY` if attempts remain. When the budget is exhausted it becomes `DEAD_LETTER`.

Use this only when replaying the external operation is safe.

### NO_AUTO_RETRY

When the lease expires after uncertain execution, the item becomes `UNKNOWN_OUTCOME`.

Passrail will not automatically replay it.

Use this for external actions where duplicate execution could be consequential.

## Explicit UNKNOWN_OUTCOME

A current claimant can explicitly mark an item `UNKNOWN_OUTCOME` with an immutable receipt if an external execution layer reports ambiguity.

Examples include a client timing out after dispatch or a process dying after sending an external request but before recording the result.

The correct response is reconciliation, not blind retry.

## Reconciliation

`UNKNOWN_OUTCOME` can be resolved to `DONE` or `FAILED` only with explicit evidence containing:

- reconciliation actor;
- canonical authority reference/version;
- project postcondition evidence.

The original ambiguity transition and receipt remain immutable history.

## Optional execution grants

A live claimant can mint a short-lived HMAC execution grant for one concrete external execution request.

The grant binds item identity, envelope hash, attempt, execution ID, tool, request digest, requested risk class, audience, expiry, and nonce.

Grant expiry is capped by the active claim lease. The raw claim token is not embedded in the grant.

Bridger is one executor that can consume these grants; Passrail itself remains executor-independent.

## Persistence

SQLite is configured with:

- WAL journal mode;
- `synchronous=FULL`;
- foreign keys;
- five-second busy timeout;
- owner-only database/WAL/SHM files;
- monotonic schema history;
- atomic transition + evidence transactions.

Immutable evidence tables are protected by SQLite triggers against accidental `UPDATE` or `DELETE`.

## Archival

Archival is explicit.

Safe terminal states may be compacted while preserving identity and evidence. `BLOCKED` and unresolved `UNKNOWN_OUTCOME` cannot be archived away.

## One source of truth

Passrail should never become a second filing cabinet.

Store small coordination metadata, stable authority references, immutable versions/hashes, and compact receipts. Keep whole logs, diffs, reports, datasets, and project records in their authoritative system.
