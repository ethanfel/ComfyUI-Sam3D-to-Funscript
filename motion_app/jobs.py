"""Durable job ownership. An uncertain submission is never silently resubmitted."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

ACTIVE = ('preparing', 'submitting', 'running', 'collecting')
TERMINAL = ('complete', 'failed', 'cancelled', 'conflict', 'unknown')


class Jobs:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, prompt_id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
                resource TEXT NOT NULL, label TEXT NOT NULL, payload TEXT NOT NULL,
                status TEXT NOT NULL, worker TEXT, priority INTEGER NOT NULL,
                created REAL NOT NULL, updated REAL NOT NULL, progress TEXT NOT NULL DEFAULT '',
                error TEXT, result TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0)''')
            db.execute('CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,priority,created)')
            db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def decode(row):
        if row is None:
            return None
        value = dict(row)
        value['payload'] = json.loads(value['payload'])
        value['result'] = json.loads(value['result']) if value['result'] else None
        value['cancel_requested'] = bool(value['cancel_requested'])
        return value

    def add(self, kind, resource, label, payload, *, priority=0, identifier=None, prompt_id=None):
        identifier = str(uuid.UUID(identifier)) if identifier else str(uuid.uuid4())
        prompt_id = str(uuid.UUID(prompt_id)) if prompt_id else str(uuid.uuid4())
        encoded = json.dumps(payload, sort_keys=True, allow_nan=False)
        now = time.time()
        with self.connect() as db:
            previous = db.execute('SELECT * FROM jobs WHERE id=?', (identifier,)).fetchone()
            if previous:
                if (previous['kind'], previous['resource'], previous['payload']) != (kind, resource, encoded):
                    raise ValueError('This job ID already belongs to a different request.')
                return self.decode(previous)
            db.execute('INSERT INTO jobs(id,prompt_id,kind,resource,label,payload,status,priority,created,updated) VALUES(?,?,?,?,?,?,\'queued\',?,?,?)',
                       (identifier, prompt_id, kind, resource, label, encoded, priority, now, now))
        return self.get(identifier)

    def get(self, identifier):
        with self.connect() as db:
            return self.decode(db.execute('SELECT * FROM jobs WHERE id=?', (identifier,)).fetchone())

    def list(self, *, active=False, limit=100):
        with self.connect() as db:
            if active:
                rows = db.execute("SELECT * FROM jobs WHERE status IN ('queued','preparing','submitting','running','collecting') ORDER BY priority DESC,created")
            else:
                rows = db.execute('SELECT * FROM jobs ORDER BY created DESC LIMIT ?', (limit,))
            return [self.decode(row) for row in rows]

    def update(self, identifier, **fields):
        if set(fields) - {'status', 'worker', 'progress', 'error', 'result', 'cancel_requested'}:
            raise ValueError('Invalid job update')
        if 'result' in fields:
            fields['result'] = json.dumps(fields['result'], allow_nan=False)
        fields['updated'] = time.time()
        with self.connect() as db:
            db.execute('UPDATE jobs SET '+','.join(key+'=?' for key in fields)+' WHERE id=?', (*fields.values(), identifier))
        return self.get(identifier)

    def claim(self, identifier, worker):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            job = db.execute("SELECT * FROM jobs WHERE id=? AND status='queued' AND cancel_requested=0", (identifier,)).fetchone()
            if not job:
                return None
            if db.execute("SELECT 1 FROM jobs WHERE status IN ('preparing','submitting','running','collecting') AND (worker=? OR resource=?)", (worker, job['resource'])).fetchone():
                return None
            db.execute("UPDATE jobs SET status='preparing',worker=?,updated=? WHERE id=?", (worker, time.time(), identifier))
        return self.get(identifier)

    def cancel(self, identifier):
        job = self.get(identifier)
        if not job:
            raise ValueError('Unknown job')
        if job['status'] in TERMINAL:
            return job
        return self.update(identifier, cancel_requested=True,
                           **({'status': 'cancelled', 'progress': 'Cancelled before processing.'} if job['status'] == 'queued' else {}))

    def setting(self, key, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def save_setting(self, key, value):
        with self.connect() as db:
            db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, json.dumps(value, allow_nan=False)))
