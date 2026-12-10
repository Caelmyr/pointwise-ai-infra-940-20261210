"""Shared command dispatch with one transaction per business operation."""
import inspect
import json
import re
import sqlite3
from contextlib import contextmanager

from .bundles import service as bundles
from .dispatch import service as dispatch
from .evidence import service as evidence
from .loading import service as loading
from .nodes import service as nodes
from .probes import service as probes
from .uploads import service as uploads

OPERATIONS = {
    'open': uploads.open_tape, 'upload-status': uploads.status,
    'append': uploads.append, 'capture': evidence.freeze, 'capture-view': evidence.view,
    'pack': bundles.prepare, 'bundle': bundles.show, 'node': nodes.register,
    'resident': nodes.show, 'evict': nodes.evict, 'node-history': nodes.history,
    'compatibility': loading.compatibility, 'install': loading.install,
    'receipt': loading.view, 'installs': loading.history,
    'probe': probes.run, 'probe-view': probes.view, 'probe-diff': probes.diff,
    'upload-log': uploads.trace, 'capture-diff': evidence.diff, 'page-evidence': evidence.page_evidence,
    'bundle-out': bundles.export, 'bundle-in': bundles.receive,
    'resident-slots': nodes.status_set, 'evict-many': nodes.evict_many,
    'check-install': loading.check, 'install-trace': loading.trace_bundle,
    'probe-timeline': probes.timeline, 'node-job': probes.node_job,
    'dispatch': dispatch.dispatch, 'dispatch-view': dispatch.view,
    'auto-pack': dispatch.dispatch, 'dispatch-status': dispatch.view,
    'repair': loading.repair, 'repair-view': loading.repair_view,
    'repair-history': loading.repair_history,
    'restore': loading.repair, 'restore-view': loading.repair_view,
    'patch': loading.repair, 'patch-view': loading.repair_view,
}
_NAMES = {'tape', 'model', 'capture', 'bundle', 'node', 'ticket', 'job', 'before', 'after'}
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')
_READS = {'upload-status', 'capture-view', 'bundle', 'resident', 'node-history',
          'compatibility', 'receipt', 'installs', 'probe-view', 'probe-diff', 'upload-log',
          'capture-diff', 'page-evidence', 'bundle-out', 'resident-slots', 'check-install',
          'install-trace', 'probe-timeline', 'node-job',
          'dispatch-view', 'repair-view', 'repair-history',
          'dispatch-status', 'restore-view', 'patch-view'}


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON field {key}')
        result[key] = value
    return result


def load_arguments(text):
    data = json.loads(text, object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise ValueError('command arguments must be a JSON object')
    return data


def connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys=ON')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        schemas = '\n'.join(
            module.SCHEMA for module in
            (uploads, evidence, bundles, dispatch, nodes, loading, probes)
        )
        if version == 0:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('BEGIN IMMEDIATE;\n' + schemas + '\nPRAGMA user_version=2;\nCOMMIT;')
        elif version < 2:
            # Idempotent CREATE TABLE IF NOT EXISTS adds the C-tape and repair
            # tables to databases created by the KP1-only release.
            db.executescript('BEGIN IMMEDIATE;\n' + schemas + '\nPRAGMA user_version=2;\nCOMMIT;')
    except BaseException:
        db.close()
        raise
    return db


@contextmanager
def transaction(db, write=True):
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def decode_hex(data):
    if not isinstance(data, str) or len(data) % 2 or re.fullmatch(r'[0-9A-Fa-f]*', data) is None:
        raise ValueError('data must be an even-length hex string')
    return bytes.fromhex(data)


def call(db, command, arguments):
    if command not in OPERATIONS:
        raise ValueError(f'unknown command {command}')
    function = OPERATIONS[command]
    arguments = arguments.copy()
    if 'db' in arguments:
        raise ValueError('db is provided by the service')
    if command == 'append' and 'data' in arguments and 'block' not in arguments:
        arguments['block'] = decode_hex(arguments.pop('data'))
    if command == 'append' and not isinstance(arguments.get('block'), bytes):
        raise ValueError('append requires hex data')
    try:
        inspect.signature(function).bind(db, **arguments)
    except TypeError as error:
        raise ValueError(str(error)) from error
    for key in arguments.keys() & _NAMES:
        value = arguments[key]
        if key == 'after' and command == 'installs':
            continue
        if value is None and command == 'pack' and key in {'capture', 'model'}:
            continue
        if not isinstance(value, str) or not _NAME.fullmatch(value):
            raise ValueError(f'{key} must be a short ASCII identifier')
    with transaction(db, command not in _READS):
        return function(db, **arguments)
