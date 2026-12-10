"""Persist run evidence so old diagnostics keep their original meaning."""
import json

from ..nodes import service as nodes
from .contracts import request
from .evaluate import compare, evaluate, summarize

SCHEMA = '''
CREATE TABLE IF NOT EXISTS probes (
 job TEXT PRIMARY KEY, node TEXT NOT NULL REFERENCES nodes(name),
 signature TEXT NOT NULL, payload TEXT NOT NULL
);
'''


def run(db, job, node, slots, query=None):
    probe = request(job, node, slots, query)
    signature = json.dumps(probe.signature(), sort_keys=True)
    old = db.execute('SELECT signature, payload FROM probes WHERE job=?', (job,)).fetchone()
    if old is not None:
        if signature != old['signature']:
            raise ValueError('job already bound to a different probe')
        return json.loads(old['payload'])
    result = evaluate(nodes.lookup(db, node), probe)
    db.execute(
        'INSERT INTO probes VALUES (?, ?, ?, ?)',
        (job, node, signature, json.dumps(result)),
    )
    return result


def view(db, job):
    row = db.execute('SELECT payload FROM probes WHERE job=?', (job,)).fetchone()
    if row is None:
        raise ValueError(f'unknown probe job {job}')
    return json.loads(row['payload'])


def diff(db, before, after):
    first, second = view(db, before), view(db, after)
    if first['node'] != second['node'] or first['slots'] != second['slots'] or first['query'] != second['query']:
        raise ValueError('probe comparison requires the same node, slots and weights')
    return {
        'before': before,
        'after': after,
        'revisions': [first['revision'], second['revision']],
        **compare(first, second),
    }


def timeline(db, node, limit=20, cursor=None):
    """Read a stable window of probe jobs in their execution order."""
    nodes.lookup(db, node)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be within 1..100')
    if cursor is None:
        cursor = 0
    if type(cursor) is not int or cursor < 0:
        raise ValueError('cursor must be a nonnegative integer')
    rows = db.execute('SELECT rowid, payload FROM probes WHERE node=? AND rowid>? '
                      'ORDER BY rowid LIMIT ?', (node, cursor, limit)).fetchall()
    jobs = [json.loads(row['payload']) for row in rows]
    return {
        'node': node,
        'jobs': jobs,
        'cursor': rows[-1]['rowid'] if rows else cursor,
        'summary': summarize(jobs),
    }


def node_job(db, node, job):
    result = view(db, job)
    if result['node'] != node:
        raise ValueError('job belongs to a different node')
    return result
