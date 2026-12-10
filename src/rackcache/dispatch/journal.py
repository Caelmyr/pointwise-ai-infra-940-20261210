"""Persistent one-delivery-per-source-tape bindings for C-tapes."""
import json

SCHEMA = '''
CREATE TABLE IF NOT EXISTS source_dispatches (
 tape TEXT PRIMARY KEY REFERENCES uploads(name),
 capture TEXT NOT NULL,
 bundle TEXT NOT NULL REFERENCES bundles(name),
 strategy TEXT NOT NULL,
 digest TEXT NOT NULL,
 payload TEXT NOT NULL
);
'''


def find(db, tape):
    row = db.execute(
        'SELECT tape, capture, bundle, strategy, digest, payload '
        'FROM source_dispatches WHERE tape=?', (tape,)
    ).fetchone()
    return None if row is None else {
        'tape': row['tape'], 'capture': row['capture'], 'bundle': row['bundle'],
        'strategy': row['strategy'], 'digest': row['digest'],
        'payload': json.loads(row['payload']),
    }


def find_by_bundle(db, bundle):
    row = db.execute(
        'SELECT tape, capture, bundle, strategy, digest, payload '
        'FROM source_dispatches WHERE bundle=?', (bundle,)
    ).fetchone()
    return None if row is None else {
        'tape': row['tape'], 'capture': row['capture'], 'bundle': row['bundle'],
        'strategy': row['strategy'], 'digest': row['digest'],
        'payload': json.loads(row['payload']),
    }


def save(db, record):
    db.execute(
        'INSERT INTO source_dispatches VALUES (?, ?, ?, ?, ?, ?)',
        (record['tape'], record['capture'], record['bundle'], record['strategy'],
         record['digest'], json.dumps(record['payload'], sort_keys=True)),
    )
