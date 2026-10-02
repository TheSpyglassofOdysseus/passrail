# Contributing

Passrail is deliberately small. Safety, reproducibility, and boring operation outrank feature count.

Before proposing code, read:

- `AGENTS.md`
- `docs/ARCHITECTURE.md`
- `docs/THREAT-MODEL.md`

A change that alters claim ownership, retry behavior, evidence immutability, reconciliation, schema semantics, execution grants, database permissions, or authority boundaries should include targeted failure/concurrency tests.

Run:

```bash
./scripts/check.sh
```

Do not add a runtime network service, model dependency, GitHub dependency, project-specific mutation, or third-party package to the core without a clear architectural reason and security review.
