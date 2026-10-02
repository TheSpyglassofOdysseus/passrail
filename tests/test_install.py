import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class InstallTests(unittest.TestCase):
    def fixture_repo(self, root):
        source = Path(__file__).resolve().parents[1]
        repo = root / 'repo'
        (repo / 'scripts').mkdir(parents=True)
        shutil.copy2(source / 'scripts' / 'install.sh', repo / 'scripts' / 'install.sh')
        shutil.copy2(source / 'scripts' / 'quick-install.sh', repo / 'scripts' / 'quick-install.sh')
        shutil.copy2(source / 'scripts' / 'quick-uninstall.sh', repo / 'scripts' / 'quick-uninstall.sh')
        shutil.copytree(
            source / 'src', repo / 'src',
            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'),
        )
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'passrail-test@example.invalid'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Passrail Test'], check=True)
        subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'fixture'], check=True)
        revision = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
        return repo, revision

    def run_install(self, repo, prefix):
        return subprocess.run([str(repo / 'scripts' / 'install.sh'), str(prefix)],
                              capture_output=True, text=True, check=False, timeout=20)

    def test_install_verifies_existing_release_and_keeps_current_on_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo, revision = self.fixture_repo(root)
            prefix = root / 'prefix'
            previous = prefix / 'releases' / 'previous'
            previous.mkdir(parents=True)
            (prefix / 'current').symlink_to(Path('releases') / 'previous')
            bad = prefix / 'releases' / revision
            bad.mkdir()
            failed = self.run_install(repo, prefix)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(os.readlink(prefix / 'current'), 'releases/previous')
            bad.rmdir()

            # A launcher-path conflict must fail before `current` is changed.
            (prefix / 'bin').mkdir()
            (prefix / 'bin' / 'passrail').write_text('operator-owned')
            failed = self.run_install(repo, prefix)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('non-symlink launcher', failed.stderr + failed.stdout)
            self.assertEqual(os.readlink(prefix / 'current'), 'releases/previous')
            (prefix / 'bin' / 'passrail').unlink()

            result = self.run_install(repo, prefix)
            self.assertEqual(result.returncode, 0, result.stderr)
            release = prefix / 'releases' / revision
            self.assertEqual(os.readlink(prefix / 'current'), f'releases/{revision}')
            self.assertEqual(os.readlink(prefix / 'bin' / 'passrail'), '../current/passrail-cli')
            for target in release.rglob('*'):
                self.assertEqual(target.stat().st_mode & 0o222, 0, str(target))
            db = root / 'installed.sqlite3'
            smoke = subprocess.run([str(prefix / 'bin' / 'passrail'), '--db', str(db), 'init'],
                                   capture_output=True, text=True, check=False, timeout=10)
            self.assertEqual(smoke.returncode, 0, smoke.stderr)

            core = release / 'passrail' / 'core.py'
            core.chmod(0o600)
            core.write_text(core.read_text() + '\n# tampered\n')
            failed = self.run_install(repo, prefix)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('release', failed.stderr + failed.stdout)
            self.assertEqual(os.readlink(prefix / 'current'), f'releases/{revision}')

    def test_quick_install_creates_user_local_healthy_rail(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo, _revision = self.fixture_repo(root)
            home = root / 'home'
            home.mkdir()
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith('PASSRAIL_')}
            env['HOME'] = str(home)
            result = subprocess.run(
                [str(repo / 'scripts' / 'quick-install.sh')],
                env=env, capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn('PASSRAIL READY', result.stdout)

            command = home / '.local' / 'bin' / 'passrail'
            db = home / '.local' / 'state' / 'passrail' / 'passrail.sqlite3'
            envfile = home / '.config' / 'passrail' / 'env'
            self.assertTrue(command.is_file())
            self.assertTrue(os.access(command, os.X_OK))
            self.assertTrue(db.is_file())
            self.assertEqual(db.stat().st_mode & 0o777, 0o600)
            self.assertEqual(envfile.stat().st_mode & 0o777, 0o600)

            health = subprocess.run(
                [str(command), 'health'], env=env,
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(health.returncode, 0, health.stderr)
            payload = json.loads(health.stdout)
            self.assertTrue(payload['healthy'])
            self.assertTrue(payload['ok'])

            rerun = subprocess.run(
                [str(repo / 'scripts' / 'quick-install.sh')],
                env=env, capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertEqual(rerun.returncode, 0, rerun.stderr + rerun.stdout)
            self.assertTrue(json.loads(subprocess.check_output(
                [str(command), 'health'], env=env, text=True
            ))['healthy'])

    def test_quick_install_refuses_unrelated_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo, _revision = self.fixture_repo(root)
            home = root / 'home'
            launcher = home / '.local' / 'bin' / 'passrail'
            launcher.parent.mkdir(parents=True)
            launcher.write_text('user-owned\n')
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith('PASSRAIL_')}
            env['HOME'] = str(home)

            result = subprocess.run(
                [str(repo / 'scripts' / 'quick-install.sh')],
                env=env, capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('refusing to overwrite non-Passrail file', result.stderr)
            self.assertEqual(launcher.read_text(), 'user-owned\n')
            self.assertFalse((home / '.local' / 'share' / 'passrail').exists())

    def test_quick_uninstall_preserves_state_by_default(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo, _revision = self.fixture_repo(root)
            home = root / 'home'
            home.mkdir()
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith('PASSRAIL_')}
            env['HOME'] = str(home)

            installed = subprocess.run(
                [str(repo / 'scripts' / 'quick-install.sh')],
                env=env, capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertEqual(installed.returncode, 0, installed.stderr + installed.stdout)

            command = home / '.local' / 'bin' / 'passrail'
            db = home / '.local' / 'state' / 'passrail' / 'passrail.sqlite3'
            envfile = home / '.config' / 'passrail' / 'env'
            self.assertTrue(command.exists())
            self.assertTrue(db.exists())
            self.assertTrue(envfile.exists())

            removed = subprocess.run(
                [str(repo / 'scripts' / 'quick-uninstall.sh')],
                env=env, input='y\n', capture_output=True, text=True,
                check=False, timeout=10,
            )
            self.assertEqual(removed.returncode, 0, removed.stderr + removed.stdout)
            self.assertFalse(command.exists())
            self.assertFalse((home / '.local' / 'share' / 'passrail').exists())
            self.assertTrue(db.exists())
            self.assertTrue(envfile.exists())


if __name__ == '__main__':
    unittest.main()
