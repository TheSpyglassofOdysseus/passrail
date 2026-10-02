import hashlib
import json
import multiprocessing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from passrail import Conflict, InvalidClaim, NotFound, PassrailError, Rail
from passrail.core import canonical


def sample(key='one', **overrides):
    value = dict(project='demo', message_key=key, kind='review', role='reviewer',
                 priority=0, risk_class='SAFE_RETRY', payload={'b': 2, 'a': 1})
    value.update(overrides)
    return value


def execution_request(execution_id='exec-1', **overrides):
    value = {
        'execution_id': execution_id,
        'tool': 'read_file',
        'arguments': {'path': '/etc/hostname'},
        'requested_risk_class': 'SAFE_RETRY',
    }
    value.update(overrides)
    return value


def claimant(path, barrier, output):
    with Rail(path) as rail:
        barrier.wait(timeout=15)
        item = rail.claim('demo', 'reviewer', str(multiprocessing.current_process().pid))
        output.put(item['id'] if item else None)


def publisher(path, barrier, output):
    with Rail(path) as rail:
        barrier.wait(timeout=15)
        output.put(rail.publish(sample())['id'])


def crash_complete(path, item_id, token, stage):
    import os
    def fault(current):
        if current == stage:
            os._exit(73)
    with Rail(path, fault=fault) as rail:
        rail.complete(item_id, token, {'completed': True})


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'rail.sqlite3'
        self.now = 1000.0
        self.rail = Rail(self.path, clock=lambda: self.now)
        self.addCleanup(lambda: self.rail.close())

    def claimed(self, **overrides):
        self.rail.publish(sample(**overrides))
        return self.rail.claim('demo', 'reviewer', 'worker', 10)

    def test_database_file_is_owner_only_even_under_permissive_umask(self):
        import os
        previous = os.umask(0o022)
        try:
            other = Path(self.temp.name) / 'owner-only.sqlite3'
            with Rail(other):
                self.assertEqual(other.stat().st_mode & 0o777, 0o600)
        finally:
            os.umask(previous)

    def test_existing_wal_sidecars_are_hardened_before_claim_tokens(self):
        import os
        old = sqlite3.connect(self.path)
        old.execute('PRAGMA journal_mode=WAL')
        old.execute('CREATE TABLE legacy(value TEXT)')
        old.execute("INSERT INTO legacy VALUES('keep-wal-open')")
        old.commit()
        wal = Path(str(self.path) + '-wal')
        shm = Path(str(self.path) + '-shm')
        self.assertTrue(wal.exists())
        for target in (self.path, wal, shm):
            os.chmod(target, 0o644)
        self.rail.close()
        try:
            self.rail = Rail(self.path, clock=lambda: self.now)
            self.rail.publish(sample('sidecar-secret'))
            claimed = self.rail.claim('demo', 'reviewer', 'worker')
            for target in (self.path, wal, shm):
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertTrue(claimed['claim_token'])
        finally:
            old.close()

    def test_pathological_json_depth_is_validation_error(self):
        value = 0
        for _ in range(1200):
            value = [value]
        with self.assertRaisesRegex(PassrailError, 'nesting'):
            canonical(value)

    def test_restart_durability_and_hashes(self):
        item = self.claimed()
        done = self.rail.complete(item['id'], item['claim_token'], {'z': [2, 1]})
        with Rail(self.path) as reopened:
            self.assertEqual(done, reopened.inspect(item['id']))
            self.assertEqual(done['payload_hash'], hashlib.sha256(b'{"a":1,"b":2}').hexdigest())
            receipt = done['receipts'][0]
            self.assertEqual(receipt['receipt_hash'], hashlib.sha256(canonical(receipt['receipt']).encode()).hexdigest())
            self.assertEqual([r['event'] for r in done['transitions']], ['publish', 'claim', 'complete'])

    def test_duplicate_canonical_idempotency(self):
        first = self.rail.publish(sample())
        second = self.rail.publish(sample(payload={'a': 1, 'b': 2}, max_attempts=3, available_at=0))
        self.assertEqual(first, second)
        self.assertEqual(len(self.rail.list()), 1)
        with self.assertRaises(Conflict):
            self.rail.publish(sample(payload={'a': 3}))
        with self.assertRaises(Conflict):
            self.rail.publish(sample(role='engineer'))

    def test_duplicate_after_archive(self):
        item = self.claimed()
        self.rail.complete(item['id'], item['claim_token'], {})
        archived = self.rail.archive([item['id']])[0]
        self.assertTrue(archived['archived'])
        self.assertEqual(self.rail.publish(sample()), archived)
        with self.assertRaises(Conflict):
            self.rail.publish(sample(payload={'different': True}))
        self.assertEqual(self.rail.list(), [])
        self.assertEqual(self.rail.list(include_archived=True), [archived])
        self.assertEqual(self.rail.archive([item['id']]), [archived])
        self.assertEqual(self.rail.export_terminal(), [archived])
        self.assertEqual(self.rail.publish(sample('next'))['id'], item['id'] + 1)

    def concurrent(self, function, count=8):
        context = multiprocessing.get_context('spawn')
        barrier = context.Barrier(count)
        output = context.Queue()
        processes = [context.Process(target=function, args=(str(self.path), barrier, output)) for _ in range(count)]
        for process in processes:
            process.start()
        try:
            values = [output.get(timeout=20) for _ in processes]
            for process in processes:
                process.join(20)
                self.assertEqual(process.exitcode, 0)
            return values
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                process.join()
            output.close()

    def test_concurrent_claim_single_winner(self):
        item = self.rail.publish(sample())
        values = self.concurrent(claimant)
        self.assertEqual(values.count(item['id']), 1)
        self.assertEqual(values.count(None), 7)
        self.assertEqual(self.rail.inspect(item['id'])['attempts'], 1)

    def test_concurrent_claim_distinct_items(self):
        ids = [self.rail.publish(sample(str(i)))['id'] for i in range(8)]
        self.assertCountEqual(self.concurrent(claimant), ids)

    def test_concurrent_duplicate_publication(self):
        self.assertEqual(len(set(self.concurrent(publisher))), 1)
        self.assertEqual(len(self.rail.list()[0]['transitions']), 1)

    def test_deterministic_priority_availability_age_and_routing(self):
        low = self.rail.publish(sample('low', priority=-1))
        self.rail.publish(sample('future', priority=100, available_at=1001))
        self.rail.publish(sample('foreign-project', project='other', priority=100))
        self.rail.publish(sample('foreign-role', role='other', priority=100))
        later = self.rail.publish(sample('later', priority=1, available_at=10))
        older = self.rail.publish(sample('older', priority=1, available_at=0))
        tie = self.rail.publish(sample('tie', priority=1, available_at=0))
        actual = [self.rail.claim('demo', 'reviewer', 'worker')['id'] for _ in range(4)]
        self.assertEqual(actual, [older['id'], tie['id'], later['id'], low['id']])
        self.assertIsNone(self.rail.claim('demo', 'reviewer', 'worker'))
        self.now = 1001
        self.assertEqual(self.rail.claim('demo', 'reviewer', 'worker')['envelope']['message_key'], 'future')

    def test_wrong_tokens_all_finish_operations(self):
        item = self.claimed()
        public = self.rail.inspect(item['id'])
        for operation in (lambda: self.rail.complete(item['id'], 'wrong', {}),
                          lambda: self.rail.fail(item['id'], 'wrong', 'failure'),
                          lambda: self.rail.block(item['id'], 'wrong', 'reason', 'act')):
            with self.assertRaises(InvalidClaim):
                operation()
            self.assertEqual(public, self.rail.inspect(item['id']))

    def test_expired_tokens_rejected_without_expiry_sweep(self):
        item = self.claimed()
        public = self.rail.inspect(item['id'])
        self.now = item['lease_expires']
        for operation in (lambda: self.rail.complete(item['id'], item['claim_token'], {}),
                          lambda: self.rail.fail(item['id'], item['claim_token'], 'failure'),
                          lambda: self.rail.block(item['id'], item['claim_token'], 'reason', 'act')):
            with self.assertRaises(InvalidClaim):
                operation()
        self.assertEqual(public, self.rail.inspect(item['id']))
        self.assertEqual(self.rail.health()['expired_claim_ids'], [item['id']])

    def test_claim_token_is_only_returned_to_successful_claimant(self):
        published = self.rail.publish(sample('token-secret'))
        claimed = self.rail.claim('demo', 'reviewer', 'worker-a', 1)
        token_a = claimed['claim_token']
        self.assertNotIn('claim_token', self.rail.inspect(published['id']))
        self.assertNotIn('claim_token', self.rail.list(project='demo')[0])
        self.assertNotIn('claim_token', self.rail.publish(sample('token-secret')))
        self.now += 2
        claimed_b = self.rail.claim('demo', 'reviewer', 'worker-b', 60)
        token_b = claimed_b['claim_token']
        self.assertNotEqual(token_a, token_b)
        self.assertNotIn('claim_token', self.rail.inspect(published['id']))
        self.assertNotIn('claim_token', self.rail.list(project='demo')[0])
        with self.assertRaises(InvalidClaim):
            self.rail.complete(published['id'], token_a, {})
        done = self.rail.complete(published['id'], token_b, {'artifact_ref': 'git:abc'})
        self.assertEqual(done['state'], 'DONE')
        self.assertNotIn('claim_token', done)

    def test_safe_expiry_stale_token_fencing(self):
        item = self.claimed()
        self.now = 1010
        second = self.rail.claim('demo', 'reviewer', 'next', 10)
        self.assertEqual(second['id'], item['id'])
        self.assertNotEqual(second['claim_token'], item['claim_token'])
        self.assertEqual(second['attempts'], 2)
        for operation in (lambda: self.rail.complete(item['id'], item['claim_token'], {}),
                          lambda: self.rail.fail(item['id'], item['claim_token'], 'stale'),
                          lambda: self.rail.block(item['id'], item['claim_token'], 'stale', 'stop')):
            with self.assertRaises(InvalidClaim):
                operation()
        self.assertEqual(self.rail.complete(item['id'], second['claim_token'], {})['state'], 'DONE')

    def test_consequential_expiry_never_replays(self):
        item = self.claimed(risk_class='NO_AUTO_RETRY')
        self.now = 1010
        self.assertIsNone(self.rail.claim('demo', 'reviewer', 'next'))
        current = self.rail.inspect(item['id'])
        self.assertEqual(current['state'], 'UNKNOWN_OUTCOME')
        self.assertEqual(len(current['receipts']), 1)
        self.assertEqual(self.rail.expire(), [])
        self.assertEqual(self.rail.publish(sample(risk_class='NO_AUTO_RETRY'))['state'], 'UNKNOWN_OUTCOME')
        with self.assertRaises(PassrailError):
            self.rail.archive([item['id']])

    def test_retry_budget_and_dead_letter(self):
        item = self.claimed(max_attempts=2)
        result = self.rail.fail(item['id'], item['claim_token'], 'temporary', True)
        self.assertEqual(result['state'], 'READY')
        item = self.rail.claim('demo', 'reviewer', 'second', 10)
        result = self.rail.fail(item['id'], item['claim_token'], 'temporary', True)
        self.assertEqual(result['state'], 'DEAD_LETTER')
        self.assertEqual(len(result['receipts']), 2)
        self.assertIsNone(self.rail.claim('demo', 'reviewer', 'third'))
        self.assertFalse(self.rail.health()['ok'])
        self.rail.archive([item['id']])
        self.assertEqual(self.rail.health()['archived_counts']['DEAD_LETTER'], 1)
        self.assertEqual(self.rail.health()['archived_dead_letter'], 1)
        self.assertTrue(self.rail.health()['ok'])

    def test_expiry_budget(self):
        item = self.claimed(max_attempts=1)
        self.now = 1010
        self.assertEqual(self.rail.expire()[0]['state'], 'DEAD_LETTER')
        self.assertNotIn('claim_token', self.rail.inspect(item['id']))

    def test_consequential_retry_request_is_unknown(self):
        item = self.claimed(risk_class='NO_AUTO_RETRY')
        self.assertEqual(self.rail.fail(item['id'], item['claim_token'], 'uncertain', True)['state'], 'UNKNOWN_OUTCOME')
        self.assertIsNone(self.rail.claim('demo', 'reviewer', 'next'))

    def test_explicit_unknown_fences_current_claim(self):
        item = self.claimed(risk_class='SAFE_RETRY')
        receipt = {'execution_id': 'exec-1', 'status': 'UNKNOWN_OUTCOME'}
        result = self.rail.mark_unknown(item['id'], item['claim_token'], receipt)
        self.assertEqual(result['state'], 'UNKNOWN_OUTCOME')
        self.assertEqual(result['transitions'][-1]['event'], 'unknown')
        self.assertEqual(result['receipts'][-1]['receipt'], receipt)
        self.assertIsNone(self.rail.claim('demo', 'reviewer', 'next'))
        with self.assertRaises(PassrailError):
            self.rail.archive([item['id']])
        with self.assertRaises(InvalidClaim):
            self.rail.mark_unknown(item['id'], item['claim_token'], receipt)

    def test_execution_grant_is_bound_to_live_claim_and_lease(self):
        item = self.claimed(risk_class='NO_AUTO_RETRY')
        grant = self.rail.mint_execution_grant(
            item['id'], item['claim_token'],
            execution_request(requested_risk_class='NO_AUTO_RETRY'), b'k' * 32, ttl_seconds=30,
        )
        payload = grant['grant']
        self.assertEqual(payload['item_id'], item['id'])
        self.assertEqual(payload['project'], 'demo')
        self.assertEqual(payload['message_key'], 'one')
        self.assertEqual(payload['attempt'], 1)
        self.assertEqual(payload['execution_id'], 'exec-1')
        self.assertEqual(payload['tool'], 'read_file')
        self.assertEqual(payload['requested_risk_class'], 'NO_AUTO_RETRY')
        self.assertEqual(payload['expires_at'], item['lease_expires'])
        self.assertNotIn('claim_token', canonical(grant))
        current = self.rail.inspect(item['id'])
        transition = current['transitions'][-1]
        self.assertEqual(transition['event'], 'execution_grant')
        self.assertEqual(transition['from_state'], 'CLAIMED')
        self.assertEqual(transition['to_state'], 'CLAIMED')
        self.assertEqual(current['state'], 'CLAIMED')

    def test_unknown_reconciliation_preserves_ambiguity_history(self):
        item = self.claimed(risk_class='NO_AUTO_RETRY')
        unknown_receipt = {'execution_id': 'exec-1', 'status': 'UNKNOWN_OUTCOME'}
        self.rail.mark_unknown(item['id'], item['claim_token'], unknown_receipt)
        evidence = {
            'authority_ref': 'project:record:1',
            'authority_version': 'sha256:abc',
            'postcondition': {'verified': True, 'effect_present': True},
            'execution_id': 'exec-1',
        }
        result = self.rail.reconcile_unknown(item['id'], 'DONE', 'project-adapter', evidence)
        self.assertEqual(result['state'], 'DONE')
        self.assertEqual(
            [entry['event'] for entry in result['transitions']],
            ['publish', 'claim', 'unknown', 'reconcile_unknown'],
        )
        self.assertEqual(result['receipts'][0]['receipt'], unknown_receipt)
        self.assertEqual(result['receipts'][1]['receipt'], evidence)
        self.assertEqual(result['transitions'][-1]['detail']['actor'], 'project-adapter')
        self.assertEqual(self.rail.archive([item['id']])[0]['state'], 'DONE')

    def test_unknown_reconciliation_requires_authority_and_unknown_state(self):
        item = self.claimed()
        with self.assertRaisesRegex(PassrailError, 'only UNKNOWN_OUTCOME'):
            self.rail.reconcile_unknown(
                item['id'], 'DONE', 'adapter',
                {'authority_ref': 'x', 'authority_version': 'v1', 'postcondition': {}},
            )
        self.rail.mark_unknown(item['id'], item['claim_token'], {'status': 'UNKNOWN_OUTCOME'})
        for evidence, message in (
            ({'authority_version': 'v1', 'postcondition': {}}, 'authority_ref'),
            ({'authority_ref': 'x', 'postcondition': {}}, 'authority_version'),
            ({'authority_ref': 'x', 'authority_version': 'v1'}, 'postcondition'),
        ):
            with self.assertRaisesRegex(PassrailError, message):
                self.rail.reconcile_unknown(item['id'], 'DONE', 'adapter', evidence)

    def test_execution_grant_rejects_wrong_or_expired_claim(self):
        item = self.claimed()
        with self.assertRaises(InvalidClaim):
            self.rail.mint_execution_grant(
                item['id'], 'wrong', execution_request(), b'k' * 32,
            )
        self.now = item['lease_expires']
        with self.assertRaises(InvalidClaim):
            self.rail.mint_execution_grant(
                item['id'], item['claim_token'], execution_request(), b'k' * 32,
            )

    def test_execution_grant_ttl_and_request_are_bounded(self):
        item = self.claimed()
        with self.assertRaisesRegex(PassrailError, 'ttl_seconds'):
            self.rail.mint_execution_grant(
                item['id'], item['claim_token'], execution_request(), b'k' * 32, ttl_seconds=301,
            )
        with self.assertRaisesRegex(PassrailError, 'execution request fields'):
            self.rail.mint_execution_grant(
                item['id'], item['claim_token'], dict(execution_request(), extra=True), b'k' * 32,
            )
        with self.assertRaisesRegex(PassrailError, 'signing key'):
            self.rail.mint_execution_grant(
                item['id'], item['claim_token'], execution_request(), b'short',
            )

    def test_execution_grant_accepts_medium_request_and_rejects_oversized(self):
        item = self.claimed()
        medium = execution_request(arguments={'content': 'x' * 32768})
        grant = self.rail.mint_execution_grant(
            item['id'], item['claim_token'], medium, b'k' * 32, ttl_seconds=30,
        )
        self.assertEqual(grant['grant']['execution_id'], 'exec-1')
        oversized = execution_request(execution_id='exec-big', arguments={'content': 'x' * 250000})
        with self.assertRaisesRegex(PassrailError, 'grant limit'):
            self.rail.mint_execution_grant(
                item['id'], item['claim_token'], oversized, b'k' * 32, ttl_seconds=30,
            )

    def test_nonretryable_failure(self):
        item = self.claimed()
        result = self.rail.fail(item['id'], item['claim_token'], 'known failure')
        self.assertEqual(result['state'], 'FAILED')
        self.assertEqual(result['receipts'][0]['receipt']['reason'], 'known failure')
        self.assertIsNone(self.rail.claim('demo', 'reviewer', 'next'))

    def test_blocked_visibility(self):
        item = self.claimed()
        result = self.rail.block(item['id'], item['claim_token'], 'authority changed', 're-read canonical record')
        self.assertEqual(result['state'], 'BLOCKED')
        self.assertEqual(result['receipts'][0]['receipt']['human_action'], 're-read canonical record')
        self.assertEqual(self.rail.list(state='BLOCKED'), [result])
        self.assertEqual(self.rail.export_terminal(), [result])
        self.assertEqual(self.rail.health()['attention_ids'], [item['id']])
        with self.assertRaises(PassrailError):
            self.rail.archive([item['id']])

    def test_archive_batch_prevalidation(self):
        item = self.claimed()
        done = self.rail.complete(item['id'], item['claim_token'], {})
        active = self.rail.publish(sample('active'))
        with self.assertRaises(PassrailError):
            self.rail.archive([item['id'], active['id']])
        self.assertEqual(done, self.rail.inspect(item['id']))
        self.rail.claim('demo', 'reviewer', 'worker')
        with self.assertRaises(PassrailError):
            self.rail.archive([active['id']])
        with self.assertRaises(NotFound):
            self.rail.archive([item['id'], 999])
        self.assertFalse(self.rail.inspect(item['id'])['archived'])

    def test_health_is_read_only_and_configured(self):
        item = self.claimed()
        public = self.rail.inspect(item['id'])
        self.now = 1010
        health = self.rail.health()
        self.assertEqual(health['counts']['CLAIMED'], 1)
        self.assertEqual(health['expired_claim_ids'], [item['id']])
        self.assertFalse(health['ok'])
        self.assertEqual(health['integrity'], ['ok'])
        self.assertEqual(health['foreign_key_errors'], [])
        self.assertEqual(health['journal_mode'], 'wal')
        self.assertEqual(health['synchronous'], 2)
        self.assertEqual(self.rail.db.execute('PRAGMA foreign_keys').fetchone()[0], 1)
        self.assertEqual(self.rail.db.execute('PRAGMA busy_timeout').fetchone()[0], 5000)
        self.assertEqual(public, self.rail.inspect(item['id']))

    def test_immutable_evidence_guards(self):
        item = self.claimed()
        self.rail.complete(item['id'], item['claim_token'], {})
        self.rail.archive([item['id']])
        for table in ('passrail_schema', 'passrail_identity', 'passrail_transitions', 'passrail_receipts', 'passrail_archive'):
            update = ('UPDATE passrail_schema SET version=version' if table == 'passrail_schema'
                      else f'UPDATE {table} SET id=id')
            for statement in (f'DELETE FROM {table}', update):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.rail.db.execute(statement)

    def test_migration_reopen_and_future_rejection(self):
        with Rail(self.path) as second:
            self.assertEqual(second.db.execute('SELECT count(*) FROM passrail_schema').fetchone()[0], 1)
        self.rail.db.execute('INSERT INTO passrail_schema VALUES(2,1000)')
        with self.assertRaises(PassrailError):
            Rail(self.path)

    def test_strict_input_validation(self):
        invalid = [dict(priority=True), dict(priority=2**64), dict(risk_class='risky'),
                   dict(role=''), dict(max_attempts=0), dict(max_attempts=True),
                   dict(available_at=float('inf')), dict(extra='oops'), dict(authority_ref=2),
                   dict(payload={1: 'key'}), dict(payload=float('nan')), dict(payload=('tuple',)),
                   dict(payload='\ud800')]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(PassrailError):
                self.rail.publish(sample(**changes))
        with self.assertRaises(PassrailError):
            self.rail.publish({})
        self.assertEqual(self.rail.list(), [])
        for seconds in (0, -1, float('nan'), float('inf'), True):
            with self.assertRaises(PassrailError):
                self.rail.claim('demo', 'reviewer', 'worker', seconds)
        with self.assertRaises(PassrailError):
            self.rail.list(state='NOT_A_STATE')


    def test_envelope_metadata_bounds_and_expiry(self):
        event = sample(
            correlation_id='corr-1', requires_human=True,
            authority_ref='canonical:event:1', authority_version='sha256:abc',
            available_at=1000, expires_at=1010, priority=1000,
        )
        item = self.rail.publish(event)
        self.assertEqual(item['envelope']['correlation_id'], 'corr-1')
        self.assertTrue(item['envelope']['requires_human'])
        self.assertEqual(item['expires_at'], 1010)
        invalid = [
            dict(priority=1001), dict(priority=-1001),
            dict(correlation_id='x' * 2049), dict(project='x' * 257),
            dict(requires_human='yes'), dict(available_at=1000, expires_at=999),
            dict(available_at=1000, expires_at=1000), dict(expires_at=1e12 + 1),
            dict(available_at=-1), dict(available_at=1e12 + 1),
            dict(max_attempts=1001), dict(payload=['not-object']),
        ]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(PassrailError):
                self.rail.publish(sample('invalid-' + str(len(str(changes))), **changes))

    def test_ready_expiry_cancels_and_cannot_claim(self):
        item = self.rail.publish(sample('expiring', available_at=0, expires_at=1005))
        self.assertEqual(self.rail.health()['ready'], 1)
        self.now = 1005
        expired = self.rail.expire()
        self.assertEqual([row['id'] for row in expired], [item['id']])
        current = self.rail.inspect(item['id'])
        self.assertEqual(current['state'], 'CANCELLED')
        self.assertEqual(current['transitions'][-1]['event'], 'expire_envelope')
        self.assertIsNone(self.rail.claim('demo', 'reviewer', 'worker'))

    def test_safe_retry_expiry_then_envelope_expiry_cancels_same_sweep(self):
        item = self.rail.publish(sample('retry-expiry', expires_at=1005))
        claimed = self.rail.claim('demo', 'reviewer', 'worker', 2)
        self.assertEqual(claimed['id'], item['id'])
        self.now = 1005
        self.rail.expire()
        current = self.rail.inspect(item['id'])
        self.assertEqual(current['state'], 'CANCELLED')
        self.assertEqual([t['event'] for t in current['transitions'][-2:]], ['expire', 'expire_envelope'])

    def test_health_contract_surface(self):
        ready = self.rail.publish(sample('ready'))
        self.rail.publish(sample('future', available_at=2000))
        health = self.rail.health()
        self.assertTrue(health['healthy'])
        self.assertTrue(health['ok'])
        self.assertEqual(health['ready'], 1)
        self.assertEqual(health['pending'], 1)
        self.assertEqual(health['blocked'], 0)
        self.assertEqual(health['unknown_outcomes'], 0)
        self.assertEqual(health['dead_letter'], 0)
        self.assertEqual(health['oldest_ready_age_seconds'], self.now - ready['created_at'])
        self.assertIsNotNone(health['last_activity_at'])
        self.assertEqual(health['archived'], 0)

    def test_archived_dead_letter_remains_visible_without_poisoning_current_health(self):
        self.rail.publish(sample('dead', max_attempts=1))
        claimed = self.rail.claim('demo', 'reviewer', 'worker', 1)
        self.now = 1001
        self.rail.expire()
        health = self.rail.health()
        self.assertFalse(health['ok'])
        self.assertEqual(health['dead_letter'], 1)
        self.assertEqual(health['archived_dead_letter'], 0)
        self.rail.archive([claimed['id']])
        health = self.rail.health()
        self.assertTrue(health['ok'])
        self.assertEqual(health['dead_letter'], 0)
        self.assertEqual(health['archived_dead_letter'], 1)

    def test_medium_execution_payload_and_receipt_fit_direct_lane(self):
        body = 'x' * 32768
        item = self.rail.publish(sample('medium-payload', payload={'request': {'arguments': {'content': body}}}))
        claimed = self.rail.claim('demo', 'reviewer', 'worker')
        self.assertEqual(claimed['id'], item['id'])
        done = self.rail.complete(item['id'], claimed['claim_token'], {'result_preview': body})
        self.assertEqual(done['state'], 'DONE')

    def test_payload_is_bounded_to_coordination_metadata(self):
        with self.assertRaises(PassrailError) as ctx:
            self.rail.publish(sample('too-large', payload={'copied_project_record': 'x' * 270000}))
        self.assertIn('authoritative system', str(ctx.exception))

    def test_receipt_is_bounded_to_coordination_metadata(self):
        item = self.rail.publish(sample('receipt-bound'))
        claimed = self.rail.claim('demo', 'reviewer', 'worker')
        with self.assertRaises(PassrailError) as ctx:
            self.rail.complete(item['id'], claimed['claim_token'],
                               {'copied_test_report': 'x' * 270000})
        self.assertIn('authoritative system', str(ctx.exception))
        current = self.rail.inspect(item['id'])
        self.assertEqual(current['state'], 'CLAIMED')
        self.assertEqual(current['receipts'], [])
        with self.assertRaises(PassrailError):
            self.rail.complete(item['id'], claimed['claim_token'], ['not-object'])
        done = self.rail.complete(item['id'], claimed['claim_token'],
                                 {'artifact_ref': 'github:commit:abc123'})
        self.assertEqual(done['state'], 'DONE')

    def test_lease_upper_bound(self):
        self.rail.publish(sample())
        with self.assertRaises(PassrailError):
            self.rail.claim('demo', 'reviewer', 'worker', 86401)

    def test_terminal_token_cannot_be_reused(self):
        item = self.claimed()
        self.rail.complete(item['id'], item['claim_token'], {})
        with self.assertRaises(InvalidClaim):
            self.rail.complete(item['id'], item['claim_token'], {})

    def test_project_identity_namespace(self):
        one = self.rail.publish(sample())
        two = self.rail.publish(sample(project='different'))
        self.assertNotEqual(one['id'], two['id'])
        self.assertEqual(self.rail.list(project='demo'), [one])
        self.assertEqual(self.rail.list(role='absent'), [])


