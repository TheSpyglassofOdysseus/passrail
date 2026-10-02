#!/usr/bin/env python3
"""Consistent SQLite backup, including committed WAL content. No migrations."""
import argparse
import os
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    # Exclusive owner-only creation prevents overwrite and avoids exposing
    # coordination state/capability secrets through a permissive process umask.
    fd = os.open(args.destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        source = sqlite3.connect(args.source.resolve().as_uri() + '?mode=ro', uri=True)
        destination = sqlite3.connect(args.destination)
        try:
            source.backup(destination)
            if destination.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('backup integrity check failed')
        finally:
            destination.close()
            source.close()
    except BaseException:
        args.destination.unlink(missing_ok=True)
        raise
    print(args.destination)


if __name__ == '__main__':
    main()
