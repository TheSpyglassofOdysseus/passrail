#!/bin/sh
# Isolated, offline install. Does not open or migrate the runtime database.
set -eu
umask 077
if [ "$#" -ne 1 ]; then
    echo 'usage: scripts/install.sh ABSOLUTE_PREFIX' >&2
    exit 2
fi
case "$1" in /*) ;; *) echo 'prefix must be absolute' >&2; exit 2 ;; esac
repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
revision=$(git -C "$repo" rev-parse HEAD)
if [ -n "$(git -C "$repo" status --porcelain --untracked-files=normal)" ]; then
    echo 'install requires a clean committed worktree' >&2
    exit 2
fi
python3 - "$repo" "$1" "$revision" <<'PY'
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

source, prefix, revision = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
releases = prefix / 'releases'
releases.mkdir(parents=True, exist_ok=True)
release = releases / revision
launcher_bytes = (b'#!/usr/bin/env python3\nimport sys\nsys.dont_write_bytecode = True\n'
                  b'from passrail.cli import main\nraise SystemExit(main())\n')

archive = subprocess.run(
    ['git', '-C', str(source), 'archive', '--format=tar', revision, 'src/passrail'],
    check=True, stdout=subprocess.PIPE).stdout
expected = {}
with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as bundle:
    for member in bundle.getmembers():
        if not member.isfile():
            continue
        handle = bundle.extractfile(member)
        if handle is None:
            raise SystemExit(f'cannot read archived file: {member.name}')
        relative = Path(member.name).relative_to('src')
        expected[str(relative)] = handle.read()
expected['passrail-cli'] = launcher_bytes
expected['REVISION'] = (revision + '\n').encode()
manifest = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(expected.items())}
manifest_bytes = (json.dumps(manifest, sort_keys=True, separators=(',', ':')) + '\n').encode()


def verify_release(path):
    if not path.is_dir():
        raise SystemExit(f'release path is not a directory: {path}')
    actual = sorted(str(p.relative_to(path)) for p in path.rglob('*') if p.is_file())
    expected_names = sorted([*expected, 'MANIFEST.json'])
    if actual != expected_names:
        raise SystemExit(f'existing release file set mismatch: {path}')
    if (path / 'MANIFEST.json').read_bytes() != manifest_bytes:
        raise SystemExit(f'existing release manifest mismatch: {path}')
    for name, data in expected.items():
        target = path / name
        if target.read_bytes() != data:
            raise SystemExit(f'existing release content mismatch: {name}')
        if target.stat().st_mode & 0o222:
            raise SystemExit(f'existing release is writable: {name}')
    if (path / 'MANIFEST.json').stat().st_mode & 0o222:
        raise SystemExit('existing release manifest is writable')
    for directory in [path, *(p for p in path.rglob('*') if p.is_dir())]:
        if directory.stat().st_mode & 0o222:
            raise SystemExit(f'existing release directory is writable: {directory}')
    if not os.access(path / 'passrail-cli', os.X_OK):
        raise SystemExit('release launcher is not executable')


if release.exists():
    verify_release(release)
else:
    staging = Path(tempfile.mkdtemp(prefix='.install-', dir=releases))
    try:
        for name, data in expected.items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (staging / 'MANIFEST.json').write_bytes(manifest_bytes)
        for target in (p for p in staging.rglob('*') if p.is_file()):
            target.chmod(0o500 if target.name == 'passrail-cli' else 0o400)
        for directory in sorted((p for p in staging.rglob('*') if p.is_dir()), reverse=True):
            directory.chmod(0o500)
        staging.chmod(0o500)
        staging.rename(release)
        verify_release(release)
    finally:
        if staging.exists():
            for target in staging.rglob('*'):
                try:
                    target.chmod(0o700)
                except OSError:
                    pass
            try:
                staging.chmod(0o700)
                import shutil
                shutil.rmtree(staging)
            except OSError:
                pass

# Preflight and prepare every fallible path before activation. The public
# launcher always follows `current`, so installing it before the final switch
# still executes the previous release until `current` changes.
current = prefix / 'current'
if current.exists() and not current.is_symlink():
    raise SystemExit(f'refusing to replace non-symlink current path: {current}')
(prefix / 'bin').mkdir(exist_ok=True)
launcher = prefix / 'bin' / 'passrail'
if launcher.exists() and not launcher.is_symlink():
    raise SystemExit(f'refusing to replace non-symlink launcher: {launcher}')
new_launcher = prefix / 'bin' / ('.passrail-' + str(os.getpid()))
try:
    new_launcher.symlink_to('../current/passrail-cli')
    new_launcher.replace(launcher)
finally:
    new_launcher.unlink(missing_ok=True)

# Activation is the final fallible mutation.
link = prefix / ('.current-' + str(os.getpid()))
try:
    link.symlink_to(Path('releases') / revision)
    link.replace(current)
finally:
    link.unlink(missing_ok=True)
print(release)
PY
