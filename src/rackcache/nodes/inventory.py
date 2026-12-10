"""SQLite-backed resident page table and node-local history."""
import json

from .contracts import RackNode

SCHEMA = '''
CREATE TABLE IF NOT EXISTS nodes (
 name TEXT PRIMARY KEY, model TEXT NOT NULL, profile TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS resident (
 node TEXT NOT NULL REFERENCES nodes(name), slot INTEGER NOT NULL, value TEXT NOT NULL,
 PRIMARY KEY(node, slot)
);
CREATE TABLE IF NOT EXISTS node_changes (
 node TEXT NOT NULL REFERENCES nodes(name), revision INTEGER NOT NULL, action TEXT NOT NULL,
 detail TEXT NOT NULL, PRIMARY KEY(node, revision)
);
'''


def find(db, node):
    row = db.execute('SELECT * FROM nodes WHERE name=?', (node,)).fetchone()
    if row is None:
        return None
    pages = {str(page['slot']): page['value'] for page in db.execute(
        'SELECT slot, value FROM resident WHERE node=? ORDER BY slot', (node,)
    )}
    return RackNode(row['name'], row['model'], row['profile'], row['revision'], pages)


def seed(db, node, model, profile, pages):
    db.execute('INSERT INTO nodes VALUES (?, ?, ?, 0)', (node, model, profile))
    db.executemany('INSERT INTO resident VALUES (?, ?, ?)',
                   ((node, int(slot), value) for slot, value in pages.items()))
    note(db, node, 0, 'register', {'seeded': sorted(map(int, pages))})


def write_pages(db, current, pages):
    removed = current.pages.keys() - pages.keys()
    db.executemany('DELETE FROM resident WHERE node=? AND slot=?',
                   ((current.name, int(slot)) for slot in removed))
    db.executemany(
        'INSERT INTO resident VALUES (?, ?, ?) ON CONFLICT(node, slot) DO UPDATE SET value=excluded.value',
        ((current.name, int(slot), value) for slot, value in pages.items() if current.pages.get(slot) != value),
    )
    db.execute('UPDATE nodes SET revision=revision+1 WHERE name=?', (current.name,))
    return current.revision + 1


def note(db, node, revision, action, detail):
    db.execute('INSERT INTO node_changes VALUES (?, ?, ?, ?)',
               (node, revision, action, json.dumps(detail, sort_keys=True)))


def changes(db, node, since, limit):
    rows = db.execute(
        'SELECT revision, action, detail FROM node_changes '
        'WHERE node=? AND revision>=? ORDER BY revision LIMIT ?',
        (node, since, limit),
    )
    return [
        {
            'revision': row['revision'],
            'action': row['action'],
            'detail': json.loads(row['detail']),
        }
        for row in rows
    ]
