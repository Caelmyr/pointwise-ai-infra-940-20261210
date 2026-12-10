"""Resumable, offset-checked cache tape intake."""
import hashlib

from ..wire import service as wire
from . import journal
from .contracts import block_offset, fragment

SCHEMA = journal.SCHEMA


def lookup(db, tape):
    found = journal.find(db, tape)
    if found is None:
        raise ValueError(f'unknown tape {tape}')
    return found


def open_tape(db, tape, model):
    existing = journal.find(db, tape)
    if existing is None:
        existing = journal.insert(db, tape, model, wire.initial_checkpoint())
    if model != existing.model:
        raise ValueError('tape already has a different model')
    return {
        'tape': existing.name,
        'model': existing.model,
        **wire.inspect(existing.checkpoint),
    }


def append(db, tape, offset, block):
    current = lookup(db, tape)
    submitted = fragment(offset, block, hashlib.sha256(block).hexdigest())
    if offset < current.checkpoint['offset']:
        before = journal.find_fragment(db, tape, offset)
        if before is None or (before['size'], before['digest']) != (submitted.size, submitted.digest):
            raise ValueError('fragment conflicts with bytes already accepted at that offset')
        return {
            'tape': tape,
            'retried': True,
            **wire.inspect(current.checkpoint),
        }
    if offset != current.checkpoint['offset']:
        raise ValueError(f'next byte must be {current.checkpoint["offset"]}')
    new, parsed = wire.feed_full(current.checkpoint, block)
    journal.commit_fragment(db, tape, submitted, new, parsed.pages,
                           parsed.slices, parsed.quarantine)
    return {
        'tape': tape,
        'retried': False,
        **wire.inspect(new),
    }


def status(db, tape):
    current = lookup(db, tape)
    return {
        'tape': current.name,
        'model': current.model,
        **wire.inspect(current.checkpoint),
        **journal.source_stats(db, tape),
        **journal.counts(db, tape),
    }


def sealed_pages(db, tape):
    current = lookup(db, tape)
    seal_counters(db, current)
    return current, journal.pages(db, tape)


def sealed_evidence(db, tape):
    """Return the sealed checkpoint plus all P, F-slice and quarantine rows."""
    current = lookup(db, tape)
    seal_counters(db, current)
    return (current, journal.pages(db, tape).fetchall(),
            journal.slices(db, tape).fetchall(),
            journal.quarantine(db, tape).fetchall())


def tape_has_compressed(db, tape):
    return journal.counts(db, tape)['c_records'] > 0


def trace(db, tape, start=0, limit=20):
    """Show which accepted fragments and records contributed to a byte window."""
    block_offset(start)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be within 1..100')
    current = lookup(db, tape)
    fragments = [{'range': [row['low'], row['low'] + row['size']], 'digest': row['digest']}
                 for row in journal.fragment_window(db, tape, start, limit)]
    records = [{'range': [row['low'], row['high']], 'slot': row['slot'], 'value': row['value']}
               for row in journal.page_window(db, tape, start, limit)]
    slices = [{
        'range': [row['low'], row['high']],
        'slot': row['slot'], 'offset': row['offset'], 'value': row['value'], 'line': row['line_no'],
    } for row in journal.slice_window(db, tape, start, limit)]
    quarantined = [{
        'range': [row['low'], row['high']],
        'outer_range': [row['outer_low'], row['outer_high']],
        'reason': row['reason'],
    } for row in journal.quarantine_window(db, tape, start, limit)]
    return {
        'tape': tape,
        'start': start,
        'offset': current.checkpoint['offset'],
        'fragments': fragments,
        'records': records,
        'slices': slices,
        'quarantined': quarantined,
        'next_fragment': fragments[-1]['range'][1] if fragments else None,
        'next_record': records[-1]['range'][1] if records else None,
        'next_slice': slices[-1]['range'][1] if slices else None,
        'next_quarantine': quarantined[-1]['range'][1] if quarantined else None,
    }


def seal_counters(db, current):
    raw = wire.require_sealed(current.checkpoint)
    stored = journal.source_stats(db, current.name)
    if stored['bytes'] != current.checkpoint['offset']:
        raise ValueError('sealed tape cursor disagrees with fragment journal')
    return raw, stored['bytes']
