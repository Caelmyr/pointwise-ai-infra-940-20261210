"""Prepare durable dispatch manifests from a seal or an operator check."""
from ..evidence import service as evidence
from . import manifest
from .contracts import page_map, slot_number

SCHEMA = '''
CREATE TABLE IF NOT EXISTS bundles (
 name TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL
);
'''


def load(db, bundle):
    row = db.execute('SELECT payload, digest FROM bundles WHERE name=?', (bundle,)).fetchone()
    if row is None:
        raise ValueError(f'unknown bundle {bundle}')
    return manifest.read(bundle, row['payload'], row['digest'])


def prepare(db, bundle, mode, model=None, pages=None, capture=None):
    if capture is None:
        if model is None or pages is None:
            raise ValueError('manual dispatch requires a model and pages')
        source = None
    else:
        if model is not None or pages is not None:
            raise ValueError('capture dispatch takes model and pages from its sealed evidence')
        model, pages, source = evidence.dispatch_source(db, capture)

    payload, digest = manifest.build(model, mode, pages, source)
    return receive(db, bundle, payload, digest)

def show(db, bundle):
    return load(db, bundle).describe()


def projected_pages(bundle, resident):
    return manifest.describe_changes(resident, bundle)


def export(db, bundle):
    record = load(db, bundle)
    payload, digest = manifest.build(record.model, record.mode, record.pages, record.source)
    return {'bundle': bundle, 'payload': payload, 'digest': digest}


def receive(db, bundle, payload, digest):
    artifact = manifest.verify_transfer(bundle, payload, digest)
    prior = db.execute('SELECT digest FROM bundles WHERE name=?', (bundle,)).fetchone()
    if prior is None:
        db.execute('INSERT INTO bundles VALUES (?, ?, ?)', (bundle, payload, digest))
    elif prior['digest'] != digest:
        raise ValueError('bundle name is already bound to different content')
    return artifact.describe()
