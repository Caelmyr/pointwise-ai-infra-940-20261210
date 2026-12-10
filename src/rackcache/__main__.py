"""Command line for the offline rack transport."""
import argparse
import json
import os
import sys
from contextlib import closing
from pathlib import Path

from . import app, diagnostics
from .http import RackHTTPServer
from .wire import service as wire


def parser():
    cli = argparse.ArgumentParser(description='Offline prefill cache dispatch')
    cli.add_argument('--db', default=os.environ.get('RACKCACHE_DB', 'rackcache.db'))
    commands = cli.add_subparsers(dest='command', required=True)
    for operation in app.OPERATIONS:
        item = commands.add_parser(operation)
        item.add_argument('arguments', nargs='?', default='{}', help='JSON object or @file')
    scan = commands.add_parser('scan')
    scan.add_argument('path', type=Path)
    scan.add_argument('--chunk', type=int, default=128)
    demo = commands.add_parser('demo')
    demo.add_argument('--chunk', type=int, default=7)
    bench = commands.add_parser('bench')
    bench.add_argument('--records', type=int, default=1000)
    bench.add_argument('--chunk', type=int, default=128)
    bench.add_argument('--rounds', type=int, default=5)
    fuzz = commands.add_parser('fuzz')
    fuzz.add_argument('--rounds', type=int, default=60)
    fuzz.add_argument('--seed', type=int, default=1360)
    verify_c = commands.add_parser('verify-c')
    verify_c.add_argument('--database', default=None, help='SQLite path (default: fresh temp DB)')
    verify_c.add_argument('--chunk', type=int, default=5)
    verify_c.add_argument('--seed', type=int, default=20261210)
    verify_c.add_argument('--json', action='store_true')
    serve = commands.add_parser('serve')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=19860)
    return cli


def execute(args):
    if args.command == 'serve':
        if args.db == ':memory:':
            raise ValueError('serve requires a persistent database path')
        with closing(app.connect(args.db)):
            pass
        with RackHTTPServer((args.host, args.port), args.db) as server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        return None
    if args.command == 'scan':
        with args.path.open('rb') as tape:
            return wire.inspect_file(tape, args.chunk)
    if args.command == 'demo':
        return diagnostics.principal_demo(args.db, args.chunk)
    if args.command == 'bench':
        return diagnostics.bench(args.records, args.chunk, args.rounds)
    if args.command == 'fuzz':
        return diagnostics.fuzz(args.rounds, args.seed)
    if args.command == 'verify-c':
        from . import cverify
        report = cverify.run_acceptance(db_path=args.database, chunk=args.chunk, seed=args.seed)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(cverify.format_report(report))
        return None

    text = args.arguments
    if text.startswith('@'):
        text = Path(text[1:]).read_text(encoding='utf-8')
    with closing(app.connect(args.db)) as db:
        return app.call(db, args.command, app.load_arguments(text))


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(args)
    except (OSError, ValueError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
        return 2
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
