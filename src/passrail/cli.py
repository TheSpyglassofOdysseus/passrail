"""JSON command interface. Errors use stderr and nonzero exit status."""
import argparse
import json
import sqlite3
import sys

from .core import PassrailError, Rail, STATES, canonical


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise PassrailError(message)


def read_json(path):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise PassrailError(f'duplicate JSON key: {key}')
            result[key] = value
        return result
    try:
        with open(path, encoding='utf-8') as handle:
            value = json.load(handle, object_pairs_hook=pairs)
    except RecursionError as exc:
        raise PassrailError('JSON nesting exceeds supported depth') from exc
    canonical(value)
    return value


def parser():
    root = Parser(prog='passrail')
    root.add_argument('--db', help='SQLite path (otherwise PASSRAIL_DB or server default)')
    commands = root.add_subparsers(dest='command', required=True, parser_class=Parser)
    for name in ('init', 'expire', 'health', 'export-terminal'):
        commands.add_parser(name)
    pub = commands.add_parser('publish')
    pub.add_argument('--file', required=True)
    claim = commands.add_parser('claim')
    for name in ('project', 'role', 'consumer'):
        claim.add_argument('--' + name, required=True)
    claim.add_argument('--lease-seconds', type=float, default=300)
    inspect = commands.add_parser('inspect')
    inspect.add_argument('item_id', type=int)
    listing = commands.add_parser('list')
    for name in ('project', 'role'):
        listing.add_argument('--' + name)
    listing.add_argument('--state', choices=STATES)
    listing.add_argument('--include-archived', action='store_true')
    for name in ('complete', 'unknown', 'fail', 'block'):
        finish = commands.add_parser(name)
        finish.add_argument('item_id', type=int)
        finish.add_argument('--token', required=True)
        if name in ('complete', 'unknown'):
            finish.add_argument('--receipt-file', required=True)
        else:
            finish.add_argument('--reason', required=True)
        if name == 'fail':
            finish.add_argument('--retryable', action='store_true')
        if name == 'block':
            finish.add_argument('--human-action', required=True)
    reconcile = commands.add_parser('reconcile')
    reconcile.add_argument('item_id', type=int)
    reconcile.add_argument('--resolution', choices=('DONE', 'FAILED'), required=True)
    reconcile.add_argument('--actor', required=True)
    reconcile.add_argument('--receipt-file', required=True)
    archive = commands.add_parser('archive')
    archive.add_argument('--ids', nargs='+', type=int, required=True)
    return root


def main(argv=None):
    try:
        args = parser().parse_args(argv)
        # Parse user files before opening/initializing the coordination database.
        value = read_json(args.file) if args.command == 'publish' else None
        receipt = read_json(args.receipt_file) if args.command in ('complete', 'unknown', 'reconcile') else None
        with Rail(args.db) as rail:
            command = args.command
            if command == 'init':
                result = {'db': rail.path, 'schema_version': 1}
            elif command == 'publish':
                result = rail.publish(value)
            elif command == 'claim':
                result = rail.claim(args.project, args.role, args.consumer, args.lease_seconds)
            elif command == 'inspect':
                result = rail.inspect(args.item_id)
            elif command == 'list':
                result = rail.list(args.project, args.role, args.state, args.include_archived)
            elif command == 'complete':
                result = rail.complete(args.item_id, args.token, receipt)
            elif command == 'unknown':
                result = rail.mark_unknown(args.item_id, args.token, receipt)
            elif command == 'fail':
                result = rail.fail(args.item_id, args.token, args.reason, args.retryable)
            elif command == 'block':
                result = rail.block(args.item_id, args.token, args.reason, args.human_action)
            elif command == 'reconcile':
                result = rail.reconcile_unknown(
                    args.item_id, args.resolution, args.actor, receipt
                )
            elif command == 'archive':
                result = rail.archive(args.ids)
            else:
                result = getattr(rail, command.replace('-', '_'))()
        print(canonical(result))
        return 0 if command != 'health' or result['ok'] else 1
    except (PassrailError, sqlite3.Error, OSError, ValueError, OverflowError, RecursionError) as exc:
        print(json.dumps({'error': type(exc).__name__, 'message': str(exc)}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
