#!/usr/bin/env python3
"""Replay sanitized JSONL observations; never connect to the canonical project."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from passrail import Rail
from passrail.shadow import observation_envelope, observe



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--events', type=Path, required=True)
    parser.add_argument('--provenance', required=True, help='synthetic or a description of sanitized real-event capture')
    args = parser.parse_args()
    original = args.events.read_bytes()
    events = [json.loads(line) for line in original.splitlines() if line.strip()]
    if not events:
        raise ValueError('at least one event required')
    with tempfile.TemporaryDirectory(prefix='passrail-shadow-') as directory:
        path = Path(directory) / 'shadow.sqlite3'
        for event in events:
            envelope = observation_envelope(event)
            first = observe(path, envelope)
            if not first['ok'] or observe(path, envelope) != first:
                raise AssertionError('shadow publish or duplicate failed')
        with Rail(path) as rail:
            expected_count = len({e['event_id'] for e in events})
            if len(rail.list()) != expected_count or not rail.health()['ok']:
                raise AssertionError('shadow count or health mismatch')
        if args.events.read_bytes() != original:
            raise AssertionError('input changed')
        print(json.dumps({'ok': True, 'provenance': args.provenance,
                          'input_sha256': hashlib.sha256(original).hexdigest(),
                          'observations': len(events), 'unique_items': expected_count,
                          'source_unchanged': True,
                          'live_canonical_equivalence_proven': False}, sort_keys=True))


if __name__ == '__main__':
    main()
