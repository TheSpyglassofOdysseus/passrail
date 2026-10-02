import copy
import json
from pathlib import Path
import tempfile
import unittest

from passrail import PassrailError, Rail
from passrail.shadow import observation_envelope, observe



class ShadowTests(unittest.TestCase):
    def test_dual_publish_preserves_canonical_behavior(self):
        events = [json.loads(line) for line in Path('examples/shadow.synthetic.jsonl').read_text().splitlines()]
        baseline, dual = [], []
        original = copy.deepcopy(events)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'shadow.sqlite3'
            for event in events:
                baseline.append(copy.deepcopy(event))
                dual.append(copy.deepcopy(event))
                envelope = observation_envelope(event)
                first = observe(path, envelope)
                self.assertTrue(first['ok'])
                self.assertEqual(first, observe(path, envelope))
            self.assertEqual(events, original)
            self.assertEqual(baseline, dual)
            with Rail(path) as rail:
                self.assertEqual(len(rail.list()), len(events))
                self.assertTrue(rail.health()['healthy'])
                self.assertTrue(all(i['envelope']['payload'] == {'observation_only': True, 'event_id': i['envelope']['message_key']} for i in rail.list()))

    def test_shadow_failure_does_not_propagate(self):
        event = {'event_id': '1', 'type': 'review', 'role': 'reviewer', 'authority_ref': 'fixture:event:1', 'authority_version': 'fixture:v1'}
        envelope = observation_envelope(event)
        with tempfile.TemporaryDirectory() as directory:
            result = observe(Path(directory) / 'missing' / 'shadow.sqlite3', envelope)
            self.assertFalse(result['ok'])
            self.assertEqual(event, {'event_id': '1', 'type': 'review', 'role': 'reviewer', 'authority_ref': 'fixture:event:1', 'authority_version': 'fixture:v1'})

    def test_conflicting_shadow_snapshot_reported(self):
        event = {'event_id': '1', 'type': 'review', 'role': 'reviewer', 'authority_ref': 'fixture:event:1', 'authority_version': 'fixture:v1'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'shadow.sqlite3'
            self.assertTrue(observe(path, observation_envelope(event))['ok'])
            event['type'] = 'different'
            self.assertEqual(observe(path, observation_envelope(event))['error'], 'Conflict')

    def test_shadow_envelope_requires_authority_and_does_not_copy_event(self):
        event = {'event_id': 'evt-1', 'type': 'review', 'role': 'reviewer',
                 'authority_ref': 'sqlite:autonomy_events:evt-1',
                 'authority_version': 'sha256:abc', 'private_record': 'must-not-copy'}
        envelope = observation_envelope(event)
        self.assertEqual(envelope['authority_ref'], event['authority_ref'])
        self.assertEqual(envelope['authority_version'], event['authority_version'])
        self.assertEqual(envelope['payload'], {'observation_only': True, 'event_id': 'evt-1'})
        self.assertNotIn('private_record', json.dumps(envelope))
        with self.assertRaises(PassrailError):
            observation_envelope({'event_id': 'missing-authority', 'type': 'review', 'role': 'reviewer'})

    def test_shadow_validation_is_contained(self):
        sentinel = Path(':memory:')
        sentinel.unlink(missing_ok=True)
        result = observe(':memory:', {})
        self.assertFalse(result['ok'])
        self.assertFalse(sentinel.exists())
