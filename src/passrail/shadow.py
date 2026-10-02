"""Best-effort observation helpers for shadow adopters.

Passrail does not know project schemas. Callers map canonical events to a small
coordination envelope only after their canonical operation has succeeded.
"""
from .core import PassrailError, Rail, nonempty


def observation_envelope(event, *, project='passrail-shadow'):
    """Map a sanitized canonical-event reference without copying the event record."""
    if not isinstance(event, dict):
        raise PassrailError('shadow event must be an object')
    for field in ('event_id', 'type', 'role', 'authority_ref', 'authority_version'):
        nonempty(event.get(field), field, 2048 if field.startswith('authority_') else 256)
    return {
        'project': project,
        'message_key': event['event_id'],
        'kind': event['type'],
        'role': event['role'],
        'priority': 0,
        'risk_class': 'SAFE_RETRY',
        'authority_ref': event['authority_ref'],
        'authority_version': event['authority_version'],
        'payload': {'observation_only': True, 'event_id': event['event_id']},
    }


def observe(path, envelope):
    """Publish an already-formed envelope without gating canonical behavior."""
    try:
        with Rail(path) as rail:
            item = rail.publish(envelope)
        return {'ok': True, 'item_id': item['id'], 'envelope_hash': item['envelope_hash']}
    except Exception as exc:
        return {'ok': False, 'error': type(exc).__name__, 'message': str(exc)}
