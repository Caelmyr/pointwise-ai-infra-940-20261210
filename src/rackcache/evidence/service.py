"""Seal-backed evidence registers for operators preparing dispatches."""
import json

from ..uploads import service as uploads
from ..wire.contracts import SLOT_COUNT
from .contracts import Capture
from .reconcile import (
    canonical,
    compare_findings,
    fingerprint,
    origin_by_slot,
    reconcile_tape,
    summarize,
)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS captures (
 name TEXT PRIMARY KEY, tape TEXT NOT NULL REFERENCES uploads(name),
 digest TEXT NOT NULL, payload TEXT NOT NULL
);
'''


def fetch(db, name):
    row = db.execute('SELECT digest, payload FROM captures WHERE name=?', (name,)).fetchone()
    if row is None:
        raise ValueError(f'unknown capture {name}')
    payload = json.loads(row['payload'])
    if fingerprint(payload) != row['digest']:
        raise ValueError('capture failed its persisted integrity check')
    return Capture.from_payload(name, payload), row['digest']


def report(capture, digest):
    return {
        'capture': capture.name,
        'digest': digest,
        'pages': capture.adopted,
        'summary': summarize(capture),
        'quarantine_count': len(capture.quarantined),
        **capture.payload(),
    }


def freeze(db, capture, tape):
    row = db.execute('SELECT tape FROM captures WHERE name=?', (capture,)).fetchone()
    if row is not None:
        if row['tape'] != tape:
            raise ValueError('capture already points to a different tape')
        return report(*fetch(db, capture))
    upload, page_rows, slice_rows, quarantine_rows = uploads.sealed_evidence(db, tape)
    findings = reconcile_tape(page_rows, slice_rows)
    stats = uploads.journal.counts(db, tape)
    count = upload.checkpoint['count']
    # The seal counter counts P records plus every C with a complete outer
    # boundary (trusted members and quarantined members alike).
    if stats['pages'] != sum(1 for _ in page_rows):
        raise ValueError('sealed P record count disagrees with journal')
    if stats['pages'] + stats['trusted_c_members'] + stats['quarantined_c_members'] != count:
        raise ValueError('sealed outer record count disagrees with accepted evidence')
    quarantined = tuple({
        'range': [item['low'], item['high']],
        'outer_range': [item['outer_low'], item['outer_high']],
        'reason': item['reason'],
    } for item in quarantine_rows)
    sealed = Capture(capture, upload.name, upload.model, upload.checkpoint['offset'],
                     count, findings, quarantined)
    payload = sealed.payload()
    digest = fingerprint(payload)
    db.execute('INSERT INTO captures VALUES (?, ?, ?, ?)', (capture, tape, digest, canonical(payload)))
    return report(sealed, digest)


def view(db, capture):
    return report(*fetch(db, capture))


def dispatch_source(db, capture):
    record, digest = fetch(db, capture)
    return record.model, record.adopted, {'capture': capture, 'digest': digest, 'tape': record.tape,
                                           'ranges': origin_by_slot(record)}


def diff(db, before, after):
    first, original = fetch(db, before)
    second, revised = fetch(db, after)
    if first.model != second.model:
        raise ValueError('only captures of the same model can be compared')
    changes = compare_findings(first, second)
    return {
        'before': first.name,
        'after': second.name,
        'model': first.model,
        'changes': changes,
        'digests': [original, revised],
        'counts': [summarize(first), summarize(second)],
    }


def page_evidence(db, capture, slot):
    if type(slot) is not int or not 0 <= slot < SLOT_COUNT:
        raise ValueError('slot does not fit the cache layout')
    recorded, digest = fetch(db, capture)
    for finding in recorded.findings:
        if finding.slot == slot:
            return {'capture': capture, 'digest': digest, **finding.report()}
    return {'capture': capture, 'digest': digest, 'slot': slot, 'status': 'absent', 'ranges': [], 'value': None}
