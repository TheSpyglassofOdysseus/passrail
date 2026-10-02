#!/usr/bin/env python3
"""Bounded process-restart, idempotency, health, backup and restore exercise."""
import argparse
import json
from pathlib import Path
import platform
# subprocess is used only to invoke the local Passrail CLI and backup helper.
import subprocess  # nosec B404
import sys
import tempfile
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rounds', type=int, default=25)
    parser.add_argument('--executable', type=Path, help='installed passrail executable; otherwise use python -m passrail')
    args = parser.parse_args()
    if not 1 <= args.rounds <= 1000:
        parser.error('rounds must be between 1 and 1000')
    prefix = [str(args.executable.resolve())] if args.executable else [sys.executable, '-m', 'passrail']
    started = time.monotonic()
    invocations = 0
    with tempfile.TemporaryDirectory(prefix='passrail-soak-') as directory:
        root = Path(directory)
        db = root / 'soak.sqlite3'
        def call(*arguments, expected=0):
            nonlocal invocations
            # Bounded local CLI test harness; no shell and no network input.
            result = subprocess.run(  # nosec B603
                prefix + ['--db', str(db), *arguments],
                capture_output=True, text=True, timeout=15)
            invocations += 1
            if result.returncode != expected:
                raise AssertionError(result.stderr + result.stdout)
            return json.loads(result.stdout)
        call('init')
        receipt = root / 'receipt.json'
        receipt.write_text('{"proof":"bounded-soak"}')
        for index in range(args.rounds):
            envelope = root / 'envelope.json'
            envelope.write_text(json.dumps(dict(project='soak', message_key=str(index), kind='proof',
                                                role='worker', priority=0, risk_class='SAFE_RETRY', payload={'index': index})))
            first = call('publish', '--file', str(envelope))
            if first != call('publish', '--file', str(envelope)):
                raise AssertionError('restart idempotency failed')
            claimed = call('claim', '--project', 'soak', '--role', 'worker', '--consumer', 'soak')
            call('complete', str(claimed['id']), '--token', claimed['claim_token'], '--receipt-file', str(receipt))
            call('archive', '--ids', str(claimed['id']))
            duplicate = call('publish', '--file', str(envelope))
            if duplicate['id'] != first['id'] or not duplicate['archived']:
                raise AssertionError('archive identity failed')
            if not call('health')['ok']:
                raise AssertionError('unhealthy soak')
        before = call('export-terminal')
        backup = root / 'backup.sqlite3'
        # Fixed local helper and temporary paths; no shell.
        subprocess.run(  # nosec B603
            [sys.executable, str(Path(__file__).with_name('backup.py')), str(db), str(backup)],
            check=True, capture_output=True, text=True, timeout=30)
        # All clients are stopped. Restore to a NEW database path so stale WAL
        # sidecars from a different database can never be paired with the backup.
        db = root / 'restored.sqlite3'
        db.write_bytes(backup.read_bytes())
        if call('export-terminal') != before or not call('health')['ok']:
            raise AssertionError('backup/restore mismatch')
        print(json.dumps({'ok': True, 'rounds': args.rounds, 'cli_processes': invocations,
                          'archived_items': len(before), 'backup_restore_equal': True,
                          'elapsed_seconds': round(time.monotonic() - started, 3),
                          'machine': platform.machine(), 'python': platform.python_version()}, sort_keys=True))


if __name__ == '__main__':
    main()
