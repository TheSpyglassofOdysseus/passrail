"""Durable local coordination. SQLite owns coordination, never project authority."""
from contextlib import contextmanager
import hashlib
import json
import math
import os
import secrets
import sqlite3
import stat
import time

from .grants import GrantError, MAX_TTL_SECONDS, signed_grant

DEFAULT_DB = '/var/lib/passrail/passrail.sqlite3'
STATES = ('READY', 'CLAIMED', 'DONE', 'BLOCKED', 'FAILED', 'DEAD_LETTER',
          'UNKNOWN_OUTCOME', 'CANCELLED')
ARCHIVABLE = ('DONE', 'FAILED', 'DEAD_LETTER', 'CANCELLED')
TERMINAL = ARCHIVABLE + ('BLOCKED', 'UNKNOWN_OUTCOME')
MAX_COORDINATION_BYTES = 256 * 1024


class PassrailError(Exception):
    """An expected, machine-readable coordination error."""


class Conflict(PassrailError):
    pass


class InvalidClaim(PassrailError):
    pass


class NotFound(PassrailError):
    pass


def canonical(value):
    """Strict JSON only; reject coercions and pathological nesting."""
    def validate(obj):
        if obj is None or type(obj) in (str, bool, int):
            return
        if type(obj) is float and math.isfinite(obj):
            return
        if type(obj) is list:
            for child in obj:
                validate(child)
            return
        if type(obj) is dict and all(type(key) is str for key in obj):
            for child in obj.values():
                validate(child)
            return
        raise PassrailError('value must be finite, standard JSON')
    try:
        validate(value)
        result = json.dumps(value, sort_keys=True, separators=(',', ':'),
                            ensure_ascii=False, allow_nan=False)
        result.encode('utf-8')
        return result
    except RecursionError as exc:
        raise PassrailError('JSON nesting exceeds supported depth') from exc
    except (ValueError, UnicodeError) as exc:
        raise PassrailError('invalid JSON text') from exc


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def coordination_object(value, name, max_bytes=MAX_COORDINATION_BYTES):
    if not isinstance(value, dict):
        raise PassrailError(f'{name} must be a JSON object')
    encoded = canonical(value)
    if len(encoded.encode('utf-8')) > max_bytes:
        raise PassrailError(
            f'{name} exceeds {max_bytes} canonical JSON bytes; store project data in its authoritative system and pass a reference')
    return encoded


def nonempty(value, name, max_length=256):
    if not isinstance(value, str) or not value.strip():
        raise PassrailError(f'{name} must be a nonempty string')
    if len(value) > max_length:
        raise PassrailError(f'{name} exceeds {max_length} characters')
    return value


