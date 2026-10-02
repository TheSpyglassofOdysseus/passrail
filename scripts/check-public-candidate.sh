#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

fail() {
  echo "PUBLIC_CANDIDATE_CHECK=FAIL reason=$1" >&2
  exit 1
}

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  [[ "$(git rev-list --all --count)" -eq 1 ]] || fail history_not_single_commit
  [[ "$(git branch --format='%(refname:short)' | wc -l)" -eq 1 ]] || fail multiple_branches
fi

for forbidden in   docs/SCHEDULED-TASK-HANDOFF.md   docs/PUBLICATION-READINESS.md   docs/PUBLIC-REPO-METADATA.md   scripts/build-public-candidate.sh; do
  [[ ! -e "$forbidden" ]] || fail "private_release_material_present:$forbidden"
done

private_pattern='Factory Dealer Inventory|Prediction Scammer|prediction-scammer|/home/ubuntu|factory-dealer-inventory|ps-shadow|issue #[0-9]+|100\.110\.|10\.0\.0\.|duckdns\.org|davefeichko|plugins_[0-9a-f]{16,}|asdk_app_[0-9a-f]{16,}|ocid1\.'
hits="$(
  grep -RniE     --exclude-dir=.git     --exclude-dir=__pycache__     --exclude=check-public-candidate.sh     --exclude='*.pyc'     "$private_pattern" . 2>/dev/null || true
)"
if [[ -n "$hits" ]]; then
  echo "$hits" >&2
  fail private_coordinate_or_adopter_reference
fi

secret_pattern='BEGIN (RSA|OPENSSH|EC|DSA) PRIVATE KEY|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}'
hits="$(
  grep -RniE     --exclude-dir=.git     --exclude-dir=__pycache__     --exclude=check-public-candidate.sh     "$secret_pattern" . 2>/dev/null || true
)"
if [[ -n "$hits" ]]; then
  echo "$hits" >&2
  fail possible_secret_material
fi

bad_files="$(
  find .     -path './.git' -prune -o     -path './__pycache__' -prune -o     -type f \(       -name '*.sqlite3' -o -name '*.sqlite3-wal' -o -name '*.sqlite3-shm'       -o -name '*.pem' -o -name '*.key' -o -name '.env'     \) -print
)"
[[ -z "$bad_files" ]] || { echo "$bad_files" >&2; fail runtime_or_secret_file_present; }

for required in   README.md LICENSE SECURITY.md SUPPORT.md CONTRIBUTING.md CHANGELOG.md AGENTS.md   docs/EASY-SETUP.md docs/ARCHITECTURE.md docs/THREAT-MODEL.md   docs/BACKUP-AND-RECOVERY.md docs/BRIDGER-INTEGRATION.md docs/SYSTEM-INSTALL.md   scripts/quick-install.sh scripts/quick-uninstall.sh scripts/check.sh; do
  [[ -s "$required" ]] || fail "required_file_missing:$required"
done

bash -n scripts/quick-install.sh scripts/quick-uninstall.sh
sh -n scripts/check.sh scripts/install.sh

echo "PUBLIC_CANDIDATE_CHECK=PASS"
