"""Disposable offline cache. No network, pickle, raw model calls or public DB."""
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .memory import encoded


def revision(*names):
    return sha256(b''.join(Path(__file__).with_name(n + '.py').read_bytes() for n in names)).hexdigest()


class Cache:
    def __init__(self, db):
        self.db = db
        self.stats = Counter()
        db.execute('CREATE TABLE IF NOT EXISTS results (kind TEXT, key TEXT, body BLOB, hash TEXT, PRIMARY KEY(kind, key))')

    def fetch(self, kind, key, compute):
        result = self.db.execute('SELECT body, hash FROM results WHERE kind=? AND key=?', (kind, key)).fetchone()
        if result and sha256(result[0]).hexdigest() == result[1]:
            self.stats[kind + '_hits'] += 1
            return json.loads(result[0])
        value = compute()
        data = encoded(value)
        self.db.execute('INSERT OR REPLACE INTO results VALUES (?,?,?,?)', (kind, key, data, sha256(data).hexdigest()))
        self.stats[kind + '_misses'] += 1
        if self.stats[kind + '_misses'] % 250 == 0:
            self.db.commit()
        return value


@contextmanager
def opened(path=None):
    db = sqlite3.connect(path or ':memory:')
    try:
        yield Cache(db)
    finally:
        db.commit()
        db.close()