def number(value, name, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise PassrailError(f'{name} must be finite')
    if positive and value <= 0:
        raise PassrailError(f'{name} must be positive')
    return value


def envelope(value):
    if not isinstance(value, dict):
        raise PassrailError('envelope must be an object')
    required = {'project', 'message_key', 'kind', 'role', 'priority', 'risk_class', 'payload'}
    optional = {'authority_ref', 'authority_version', 'available_at', 'expires_at',
                'max_attempts', 'correlation_id', 'requires_human'}
    if not required <= value.keys() or value.keys() - required - optional:
        raise PassrailError('missing required or unrecognized envelope fields')
    result = dict(value)
    for key in ('project', 'message_key', 'kind', 'role'):
        nonempty(result[key], key, 256)
    if type(result['priority']) is not int or not -1000 <= result['priority'] <= 1000:
        raise PassrailError('priority must be an integer in [-1000, 1000]')
    if result['risk_class'] not in ('SAFE_RETRY', 'NO_AUTO_RETRY'):
        raise PassrailError('invalid risk_class')
    coordination_object(result['payload'], 'payload')
    for key in ('authority_ref', 'authority_version', 'correlation_id'):
        if key in result:
            nonempty(result[key], key, 2048)
    if 'requires_human' in result and type(result['requires_human']) is not bool:
        raise PassrailError('requires_human must be boolean')
    result.setdefault('available_at', 0)
    number(result['available_at'], 'available_at')
    if not 0 <= result['available_at'] <= 1e12:
        raise PassrailError('available_at must be in [0, 1e12]')
    if 'expires_at' in result:
        number(result['expires_at'], 'expires_at')
        if not 0 <= result['expires_at'] <= 1e12 or result['expires_at'] <= result['available_at']:
            raise PassrailError('expires_at must be greater than available_at and <= 1e12')
    result.setdefault('max_attempts', 3)
    if type(result['max_attempts']) is not int or not 1 <= result['max_attempts'] <= 1000:
        raise PassrailError('max_attempts must be an integer in [1, 1000]')
    canonical(result)
    return result


SCHEMA = (
    'CREATE TABLE passrail_schema(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)',
    '''CREATE TABLE passrail_identity(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project TEXT NOT NULL, message_key TEXT NOT NULL,
        envelope_json TEXT NOT NULL, envelope_hash TEXT NOT NULL, payload_hash TEXT NOT NULL,
        UNIQUE(project, message_key))''',
    '''CREATE TABLE passrail_items(
        id INTEGER PRIMARY KEY REFERENCES passrail_identity(id),
        project TEXT NOT NULL, role TEXT NOT NULL, priority INTEGER NOT NULL,
        risk_class TEXT NOT NULL CHECK(risk_class IN ('SAFE_RETRY','NO_AUTO_RETRY')),
        state TEXT NOT NULL CHECK(state IN ('READY','CLAIMED','DONE','BLOCKED','FAILED',
            'DEAD_LETTER','UNKNOWN_OUTCOME','CANCELLED')),
        available_at REAL NOT NULL, expires_at REAL, max_attempts INTEGER NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL,
        consumer TEXT, claim_token TEXT, lease_start REAL, lease_expires REAL,
        CHECK((state='CLAIMED' AND consumer IS NOT NULL AND claim_token IS NOT NULL
            AND lease_start IS NOT NULL AND lease_expires IS NOT NULL) OR
            (state!='CLAIMED' AND consumer IS NULL AND claim_token IS NULL
            AND lease_start IS NULL AND lease_expires IS NULL)))''',
    '''CREATE INDEX passrail_queue ON passrail_items
        (project, role, state, priority DESC, available_at, id)''',
    '''CREATE TABLE passrail_transitions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL REFERENCES passrail_identity(id),
        at REAL NOT NULL, from_state TEXT, to_state TEXT NOT NULL,
        event TEXT NOT NULL, detail_json TEXT NOT NULL)''',
    '''CREATE INDEX passrail_transition_item ON passrail_transitions(item_id, id)''',
    '''CREATE TABLE passrail_receipts(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL REFERENCES passrail_identity(id),
        at REAL NOT NULL, state TEXT NOT NULL, receipt_json TEXT NOT NULL,
        receipt_hash TEXT NOT NULL)''',
    '''CREATE INDEX passrail_receipt_item ON passrail_receipts(item_id, id)''',
    '''CREATE TABLE passrail_archive(
        id INTEGER PRIMARY KEY REFERENCES passrail_identity(id),
        archived_at REAL NOT NULL, snapshot_json TEXT NOT NULL)''',
)


class Rail:
    """One connection per worker. All mutations use BEGIN IMMEDIATE.

    clock and fault are library-only test seams; fault(stage) may raise to prove
    transaction rollback. There is no CLI/environment failure injection switch.
    """
    def __init__(self, path=None, *, clock=time.time, fault=None):
        self.path = os.fspath(path or os.environ.get('PASSRAIL_DB') or DEFAULT_DB)
        self.clock = clock
        self.fault = fault or (lambda stage: None)
        self._secure_database_files(create_main=True)
        self.db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute('PRAGMA busy_timeout=5000')
            mode = self.db.execute('PRAGMA journal_mode=WAL').fetchone()[0]
            if mode != 'wal':
                raise PassrailError('a file-backed SQLite database with WAL is required')
            # journal_mode may create sidecars. Harden them before any claim token
            # or coordination evidence can be written.
            self._secure_database_files(create_main=False)
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA synchronous=FULL')
            self._migrate()
        except BaseException:
            self.db.close()
            raise

    def _secure_database_files(self, *, create_main):
        # SQLite's in-memory sentinel is deliberately not a filesystem path.
        if self.path == ':memory:':
            return
        targets = [(self.path, create_main), (self.path + '-wal', False),
                   (self.path + '-shm', False)]
        for path, create in targets:
            flags = os.O_RDWR | (os.O_CREAT if create else 0)
            if hasattr(os, 'O_NOFOLLOW'):
                flags |= os.O_NOFOLLOW
            try:
                fd = os.open(path, flags, 0o600)
            except FileNotFoundError:
                if create:
                    raise
                continue
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise PassrailError('database and sidecars must be regular files')
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    @contextmanager
    def transaction(self, write=True):
        self.db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        try:
            yield
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def _migrate(self):
        with self.transaction():
            exists = self.db.execute("SELECT 1 FROM sqlite_master WHERE name='passrail_schema'").fetchone()
            if exists:
                versions = [r[0] for r in self.db.execute('SELECT version FROM passrail_schema ORDER BY version')]
                if versions != [1]:
                    raise PassrailError(f'unsupported schema versions: {versions}')
                return
            for statement in SCHEMA:
                self.db.execute(statement)
            # Guard immutable evidence against accidental SQL UPDATE/DELETE.
            for table in ('passrail_schema', 'passrail_identity', 'passrail_transitions', 'passrail_receipts', 'passrail_archive'):
                for operation in ('UPDATE', 'DELETE'):
                    self.db.execute(f'''CREATE TRIGGER {table}_{operation.lower()}
                        BEFORE {operation} ON {table} BEGIN
                        SELECT RAISE(ABORT, 'immutable evidence'); END''')
            self.db.execute('INSERT INTO passrail_schema VALUES(1, ?)', (self._now(),))

    def _now(self):
        return number(self.clock(), 'clock')

    def _transition(self, item_id, old, new, event, detail, now):
        self.db.execute('''INSERT INTO passrail_transitions
            (item_id,at,from_state,to_state,event,detail_json) VALUES(?,?,?,?,?,?)''',
                        (item_id, now, old, new, event, canonical(detail)))
        self.fault('after_transition')

    def _receipt(self, item_id, state, receipt, now):
        encoded = canonical(receipt)
        self.db.execute('''INSERT INTO passrail_receipts
            (item_id,at,state,receipt_json,receipt_hash) VALUES(?,?,?,?,?)''',
                        (item_id, now, state, encoded, digest(encoded)))
        self.fault('after_receipt')

    def _item(self, item_id):
        row = self.db.execute('SELECT * FROM passrail_items WHERE id=?', (item_id,)).fetchone()
        if row is None:
            raise NotFound(f'no active item {item_id}')
        return dict(row)

    def _inspect(self, item_id, *, include_claim_token=False):
        identity = self.db.execute('SELECT * FROM passrail_identity WHERE id=?', (item_id,)).fetchone()
        if identity is None:
            raise NotFound(f'no item {item_id}')
        row = self.db.execute('SELECT * FROM passrail_items WHERE id=?', (item_id,)).fetchone()
        archived = row is None
        if archived:
            archive = self.db.execute('SELECT * FROM passrail_archive WHERE id=?', (item_id,)).fetchone()
            result = json.loads(archive['snapshot_json'])
            result['archived_at'] = archive['archived_at']
        else:
            result = dict(row)
        result.update(envelope=json.loads(identity['envelope_json']),
                      envelope_hash=identity['envelope_hash'], payload_hash=identity['payload_hash'],
                      archived=archived)
        if not include_claim_token:
            result.pop('claim_token', None)
        result['transitions'] = []
        for row in self.db.execute('SELECT * FROM passrail_transitions WHERE item_id=? ORDER BY id', (item_id,)):
            entry = dict(row)
            entry['detail'] = json.loads(entry.pop('detail_json'))
            result['transitions'].append(entry)
        result['receipts'] = []
        for row in self.db.execute('SELECT * FROM passrail_receipts WHERE item_id=? ORDER BY id', (item_id,)):
            entry = dict(row)
            entry['receipt'] = json.loads(entry.pop('receipt_json'))
            result['receipts'].append(entry)
        return result

    def inspect(self, item_id):
        with self.transaction(write=False):
            return self._inspect(item_id)

    def publish(self, value):
        value = envelope(value)
        encoded = canonical(value)
        with self.transaction():
            row = self.db.execute('SELECT * FROM passrail_identity WHERE project=? AND message_key=?',
                                  (value['project'], value['message_key'])).fetchone()
            if row:
                if row['envelope_hash'] != digest(encoded) or row['envelope_json'] != encoded:
                    raise Conflict('identity already published with a different envelope')
                return self._inspect(row['id'])
            now = self._now()
            item_id = self.db.execute('''INSERT INTO passrail_identity
                (project,message_key,envelope_json,envelope_hash,payload_hash) VALUES(?,?,?,?,?)''',
                (value['project'], value['message_key'], encoded, digest(encoded),
                 digest(canonical(value['payload'])))).lastrowid
            self.db.execute('''INSERT INTO passrail_items
                (id,project,role,priority,risk_class,state,available_at,expires_at,max_attempts,created_at,updated_at)
                VALUES(?,?,?,?,?,'READY',?,?,?,?,?)''',
                (item_id, value['project'], value['role'], value['priority'], value['risk_class'],
                 value['available_at'], value.get('expires_at'), value['max_attempts'], now, now))
            self.fault('after_state')
            self._transition(item_id, None, 'READY', 'publish', {}, now)
            return self._inspect(item_id)

    def _move(self, item, state, event, detail, now, receipt=None):
        self.db.execute('''UPDATE passrail_items SET state=?,updated_at=?,consumer=NULL,
            claim_token=NULL,lease_start=NULL,lease_expires=NULL WHERE id=?''',
                        (state, now, item['id']))
        self.fault('after_state')
        self._transition(item['id'], item['state'], state, event, detail, now)
        if receipt is not None:
            self._receipt(item['id'], state, receipt, now)

    def _expire(self, now):
        expired = self.db.execute("SELECT * FROM passrail_items WHERE state='CLAIMED' AND lease_expires<=? ORDER BY id", (now,)).fetchall()
        ids = []
        for row in expired:
            item = dict(row)
            state = ('UNKNOWN_OUTCOME' if item['risk_class'] == 'NO_AUTO_RETRY' else
                     'DEAD_LETTER' if item['attempts'] >= item['max_attempts'] else 'READY')
            detail = {'reason': 'lease expired', 'consumer': item['consumer'],
                      'attempt': item['attempts'], 'lease_expires': item['lease_expires']}
            self._move(item, state, 'expire', detail, now,
                       detail if state in TERMINAL else None)
            ids.append(item['id'])
        expired_ready = self.db.execute(
            "SELECT * FROM passrail_items WHERE state='READY' AND expires_at IS NOT NULL AND expires_at<=? ORDER BY id",
            (now,)).fetchall()
        for row in expired_ready:
            item = dict(row)
            detail = {'reason': 'envelope expired', 'expires_at': item['expires_at']}
            self._move(item, 'CANCELLED', 'expire_envelope', detail, now, detail)
            ids.append(item['id'])
        return ids

    def expire(self):
        with self.transaction():
            return [self._inspect(i) for i in self._expire(self._now())]

    def claim(self, project, role, consumer, lease_seconds=300):
        for name, value in (('project', project), ('role', role), ('consumer', consumer)):
            nonempty(value, name)
        number(lease_seconds, 'lease_seconds', positive=True)
        if lease_seconds > 86400:
            raise PassrailError('lease_seconds must be <= 86400')
        with self.transaction():
            now = self._now()
            deadline = number(now + lease_seconds, 'lease deadline')
            self._expire(now)
            row = self.db.execute('''SELECT * FROM passrail_items
                WHERE project=? AND role=? AND state='READY' AND available_at<=?
                  AND (expires_at IS NULL OR expires_at>?)
                ORDER BY priority DESC,available_at,created_at,id LIMIT 1''', (project, role, now, now)).fetchone()
            if row is None:
                return None
            item = dict(row)
            self.db.execute('''UPDATE passrail_items SET state='CLAIMED',consumer=?,claim_token=?,
                lease_start=?,lease_expires=?,attempts=attempts+1,updated_at=? WHERE id=?''',
                (consumer, secrets.token_hex(32), now, deadline, now, item['id']))
            self.fault('after_state')
            self._transition(item['id'], 'READY', 'CLAIMED', 'claim',
                             {'consumer': consumer, 'attempt': item['attempts'] + 1,
                              'lease_expires': deadline}, now)
            return self._inspect(item['id'], include_claim_token=True)

    def _claimed(self, item_id, token, now):
        item = self._item(item_id)
        if (item['state'] != 'CLAIMED' or not isinstance(token, str)
                or not secrets.compare_digest(token.encode('utf-8'), item['claim_token'].encode('utf-8'))
                or item['lease_expires'] <= now):
            raise InvalidClaim('claim token is wrong, stale, or expired')
        return item

    def mint_execution_grant(self, item_id, token, execution_request, signing_key, ttl_seconds=30):
        number(ttl_seconds, 'ttl_seconds', positive=True)
        if ttl_seconds > MAX_TTL_SECONDS:
            raise PassrailError(f'ttl_seconds must be <= {MAX_TTL_SECONDS}')
        with self.transaction():
            now = self._now()
            item = self._claimed(item_id, token, now)
            identity = self.db.execute(
                'SELECT project,message_key,envelope_hash FROM passrail_identity WHERE id=?',
                (item_id,),
            ).fetchone()
            if identity is None:
                raise NotFound(f'no item {item_id}')
            expires_at = min(float(item['lease_expires']), float(now + ttl_seconds))
            try:
                grant = signed_grant(
                    item_id=item_id,
                    project=identity['project'],
                    message_key=identity['message_key'],
                    envelope_hash=identity['envelope_hash'],
                    attempt=int(item['attempts']),
                    execution_request=execution_request,
                    issued_at=float(now),
                    expires_at=expires_at,
                    key=signing_key,
                )
            except GrantError as exc:
                raise PassrailError(str(exc)) from exc
            detail = {
                'consumer': item['consumer'],
                'attempt': item['attempts'],
                'execution_id': grant['grant']['execution_id'],
                'request_sha256': grant['grant']['request_sha256'],
                'grant_expires_at': expires_at,
                'grant_sha256': digest(canonical(grant)),
            }
            self._transition(item_id, 'CLAIMED', 'CLAIMED', 'execution_grant', detail, now)
            return grant

    def complete(self, item_id, token, receipt):
        coordination_object(receipt, 'receipt')
        with self.transaction():
            now = self._now()
            item = self._claimed(item_id, token, now)
            self._move(item, 'DONE', 'complete', {'consumer': item['consumer']}, now,
                       {'result': receipt})
            return self._inspect(item_id)

    def mark_unknown(self, item_id, token, receipt):
        coordination_object(receipt, 'receipt')
        with self.transaction():
            now = self._now()
            item = self._claimed(item_id, token, now)
            detail = {'reason': 'execution outcome uncertain', 'consumer': item['consumer'],
                      'attempt': item['attempts']}
            self._move(item, 'UNKNOWN_OUTCOME', 'unknown', detail, now, receipt)
            return self._inspect(item_id)

    def reconcile_unknown(self, item_id, resolution, actor, receipt):
        if resolution not in ('DONE', 'FAILED'):
            raise PassrailError('resolution must be DONE or FAILED')
        nonempty(actor, 'actor')
        coordination_object(receipt, 'receipt')
        if not isinstance(receipt.get('authority_ref'), str) or not receipt['authority_ref'].strip():
            raise PassrailError('reconciliation receipt requires authority_ref')
        if not isinstance(receipt.get('authority_version'), str) or not receipt['authority_version'].strip():
            raise PassrailError('reconciliation receipt requires authority_version')
        if not isinstance(receipt.get('postcondition'), dict):
            raise PassrailError('reconciliation receipt requires postcondition object')
        with self.transaction():
            now = self._now()
            item = self._item(item_id)
            if item['state'] != 'UNKNOWN_OUTCOME':
                raise PassrailError('only UNKNOWN_OUTCOME can be reconciled')
            detail = {
                'actor': actor,
                'resolution': resolution,
                'authority_ref': receipt['authority_ref'],
                'authority_version': receipt['authority_version'],
            }
            self._move(item, resolution, 'reconcile_unknown', detail, now, receipt)
            return self._inspect(item_id)

    def fail(self, item_id, token, reason, retryable=False):
        nonempty(reason, 'reason')
        if type(retryable) is not bool:
            raise PassrailError('retryable must be boolean')
        with self.transaction():
            now = self._now()
            item = self._claimed(item_id, token, now)
            state = 'FAILED'
            if retryable:
                state = ('UNKNOWN_OUTCOME' if item['risk_class'] == 'NO_AUTO_RETRY' else
                         'DEAD_LETTER' if item['attempts'] >= item['max_attempts'] else 'READY')
            detail = {'reason': reason, 'retryable': retryable, 'consumer': item['consumer'],
                      'attempt': item['attempts']}
            self._move(item, state, 'fail', detail, now, detail)
            return self._inspect(item_id)

    def block(self, item_id, token, reason, human_action):
        nonempty(reason, 'reason')
        nonempty(human_action, 'human_action')
        with self.transaction():
            now = self._now()
            item = self._claimed(item_id, token, now)
            detail = {'reason': reason, 'human_action': human_action, 'consumer': item['consumer']}
            self._move(item, 'BLOCKED', 'block', detail, now, detail)
            return self._inspect(item_id)

    def _list(self, project=None, role=None, state=None, include_archived=False):
        if state is not None and state not in STATES:
            raise PassrailError('invalid state')
        ids = [r[0] for r in self.db.execute('SELECT id FROM passrail_items ORDER BY priority DESC,available_at,id')]
        if include_archived:
            ids.extend(r[0] for r in self.db.execute('SELECT id FROM passrail_archive ORDER BY id'))
        result = []
        for item_id in ids:
            item = self._inspect(item_id)
            if ((project is None or item['project'] == project)
                    and (role is None or item['role'] == role)
                    and (state is None or item['state'] == state)):
                result.append(item)
        return result

    def list(self, project=None, role=None, state=None, include_archived=False):
        with self.transaction(write=False):
            return self._list(project, role, state, include_archived)

    def export_terminal(self):
        with self.transaction(write=False):
            return [i for i in self._list(include_archived=True) if i['state'] in TERMINAL]

    def archive(self, ids):
        ids = list(dict.fromkeys(ids))
        with self.transaction():
            now = self._now()
            items = [self._inspect(i) for i in ids]
            if any(i['state'] not in ARCHIVABLE for i in items):
                raise PassrailError('only DONE, FAILED, DEAD_LETTER, CANCELLED can be archived')
            for item in items:
                if item['archived']:
                    continue
                snapshot = self._item(item['id'])
                self.db.execute('INSERT INTO passrail_archive VALUES(?,?,?)',
                                (item['id'], now, canonical(snapshot)))
                self.db.execute('DELETE FROM passrail_items WHERE id=?', (item['id'],))
                self.fault('after_state')
                self._transition(item['id'], item['state'], item['state'], 'archive', {}, now)
            return [self._inspect(i) for i in ids]

    def health(self):
        with self.transaction(write=False):
            now = self._now()
            counts = dict.fromkeys(STATES, 0)
            counts.update({r[0]: r[1] for r in self.db.execute(
                'SELECT state,count(*) FROM passrail_items GROUP BY state')})
            archived_counts = dict.fromkeys(ARCHIVABLE, 0)
            for row in self.db.execute('SELECT snapshot_json FROM passrail_archive'):
                archived_counts[json.loads(row[0])['state']] += 1
            expired = [r[0] for r in self.db.execute(
                "SELECT id FROM passrail_items WHERE state='CLAIMED' AND lease_expires<=? ORDER BY id", (now,))]
            attention = [r[0] for r in self.db.execute(
                "SELECT id FROM passrail_items WHERE state IN ('BLOCKED','UNKNOWN_OUTCOME','DEAD_LETTER') ORDER BY id")]
            integrity = [r[0] for r in self.db.execute('PRAGMA quick_check')]
            foreign_keys = [tuple(r) for r in self.db.execute('PRAGMA foreign_key_check')]
            ready_row = self.db.execute(
                "SELECT count(*),min(created_at) FROM passrail_items WHERE state='READY' AND available_at<=? AND (expires_at IS NULL OR expires_at>?)",
                (now, now)).fetchone()
            ready = int(ready_row[0])
            oldest_created = ready_row[1]
            pending = counts['READY'] - ready
            last = self.db.execute(
                'SELECT max(at) FROM (SELECT at FROM passrail_transitions UNION ALL SELECT archived_at AS at FROM passrail_archive)').fetchone()[0]
            unknown = counts['UNKNOWN_OUTCOME']
            blocked = counts['BLOCKED']
            dead = counts['DEAD_LETTER']
            archived_dead = archived_counts['DEAD_LETTER']
            healthy = integrity == ['ok'] and not foreign_keys and unknown == 0
            operational_ok = healthy and not attention and not expired and dead == 0
            return {
                'schema_version': 1,
                'healthy': healthy,
                'ok': operational_ok,
                'counts': counts,
                'archived_counts': archived_counts,
                'ready': ready,
                'pending': pending,
                'blocked': blocked,
                'unknown_outcomes': unknown,
                'dead_letter': dead,
                'archived_dead_letter': archived_dead,
                'oldest_ready_age_seconds': None if oldest_created is None else max(0, now - oldest_created),
                'last_activity_at': last,
                'archived': sum(archived_counts.values()),
                'attention_ids': attention,
                'expired_claim_ids': expired,
                'integrity': integrity,
                'foreign_key_errors': foreign_keys,
                'journal_mode': self.db.execute('PRAGMA journal_mode').fetchone()[0],
                'synchronous': self.db.execute('PRAGMA synchronous').fetchone()[0],
            }
