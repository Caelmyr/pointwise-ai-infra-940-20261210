"""Durable idempotent records for receipt-backed missing-page repairs."""
import json

SCHEMA = '''
CREATE TABLE IF NOT EXISTS page_repairs (
 request TEXT PRIMARY KEY,
 ticket TEXT NOT NULL REFERENCES installs(ticket),
 node TEXT NOT NULL REFERENCES nodes(name),
 slot INTEGER NOT NULL,
 value TEXT NOT NULL,
 revision INTEGER NOT NULL,
 payload TEXT NOT NULL
);
'''


def find(db, request):
    row = db.execute('SELECT payload FROM page_repairs WHERE request=?', (request,)).fetchone()
    return None if row is None else json.loads(row['payload'])


def save(db, record):
    db.execute(
        'INSERT INTO page_repairs VALUES (?, ?, ?, ?, ?, ?, ?)',
        (record['request'], record['ticket'], record['node'], record['slot'],
         record['value'], record['revision'], json.dumps(record, sort_keys=True)),
    )


def records(db, ticket=None, node=None, limit=100):
    clauses = []
    params = []
    if ticket is not None:
        clauses.append('ticket=?')
        params.append(ticket)
    if node is not None:
        clauses.append('node=?')
        params.append(node)
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    params.append(limit)
    rows = db.execute(
        f'SELECT payload FROM page_repairs{where} ORDER BY rowid DESC LIMIT ?', params,
    )
    return [json.loads(row['payload']) for row in rows]
