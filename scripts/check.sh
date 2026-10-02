#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
python3 -m unittest tests.test_core.FailureInjectionTests tests.test_shadow -v
python3 -m unittest discover -s tests -t . -v
python3 -m compileall -q src/passrail tests scripts
python3 scripts/static_check.py
sh -n scripts/check.sh scripts/install.sh
bash -n scripts/quick-install.sh scripts/quick-uninstall.sh
git diff --check
python3 scripts/shadow_proof.py --events examples/shadow.synthetic.jsonl --provenance synthetic
python3 scripts/soak.py --rounds 25
