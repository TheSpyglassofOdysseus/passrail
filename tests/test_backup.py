import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from passrail import Rail


class BackupTests(unittest.TestCase):
    def test_backup_is_owner_only_under_permissive_umask(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'source.sqlite3'
            destination = root / 'backup.sqlite3'
            with Rail(source) as rail:
                rail.publish({
                    'project': 'demo', 'message_key': 'one', 'kind': 'review',
                    'role': 'reviewer', 'priority': 0, 'risk_class': 'SAFE_RETRY',
                    'payload': {'authority_ref': 'demo:1'},
                })
            def set_umask():
                os.umask(0o022)
            result = subprocess.run(
                ['python3', 'scripts/backup.py', str(source), str(destination)],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')},
                preexec_fn=set_umask, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main()
