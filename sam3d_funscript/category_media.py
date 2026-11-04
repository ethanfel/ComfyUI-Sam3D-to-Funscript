"""Persistent clip lengths for category rules; no frame decoding or GPU work."""
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3

from .folder_recovery import recovery_directory
from .foley import source_stamp


def probe_duration(path):
    import av
    try:
        with av.open(str(path)) as container:
            stream = next(iter(container.streams.video), None)
            if stream is None: return None
            seconds = float(stream.duration * stream.time_base) if stream.duration is not None else (container.duration or 0) / av.time_base
            return seconds if math.isfinite(seconds) and seconds > 0 else None
    except (av.FFmpegError, OSError, ValueError):
        return None


def clip_durations(root, folder, library, entries, transcripts):
    directory = recovery_directory(root)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = {}
    with closing(sqlite3.connect(directory / 'clip-media.sqlite3', timeout=30)) as connection, connection:
        connection.execute('CREATE TABLE IF NOT EXISTS durations (folder TEXT, clip TEXT, source TEXT, seconds REAL, PRIMARY KEY(folder,clip))')
        saved = {clip:(stamp, seconds) for clip,stamp,seconds in connection.execute('SELECT clip,source,seconds FROM durations WHERE folder=?', (folder,))}
        for entry in entries:
            clip = entry['id']; path = Path(library) / entry['name']; stamp = source_stamp(path)
            key = json.dumps(stamp, sort_keys=True); previous = saved.get(clip)
            if previous and previous[0] == key:
                result[clip] = previous[1]; continue
            timing = transcripts.get(clip, {})
            seconds = timing.get('duration_ms', 0) / 1000 if timing.get('source') == stamp else 0
            if not math.isfinite(seconds) or seconds <= 0: seconds = probe_duration(path)
            if source_stamp(path) != stamp: seconds = None
            result[clip] = seconds
            if seconds is not None:
                connection.execute('INSERT OR REPLACE INTO durations VALUES (?,?,?,?)', (folder, clip, key, seconds))
    return result
