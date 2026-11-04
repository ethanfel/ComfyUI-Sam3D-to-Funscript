"""Persistent Civitai tag-name searches, separated by site, rating and account."""
from contextlib import closing
import hashlib
import json
import sqlite3
import time

from .folder_recovery import recovery_directory


class TagSearchCache:
    TTL = 7 * 86400

    def __init__(self, root):
        self.path = recovery_directory(root) / 'civitai-tags.sqlite3'

    @staticmethod
    def key(site, query, level, token):
        return hashlib.sha256(json.dumps([site, query, level, token or '']).encode()).hexdigest()

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.path, timeout=5)
        db.execute('CREATE TABLE IF NOT EXISTS searches (key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated REAL NOT NULL)')
        return db

    def get(self, key):
        with closing(self.connect()) as db:
            row = db.execute('SELECT payload FROM searches WHERE key=? AND updated>?', (key, time.time()-self.TTL)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, result):
        with closing(self.connect()) as db, db:
            db.execute('INSERT OR REPLACE INTO searches VALUES (?,?,?)', (key, json.dumps(result), time.time()))
            db.execute('DELETE FROM searches WHERE updated<?', (time.time()-self.TTL,))
            db.execute('DELETE FROM searches WHERE key IN (SELECT key FROM searches ORDER BY updated DESC LIMIT -1 OFFSET 5000)')
