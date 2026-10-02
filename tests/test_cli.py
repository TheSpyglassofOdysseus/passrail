import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.test_core import sample


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.db = self.path / 'cli.sqlite3'
        self.envelope = self.path / 'envelope.json'
        self.receipt = self.path / 'receipt.json'
        self.envelope.write_text(json.dumps(sample()))
        self.receipt.write_text('{"result":"ok"}')

    def call(self, *args, status=0, env=None):
        command = [sys.executable, '-m', 'passrail']
        if env is None:
            command += ['--db', str(self.db)]
        result = subprocess.run(command + list(args), capture_output=True, text=True,
                                env=env, timeout=15)
        self.assertEqual(result.returncode, status, result.stderr + result.stdout)
        if status == 2:
            self.assertEqual(result.stdout, '')
            return json.loads(result.stderr)
        self.assertEqual(result.stderr, '')
        return json.loads(result.stdout)

    def claim(self):
        return self.call('claim', '--project', 'demo', '--role', 'reviewer', '--consumer', 'cli')

    def test_complete_lifecycle_export_archive(self):
        self.assertEqual(self.call('init')['schema_version'], 1)
        published = self.call('publish', '--file', str(self.envelope))
        self.assertEqual(self.call('publish', '--file', str(self.envelope)), published)
        item = self.claim()
        self.assertIsNone(self.claim())
        done = self.call('complete', str(item['id']), '--token', item['claim_token'], '--receipt-file', str(self.receipt))
        self.assertEqual(done['state'], 'DONE')
        self.assertEqual(self.call('inspect', str(item['id'])), done)
        self.assertEqual(self.call('list', '--project', 'demo', '--role', 'reviewer', '--state', 'DONE'), [done])
        self.assertEqual(self.call('export-terminal'), [done])
        archived = self.call('archive', '--ids', str(item['id']))
        self.assertTrue(archived[0]['archived'])
        self.assertEqual(self.call('list'), [])
        self.assertEqual(self.call('list', '--include-archived'), archived)
        self.assertEqual(self.call('expire'), [])
        self.assertTrue(self.call('health')['ok'])

    def test_fail_and_block_commands(self):
        self.call('publish', '--file', str(self.envelope))
        item = self.claim()
        result = self.call('fail', str(item['id']), '--token', item['claim_token'], '--reason', 'temporary', '--retryable')
        self.assertEqual(result['state'], 'READY')
        item = self.claim()
        result = self.call('block', str(item['id']), '--token', item['claim_token'], '--reason', 'authority changed', '--human-action', 'reconcile')
        self.assertEqual(result['state'], 'BLOCKED')
        self.assertEqual(self.call('health', status=1)['attention_ids'], [item['id']])
        self.assertEqual(self.call('archive', '--ids', str(item['id']), status=2)['error'], 'PassrailError')

    def test_unknown_command(self):
        self.call('publish', '--file', str(self.envelope))
        item = self.claim()
        self.receipt.write_text('{"execution_id":"exec-cli","status":"UNKNOWN_OUTCOME"}')
        result = self.call('unknown', str(item['id']), '--token', item['claim_token'],
                           '--receipt-file', str(self.receipt))
        self.assertEqual(result['state'], 'UNKNOWN_OUTCOME')
        self.assertEqual(result['receipts'][-1]['receipt']['execution_id'], 'exec-cli')
        self.assertEqual(self.call('health', status=1)['unknown_outcomes'], 1)
        self.assertEqual(self.call('archive', '--ids', str(item['id']), status=2)['error'], 'PassrailError')

    def test_reconcile_unknown_command(self):
        self.call('publish', '--file', str(self.envelope))
        item = self.claim()
        self.receipt.write_text('{"execution_id":"exec-cli","status":"UNKNOWN_OUTCOME"}')
        self.call('unknown', str(item['id']), '--token', item['claim_token'],
                  '--receipt-file', str(self.receipt))
        self.receipt.write_text(json.dumps({
            'authority_ref': 'project:1',
            'authority_version': 'sha256:abc',
            'postcondition': {'verified': True},
            'execution_id': 'exec-cli',
        }))
        result = self.call(
            'reconcile', str(item['id']), '--resolution', 'DONE', '--actor', 'project-adapter',
            '--receipt-file', str(self.receipt),
        )
        self.assertEqual(result['state'], 'DONE')
        self.assertEqual(result['transitions'][-1]['event'], 'reconcile_unknown')
        self.assertEqual(result['receipts'][-1]['receipt']['postcondition'], {'verified': True})

    def test_machine_errors(self):
        self.assertEqual(self.call('inspect', '999', status=2)['error'], 'NotFound')
        self.call('publish', '--file', str(self.envelope))
        item = self.claim()
        self.assertEqual(self.call('complete', str(item['id']), '--token', 'wrong', '--receipt-file', str(self.receipt), status=2)['error'], 'InvalidClaim')
        self.envelope.write_text(json.dumps(sample(payload={'changed': True})))
        self.assertEqual(self.call('publish', '--file', str(self.envelope), status=2)['error'], 'Conflict')
        self.assertEqual(self.call('bogus-command', status=2)['error'], 'PassrailError')
        self.call('claim', status=2)
        self.call('claim', '--project', 'demo', '--role', 'reviewer', '--consumer', 'w', '--lease-seconds', 'nan', status=2)

    def test_invalid_json_and_missing_file(self):
        for text in ('{', '{"a":1,"a":2}', 'NaN'):
            self.envelope.write_text(text)
            self.call('publish', '--file', str(self.envelope), status=2)
        self.call('publish', '--file', str(self.path / 'missing'), status=2)
        self.assertFalse(self.db.exists())

    def test_deep_json_is_machine_readable_validation_error(self):
        self.envelope.write_text('{"x":' + '[' * 1200 + '0' + ']' * 1200 + '}')
        error = self.call('publish', '--file', str(self.envelope), status=2)
        self.assertEqual(error['error'], 'PassrailError')
        self.assertIn('nesting', error['message'].lower())
        self.assertFalse(self.db.exists())

    def test_environment_db_and_cli_precedence(self):
        env = dict(os.environ, PASSRAIL_DB=str(self.db))
        self.assertEqual(self.call('init', env=env)['db'], str(self.db))
        other = self.path / 'other.sqlite3'
        self.assertEqual(self.call('--db', str(other), 'init', env=env)['db'], str(other))


if __name__ == '__main__':
    unittest.main()
