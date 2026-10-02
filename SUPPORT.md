# Support

Passrail is an open-source infrastructure project with no guaranteed support SLA.

Before opening an issue:

1. read `README.md`, `SECURITY.md`, and the relevant setup/architecture document;
2. run `./scripts/check.sh` for development/source problems;
3. run `passrail health` for runtime problems;
4. remove live claim capabilities, database contents, private hostnames, project data, and credentials from logs/screenshots.

A useful bug report includes the Passrail release/commit, OS and Python version, filesystem type if SQLite locking/durability is involved, exact command/library operation, expected vs actual behavior, and a minimal sanitized reproduction.

Security vulnerabilities belong in the process described by `SECURITY.md`, not a public issue.
