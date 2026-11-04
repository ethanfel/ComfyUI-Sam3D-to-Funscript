"""Durable original transcripts shared by library sorting and Foley."""
from contextlib import closing, contextmanager
import copy
import json
from pathlib import Path
import sqlite3
import time

from .folder_recovery import recovery_directory
from .foley_speech import speech_key
from .speech_translation import translation_key


class SpeechStore:
    def __init__(self, root):
        self.root = Path(root)
        self.path = recovery_directory(root) / 'speech.sqlite3'

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path, timeout=30)) as connection, connection:
            connection.execute('PRAGMA synchronous=FULL')
            connection.execute('''CREATE TABLE IF NOT EXISTS transcripts (
                folder TEXT NOT NULL, clip TEXT NOT NULL, id TEXT NOT NULL,
                source TEXT NOT NULL, payload TEXT NOT NULL, updated REAL NOT NULL,
                PRIMARY KEY (folder,clip,id))''')
            connection.execute('CREATE INDEX IF NOT EXISTS speech_by_clip ON transcripts(folder,clip,updated DESC)')
            connection.execute('''CREATE TABLE IF NOT EXISTS translations (
                folder TEXT NOT NULL, clip TEXT NOT NULL, id TEXT NOT NULL,
                language TEXT NOT NULL, payload TEXT NOT NULL, updated REAL NOT NULL,
                PRIMARY KEY (folder,clip,id))''')
            yield connection

    def put(self, folder, clip, result, *, replace=True):
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False)
        source = json.dumps(result['source'], sort_keys=True)
        if not isinstance(result.get('words'), list) or not isinstance(result.get('lines'), list):
            raise ValueError('Speech extraction did not return word timings.')
        with self.connection() as connection:
            connection.execute(('INSERT OR REPLACE' if replace else 'INSERT OR IGNORE') +
                ' INTO transcripts(folder,clip,id,source,payload,updated) VALUES (?,?,?,?,?,?)',
                (folder, clip, result['id'], source, payload, time.time()))
        return copy.deepcopy(result)

    def latest(self, folder, clip, stamp=None):
        with self.connection() as connection:
            query = 'SELECT payload FROM transcripts WHERE folder=? AND clip=?'
            args = [folder, clip]
            if stamp is not None:
                query += ' AND source=?'; args.append(json.dumps(stamp, sort_keys=True))
            row = connection.execute(query+' ORDER BY updated DESC LIMIT 1', args).fetchone()
        return json.loads(row[0]) if row else None

    def catalogue(self, folder):
        with self.connection() as connection:
            rows = connection.execute('SELECT clip,payload FROM transcripts WHERE folder=? ORDER BY updated DESC', (folder,)).fetchall()
        results = {}
        for clip, payload in rows:
            if clip not in results: results[clip] = json.loads(payload)
        return results

    def translations(self, folder, timings, language):
        wanted={clip:translation_key(timing,language) for clip,timing in timings.items() if timing.get('words')}
        with self.connection() as connection:
            rows=connection.execute('SELECT clip,id,payload FROM translations WHERE folder=? AND language=?',(folder,language)).fetchall()
        return {clip:json.loads(payload) for clip,key,payload in rows if wanted.get(clip)==key}

    def put_translation(self, folder, clip, timing, result):
        if result.get('id')!=translation_key(timing,result['language']) or result.get('source')!=timing['source']:
            raise ValueError('The translation does not belong to this transcript.')
        payload=json.dumps(result,ensure_ascii=False,allow_nan=False)
        with self.connection() as connection:
            connection.execute('INSERT OR REPLACE INTO translations(folder,clip,id,language,payload,updated) VALUES (?,?,?,?,?,?)',
                               (folder,clip,result['id'],result['language'],payload,time.time()))
        return copy.deepcopy(result)

    def translation(self, folder, clip, timing, language):
        with self.connection() as connection:
            row=connection.execute('SELECT payload FROM translations WHERE folder=? AND clip=? AND id=?',
                                   (folder,clip,translation_key(timing,language))).fetchone()
        return json.loads(row[0]) if row else None

    def get(self, folder, clip, stamp, options, legacy=None):
        key = speech_key(stamp, options)
        with self.connection() as connection:
            row = connection.execute('SELECT payload FROM transcripts WHERE folder=? AND clip=? AND id=?', (folder, clip, key)).fetchone()
        if row: return json.loads(row[0])
        if legacy and legacy.get('id') == key and legacy.get('source') == stamp:
            return self.put(folder, clip, legacy, replace=False)
        path = self.root / 'foley' / folder / clip / 'cache' / ('speech-'+key+'.json')
        if path.is_file():
            result = json.loads(path.read_text())
            if result.get('id') == key and result.get('source') == stamp:
                return self.put(folder, clip, result, replace=False)
        return None

    def extract(self, folder, clip, source, job, check, progress, *, transcriber=None, models=None, prepared=None):
        from .foley import source_stamp
        from .foley_speech import transcribe
        stamp = source_stamp(source)
        check()
        if job.get('source',stamp)!=stamp:
            raise ValueError('The video changed after this speech request was queued.')
        saved = self.get(folder, clip, stamp, job['settings'], job.get('speech_timing')) if transcriber is None else None
        if saved is not None:
            progress('Reusing saved original word timings from the local database.')
            return saved
        cache = self.root / 'foley' / folder / clip / 'cache'
        result = (transcriber(source, cache, job, check, progress) if transcriber else
                  transcribe(source, cache, job, check, progress, models=models, prepared=prepared))
        check()
        if source_stamp(source) != stamp or result.get('source') != stamp:
            raise ValueError('The video changed during speech extraction; the result was not saved.')
        return self.put(folder, clip, result)
