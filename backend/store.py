import hashlib
import json
import secrets
import sqlite3
from contextlib import contextmanager
from time import time

from backend.domain import Preferences, Profile

TTL = 24 * 3600


class Sessions:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, expires REAL NOT NULL, state TEXT NOT NULL
            )''')
            db.execute('CREATE INDEX IF NOT EXISTS sessions_expires ON sessions(expires)')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute('PRAGMA secure_delete = ON')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def key(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def purge(self):
        with self.connection() as db:
            db.execute('DELETE FROM sessions WHERE expires <= ?', (time(),))

    def create(self):
        token = secrets.token_urlsafe(32)
        state = {'profile': Profile().model_dump(), 'preferences': Preferences().model_dump(),
                 'resume': None, 'messages': [], 'selected': None}
        with self.connection() as db:
            db.execute('INSERT INTO sessions VALUES (?, ?, ?)', (self.key(token), time() + TTL, json.dumps(state)))
        return token, state

    def load(self, token):
        if not token or len(token) != 43:
            return None
        with self.connection() as db:
            row = db.execute('SELECT state FROM sessions WHERE id = ? AND expires > ?', (self.key(token), time())).fetchone()
        return json.loads(row[0]) if row else None

    def change(self, token, mutate):
        if not token or len(token) != 43:
            return None
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT state FROM sessions WHERE id = ? AND expires > ?', (self.key(token), time())).fetchone()
            if row is None:
                return None
            state = json.loads(row[0])
            mutate(state)
            db.execute('UPDATE sessions SET state = ? WHERE id = ?', (json.dumps(state), self.key(token)))
        return state

    def delete(self, token):
        if token and len(token) == 43:
            with self.connection() as db:
                db.execute('DELETE FROM sessions WHERE id = ?', (self.key(token),))
