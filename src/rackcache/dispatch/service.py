"""Operator-facing auto dispatch for KP1 tapes carrying compressed C members.

Strategy ``fragment-overlay-v1``
---------------------------------
Compressed page slices are incremental evidence: a slot becomes a deliverable
page only when trusted P/F contributions cover all eight bytes and every
overlapping position agrees.  The resulting artifact is an *overlay* bundle:
only fully verified pages are listed, so a modern incremental rack keeps its
unlisted warm pages (for example a preheated page whose prefix matches a slice).
A legacy rack accepts images only and is rejected by the ordinary load-time
capability check, which the duty run observes instead of bypassing.

Exactly one delivery is signed out per source tape.  Re-submitting the same
tape (even under a fresh capture name or a fresh bundle name) reads back the
bound artifact; the binding is persisted in SQLite alongside the bundle.
"""
import hashlib
import re

from ..bundles import service as bundles
from ..evidence import service as evidence
from ..uploads import service as uploads
from . import journal

SCHEMA = journal.SCHEMA

STRATEGY = 'fragment-overlay-v1'
MODE = 'overlay'
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')


def default_bundle_name(tape):
    candidate = f'auto-{tape}'
    if len(candidate) <= 64 and _NAME.fullmatch(candidate):
        return candidate
    digest = hashlib.sha256(tape.encode('utf-8')).hexdigest()[:16]
    return f'auto-{digest}'


def _report(binding, describe, reused, requested_capture=None, requested_bundle=None):
    result = dict(describe)
    result['dispatch_strategy'] = STRATEGY
    result['dispatch_reused'] = reused
    result['source_tape'] = binding['tape']
    result['source_capture'] = binding['capture']
    if requested_capture is not None and requested_capture != binding['capture']:
        result['requested_capture'] = requested_capture
    if requested_bundle is not None and requested_bundle != binding['bundle']:
        result['requested_bundle'] = requested_bundle
    return result


def dispatch(db, capture, bundle=None):
    sealed, _digest = evidence.fetch(db, capture)
    tape = sealed.tape
    binding = journal.find(db, tape)
    if binding is not None:
        describe = bundles.load(db, binding['bundle']).describe()
        return _report(binding, describe, True, capture, bundle)

    if not uploads.tape_has_compressed(db, tape):
        raise ValueError('dispatch strategy requires a KP1-C tape; use pack with an explicit mode')
    if not sealed.adopted:
        raise ValueError('no fully verified page: nothing to dispatch from this tape')

    name = bundle or default_bundle_name(tape)
    if not isinstance(name, str) or _NAME.fullmatch(name) is None:
        raise ValueError('bundle must be a short ASCII identifier')
    describe = bundles.prepare(db, bundle=name, mode=MODE, capture=capture)

    record = {
        'tape': tape,
        'capture': capture,
        'bundle': name,
        'strategy': STRATEGY,
        'digest': describe['digest'],
        'payload': describe,
    }
    journal.save(db, record)
    stored = journal.find(db, tape)
    return _report(stored, describe, False)


def view(db, tape=None, capture=None, bundle=None):
    binding = None
    if tape is not None:
        binding = journal.find(db, tape)
    elif capture is not None:
        sealed, _digest = evidence.fetch(db, capture)
        binding = journal.find(db, sealed.tape)
    elif bundle is not None:
        binding = journal.find_by_bundle(db, bundle)
    else:
        raise ValueError('dispatch-view requires tape, capture or bundle')
    if binding is None:
        raise ValueError('no dispatch binding for the requested source')
    describe = bundles.load(db, binding['bundle']).describe()
    return {
        'tape': binding['tape'],
        'capture': binding['capture'],
        'bundle': binding['bundle'],
        'strategy': binding['strategy'],
        'digest': binding['digest'],
        'bundle_view': describe,
    }
