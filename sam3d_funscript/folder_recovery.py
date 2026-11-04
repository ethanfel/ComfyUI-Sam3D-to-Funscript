"""Independent, transactional recovery copies of folder reviews and their queue."""
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import uuid
from contextlib import closing
from collections import OrderedDict
import threading

RECOVERY_ROOTS = {}
CONFIRMED = OrderedDict()
CONFIRMED_LOCK = threading.RLock()


def recovery_stamp(path):
    try:
        s=path.stat()
        return (s.st_ino,s.st_mtime_ns,s.st_ctime_ns,s.st_size)
    except FileNotFoundError:
        return None


def configure_recovery(output, directory):
    output = str(Path(output).absolute())
    RECOVERY_ROOTS[output] = Path(directory) / hashlib.sha256(output.encode()).hexdigest()[:24]


def recovery_directory(output):
    return RECOVERY_ROOTS.get(str(Path(output).absolute()), Path(output) / 'folder_recovery')


def validate(payload, folder):
    state = json.loads(payload)
    if not isinstance(state, dict) or state.get('folder') != folder or not isinstance(state.get('root'), str) or not isinstance(state.get('decisions'), dict):
        raise ValueError('Invalid folder record; its identity or review data is missing.')
    identity = ['h3', state['root']] if state.get('kind') == 'h3' else state['root']
    if hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:32] != folder:
        raise ValueError('The folder record belongs to a different video library.')
    queue = state.get('processing_queue')
    if queue is not None:
        if not isinstance(queue, dict) or not isinstance(queue.get('items'), list) or not isinstance(queue.get('stage'), str):
            raise ValueError('Invalid saved processing queue.')
        if any(not isinstance(row, dict) or any(not isinstance(row.get(key), str) for key in ('key', 'id', 'state')) for row in queue['items']):
            raise ValueError('Invalid saved processing queue entry.')
    return state


def remember(directory, folder, payload, *, validated=False):
    if not validated: validate(payload, folder)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    checksum = hashlib.sha256(payload).hexdigest()
    database=directory/'folders.sqlite3'
    key=(str(database.absolute()),folder)
    with CONFIRMED_LOCK:
        signature=recovery_stamp(database)
        if signature is not None and CONFIRMED.get(key)==(checksum,signature):
            CONFIRMED.move_to_end(key)
            return
    try:
        with closing(sqlite3.connect(directory / 'folders.sqlite3', timeout=30)) as connection, connection:
            connection.execute('PRAGMA synchronous=FULL')
            connection.execute('CREATE TABLE IF NOT EXISTS snapshots (folder TEXT PRIMARY KEY, checksum TEXT NOT NULL, payload BLOB NOT NULL, previous BLOB)')
            connection.execute('''INSERT INTO snapshots (folder,checksum,payload) VALUES (?,?,?)
                ON CONFLICT(folder) DO UPDATE SET previous=payload,payload=excluded.payload,checksum=excluded.checksum
                WHERE checksum<>excluded.checksum OR payload<>excluded.payload''', (folder, checksum, payload))
    except sqlite3.Error as error:
        raise OSError(f'Could not save the local folder/queue recovery copy in {directory}: {error}') from error
    with CONFIRMED_LOCK:
        CONFIRMED[key]=(checksum,recovery_stamp(database))
        CONFIRMED.move_to_end(key)
        while len(CONFIRMED)>128:CONFIRMED.popitem(last=False)


def saved(directory, folder):
    database = directory / 'folders.sqlite3'
    if not database.is_file(): return None
    try:
        with closing(sqlite3.connect(database.absolute().as_uri() + '?mode=ro', uri=True, timeout=30)) as connection:
            row = connection.execute('SELECT checksum,payload FROM snapshots WHERE folder=?', (folder,)).fetchone()
    except sqlite3.Error as error:
        raise OSError(f'Could not read the local folder/queue recovery copy in {directory}: {error}') from error
    if row is None: return None
    checksum, payload = row
    if hashlib.sha256(payload).hexdigest() != checksum:
        raise ValueError('The local folder recovery copy failed its integrity check. Its previous snapshot is kept for recovery.')
    validate(payload, folder)
    return payload


def replace_record(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_record(path, directory):
    folder = path.stem
    try:
        payload = path.read_bytes()
        state = validate(payload, folder)
    except (FileNotFoundError, ValueError, UnicodeError) as error:
        backup = saved(directory, folder)
        if backup is None:
            if isinstance(error, FileNotFoundError): return None
            raise ValueError('The saved folder record is damaged and has no local recovery copy. Existing drafts are kept.') from error
        if not path.parent.parent.is_dir():
            raise OSError('The output drive is unavailable. Reconnect it; the queue is protected in the local recovery copy.') from error
        if not isinstance(error, FileNotFoundError):
            damaged = directory / (folder + '.damaged-' + uuid.uuid4().hex + '.json')
            damaged.write_bytes(payload)
        replace_record(path, backup)
        logging.warning('Restored folder %s and its saved queue from %s', folder, directory)
        return validate(backup, folder)
    remember(directory, folder, payload, validated=True)
    return state


def write_record(path, directory, state):
    payload = json.dumps(state, allow_nan=False, separators=(',', ':')).encode()
    validate(payload, path.stem)
    replace_record(path, payload)
    # A write succeeds only after its independent local recovery copy commits.
    remember(directory, path.stem, payload, validated=True)
