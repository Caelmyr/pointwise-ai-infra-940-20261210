"""Delivery tracking independent of subsequent cache eviction."""
import json

SCHEMA = '''
CREATE TABLE IF NOT EXISTS installs (
 ticket TEXT PRIMARY KEY, node TEXT NOT NULL REFERENCES nodes(name),
 bundle TEXT NOT NULL REFERENCES bundles(name), revision INTEGER NOT NULL,
 payload TEXT NOT NULL, UNIQUE(node, revision)
);
'''


def find(db, ticket):
    row = db.execute('SELECT payload FROM installs WHERE ticket=?', (ticket,)).fetchone()
    return None if row is None else json.loads(row['payload'])


def save(db, receipt):
    request = receipt.request
    db.execute('INSERT INTO installs VALUES (?, ?, ?, ?, ?)',
               (request.ticket, request.node, request.bundle, receipt.after,
                json.dumps(receipt.describe(), sort_keys=True)))


def records(db, node, after, limit):
    return [json.loads(row['payload']) for row in db.execute(
        'SELECT payload FROM installs WHERE node=? AND revision>? ORDER BY revision LIMIT ?',
        (node, after, limit),
    )]


def for_bundle(db, node, bundle):
    return [json.loads(row['payload']) for row in db.execute(
        'SELECT payload FROM installs WHERE node=? AND bundle=? ORDER BY revision', (node, bundle)
    )]
