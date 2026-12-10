"""Store cursor, fragment identities, and accepted page records together."""
import json

from .contracts import Upload

SCHEMA = '''
CREATE TABLE IF NOT EXISTS uploads (
 name TEXT PRIMARY KEY, model TEXT NOT NULL, checkpoint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fragments (
 upload TEXT NOT NULL REFERENCES uploads(name), low INTEGER NOT NULL,
 size INTEGER NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(upload, low)
);
CREATE TABLE IF NOT EXISTS tape_pages (
 upload TEXT NOT NULL REFERENCES uploads(name), low INTEGER NOT NULL,
 high INTEGER NOT NULL, slot INTEGER NOT NULL, value TEXT NOT NULL,
 PRIMARY KEY(upload, low)
);
'''


def find(db, name):
    row = db.execute(
        'SELECT name, model, checkpoint FROM uploads WHERE name=?', (name,)
    ).fetchone()
    if row is None:
        return None
    return Upload(row['name'], row['model'], json.loads(row['checkpoint']))


def insert(db, name, model, checkpoint):
    db.execute('INSERT INTO uploads VALUES (?, ?, ?)', (name, model, json.dumps(checkpoint)))
    return Upload(name, model, checkpoint)


def find_fragment(db, name, offset):
    return db.execute(
        'SELECT size, digest FROM fragments WHERE upload=? AND low=?', (name, offset)
    ).fetchone()


def commit_fragment(db, name, fragment, checkpoint, pages):
    db.executemany(
        'INSERT INTO tape_pages VALUES (?, ?, ?, ?, ?)',
        ((name, record.start, record.end, record.slot, record.value) for record in pages),
    )
    db.execute(
        'INSERT INTO fragments VALUES (?, ?, ?, ?)',
        (name, fragment.offset, fragment.size, fragment.digest),
    )
    db.execute(
        'UPDATE uploads SET checkpoint=? WHERE name=?',
        (json.dumps(checkpoint), name),
    )


def pages(db, name):
    return db.execute(
        'SELECT slot, value, low, high FROM tape_pages WHERE upload=? ORDER BY low', (name,)
    )


def source_stats(db, name):
    row = db.execute(
        'SELECT count(*) AS chunks, coalesce(sum(size),0) AS bytes FROM fragments WHERE upload=?',
        (name,),
    ).fetchone()
    return dict(row)


def fragment_window(db, name, start, limit):
    return db.execute('SELECT low, size, digest FROM fragments WHERE upload=? AND low>=? '
                      'ORDER BY low LIMIT ?', (name, start, limit))


def page_window(db, name, start, limit):
    return db.execute('SELECT slot, value, low, high FROM tape_pages WHERE upload=? AND low>=? '
                      'ORDER BY low LIMIT ?', (name, start, limit))
