"""Store cursor, fragment identities, and accepted source records together."""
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
CREATE TABLE IF NOT EXISTS tape_slices (
 upload TEXT NOT NULL REFERENCES uploads(name),
 member_low INTEGER NOT NULL, member_high INTEGER NOT NULL,
 line_no INTEGER NOT NULL, slot INTEGER NOT NULL, page_off INTEGER NOT NULL,
 value TEXT NOT NULL,
 PRIMARY KEY(upload, member_low, line_no)
);
CREATE TABLE IF NOT EXISTS tape_quarantine (
 upload TEXT NOT NULL REFERENCES uploads(name),
 low INTEGER NOT NULL, high INTEGER NOT NULL,
 outer_low INTEGER NOT NULL, outer_high INTEGER NOT NULL,
 reason TEXT NOT NULL,
 PRIMARY KEY(upload, low)
);
'''

#: Tables added after the initial KP1-only release; applied idempotently to
#: databases at user_version 1.
MIGRATION_V2 = '''
CREATE TABLE IF NOT EXISTS tape_slices (
 upload TEXT NOT NULL REFERENCES uploads(name),
 member_low INTEGER NOT NULL, member_high INTEGER NOT NULL,
 line_no INTEGER NOT NULL, slot INTEGER NOT NULL, page_off INTEGER NOT NULL,
 value TEXT NOT NULL,
 PRIMARY KEY(upload, member_low, line_no)
);
CREATE TABLE IF NOT EXISTS tape_quarantine (
 upload TEXT NOT NULL REFERENCES uploads(name),
 low INTEGER NOT NULL, high INTEGER NOT NULL,
 outer_low INTEGER NOT NULL, outer_high INTEGER NOT NULL,
 reason TEXT NOT NULL,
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


def commit_fragment(db, name, fragment, checkpoint, pages, slices=(), quarantine=()):
    db.executemany(
        'INSERT INTO tape_pages VALUES (?, ?, ?, ?, ?)',
        ((name, record.start, record.end, record.slot, record.value) for record in pages),
    )
    db.executemany(
        'INSERT INTO tape_slices VALUES (?, ?, ?, ?, ?, ?, ?)',
        ((name, piece.start, piece.end, piece.line, piece.slot, piece.offset, piece.value)
         for piece in slices),
    )
    db.executemany(
        'INSERT INTO tape_quarantine VALUES (?, ?, ?, ?, ?, ?)',
        ((name, item.start, item.end, item.outer_start, item.outer_end, item.reason)
         for item in quarantine),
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


def slices(db, name):
    return db.execute(
        'SELECT slot, page_off AS offset, value, member_low AS low, member_high AS high, '
        'line_no FROM tape_slices WHERE upload=? ORDER BY member_low, line_no', (name,)
    )


def quarantine(db, name):
    return db.execute(
        'SELECT low, high, outer_low, outer_high, reason FROM tape_quarantine '
        'WHERE upload=? ORDER BY low', (name,)
    )


def counts(db, name):
    page_count = db.execute('SELECT count(*) AS n FROM tape_pages WHERE upload=?', (name,)).fetchone()['n']
    member_count = db.execute(
        'SELECT count(DISTINCT member_low) AS n FROM tape_slices WHERE upload=?', (name,)
    ).fetchone()['n']
    quarantine_count = db.execute(
        'SELECT count(*) AS n FROM tape_quarantine WHERE upload=?', (name,)
    ).fetchone()['n']
    c_total = db.execute(
        'SELECT count(*) AS n FROM (SELECT member_low AS low FROM tape_slices WHERE upload=? '
        'UNION SELECT low FROM tape_quarantine WHERE upload=?)', (name, name)
    ).fetchone()['n']
    return {'pages': page_count, 'trusted_c_members': member_count,
            'quarantined_c_members': quarantine_count, 'c_records': c_total}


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


def slice_window(db, name, start, limit):
    return db.execute(
        'SELECT slot, page_off AS offset, value, member_low AS low, member_high AS high, line_no '
        'FROM tape_slices WHERE upload=? AND member_low>=? ORDER BY member_low, line_no LIMIT ?',
        (name, start, limit),
    )


def quarantine_window(db, name, start, limit):
    return db.execute(
        'SELECT low, high, outer_low, outer_high, reason FROM tape_quarantine '
        'WHERE upload=? AND low>=? ORDER BY low LIMIT ?', (name, start, limit),
    )