# Keep the failure-injection fixture small without duplicating inherited tests.
class FailureInjectionTests(unittest.TestCase):
    setUp = CoreTests.setUp
    claimed = CoreTests.claimed

    def inject(self, stage, operation, expected):
        def fault(current):
            if stage == current:
                raise RuntimeError('injected failure at ' + stage)
        self.rail.fault = fault
        try:
            with self.assertRaisesRegex(RuntimeError, 'injected failure'):
                operation()
        finally:
            self.rail.fault = lambda stage: None
        self.assertEqual(expected, self.rail.list(include_archived=True))
        self.assertEqual(self.rail.db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_publication_rollback(self):
        for stage in ('after_state', 'after_transition'):
            self.inject(stage, lambda: self.rail.publish(sample()), [])
            self.assertEqual(self.rail.db.execute('SELECT count(*) FROM passrail_identity').fetchone()[0], 0)

    def test_claim_rollback(self):
        self.rail.publish(sample())
        expected = self.rail.list()
        for stage in ('after_state', 'after_transition'):
            self.inject(stage, lambda: self.rail.claim('demo', 'reviewer', 'worker'), expected)

    def test_complete_fail_block_rollback(self):
        item = self.claimed()
        expected = self.rail.list()
        for operation in (lambda: self.rail.complete(item['id'], item['claim_token'], {'ok': True}),
                          lambda: self.rail.mark_unknown(item['id'], item['claim_token'],
                                                        {'status': 'UNKNOWN_OUTCOME'}),
                          lambda: self.rail.fail(item['id'], item['claim_token'], 'failure'),
                          lambda: self.rail.fail(item['id'], item['claim_token'], 'retry', True),
                          lambda: self.rail.block(item['id'], item['claim_token'], 'reason', 'act')):
            for stage in ('after_state', 'after_transition', 'after_receipt'):
                self.inject(stage, operation, expected)

    def test_expiry_rollback(self):
        self.claimed(risk_class='NO_AUTO_RETRY')
        self.now = 1010
        expected = self.rail.list()
        for stage in ('after_state', 'after_transition', 'after_receipt'):
            self.inject(stage, self.rail.expire, expected)

    def test_archive_rollback(self):
        item = self.claimed()
        self.rail.complete(item['id'], item['claim_token'], {})
        expected = self.rail.list()
        for stage in ('after_state', 'after_transition'):
            self.inject(stage, lambda: self.rail.archive([item['id']]), expected)

    def test_process_death_rolls_back_terminal_state_and_evidence(self):
        # A real wall clock keeps the token valid in the child process.
        import time
        self.now = time.time()
        item = self.claimed()
        expected = self.rail.inspect(item['id'])
        for stage in ('after_state', 'after_transition', 'after_receipt'):
            context = multiprocessing.get_context('spawn')
            process = context.Process(target=crash_complete,
                                      args=(str(self.path), item['id'], item['claim_token'], stage))
            process.start()
            process.join(15)
            if process.is_alive():
                process.terminate()
                process.join()
                self.fail('crash worker timed out')
            self.assertEqual(process.exitcode, 73)
            with Rail(self.path) as reopened:
                self.assertEqual(reopened.inspect(item['id']), expected)


if __name__ == '__main__':
    unittest.main()
