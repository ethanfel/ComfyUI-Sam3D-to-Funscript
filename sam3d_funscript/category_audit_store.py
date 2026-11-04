"""Durable category reviews, separate from the large folder record."""
from contextlib import closing
import json
import sqlite3
import time

from .folder_recovery import recovery_directory
from .reference import digest


def reviewed_source(source):
    """Completion follows the video through category moves, not its annotations."""
    return {key:source[key] for key in ('size', 'mtime_ns')}


def clip_review_key(folder, clip):
    return digest([folder,clip])


def observation_key(source, tags, scores, timing):
    """Visual evidence stays valid across category edits and in-library moves."""
    stamp = {key:source[key] for key in ('size', 'mtime_ns')}
    votes = {tag:{k:v for k,v in scores[tag].items() if k in ('score','upVotes','downVotes','automated','needsReview')}
             for tag in sorted(set(tags)) if tag in scores}
    return digest([1, stamp, sorted(set(tags)), votes, timing])


class AuditStore:
    def __init__(self, root):
        self.path = recovery_directory(root) / 'category-review.sqlite3'

    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.path, timeout=30)
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT, key TEXT, payload TEXT NOT NULL, PRIMARY KEY(kind,key))')
        return db

    def get(self, kind, key, default=None):
        if not self.path.is_file(): return default
        with closing(sqlite3.connect(self.path.absolute().as_uri()+'?mode=ro', uri=True, timeout=30)) as db:
            row = db.execute('SELECT payload FROM records WHERE kind=? AND key=?', (kind,key)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, kind, key, value):
        with closing(self.connection()) as db, db:
            db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)',
                       (kind,key,json.dumps(value,ensure_ascii=False,allow_nan=False)))
        return value

    def get_many(self, kind, keys):
        keys = list(dict.fromkeys(keys))
        if not keys or not self.path.is_file(): return {}
        result = {}
        with closing(sqlite3.connect(self.path.absolute().as_uri()+'?mode=ro', uri=True, timeout=30)) as db:
            for start in range(0, len(keys), 400):
                batch = keys[start:start+400]
                rows = db.execute('SELECT key,payload FROM records WHERE kind=? AND key IN ('+
                                  ','.join('?' for _ in batch)+')', [kind, *batch])
                result.update((key,json.loads(payload)) for key,payload in rows)
        return result

    def mark_reviewed(self, folder, sources):
        if not sources: return
        with closing(self.connection()) as db, db:
            db.executemany('INSERT OR REPLACE INTO records VALUES (?,?,?)',
                [('clip_reviewed',clip_review_key(folder,clip),json.dumps(dict(source=reviewed_source(source),reviewed_at=time.time())))
                 for clip,source in sources.items()])

    def put_observation(self, folder, clip, source, tags, scores, timing, review):
        # Per-clip evidence outlives the displayed review job. Category choices
        # and proposed tag edits remain in the review, awaiting user approval.
        value = dict(source=reviewed_source(source),input_key=observation_key(source,tags,scores,timing),
            review={k:review[k] for k in ('clear','confidence','observation','supported_tags') if k in review})
        return self.put('clip_observation', clip_review_key(folder,clip), value)
