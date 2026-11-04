"""Isolated worker state; changed fields are collected without replacing newer edits."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from contextlib import ExitStack, closing

from .plugin import module

MISSING = object()


def merge(base, current, incoming, path='', conflicts=None):
    conflicts = [] if conflicts is None else conflicts
    if incoming == base or current == incoming:
        return current
    if current == base:
        return incoming
    if all(isinstance(v, list) for v in (base, current, incoming)):
        for identity in ('id', 'clip'):
            if all(all(isinstance(item, dict) and identity in item for item in values) and len({item[identity] for item in values}) == len(values) for values in (base, current, incoming)):
                maps = [{item[identity]:item for item in values} for values in (base, current, incoming)]
                combined = merge(*maps, path, conflicts)
                order = list(dict.fromkeys([item[identity] for item in current+incoming]))
                return [combined[key] for key in order if key in combined]
    if all(isinstance(v, dict) for v in (base, current, incoming)):
        result = {}
        for key in base.keys() | current.keys() | incoming.keys():
            value = merge(base.get(key, MISSING), current.get(key, MISSING), incoming.get(key, MISSING), path+'/'+str(key), conflicts)
            if value is not MISSING:
                result[key] = value
        return result
    conflicts.append(path)
    return current


def remap(value, old, new):
    if isinstance(value, dict):
        return {key: remap(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [remap(item, old, new) for item in value]
    if isinstance(value, str) and (value == old or value.startswith(old+'/')):
        return new+value[len(old):]
    return value


def fingerprint(path):
    if not path.is_file():
        return None
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def backup_db(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.absolute().as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


class Snapshots:
    def __init__(self, root, tasks):
        self.root, self.tasks = Path(root), Path(tasks)
        self.folders = module('sam3d_funscript.folder_store').FolderStore(self.root)

    def locks(self):
        stack = ExitStack()
        for name in ('folder_store', 'processing_store', 'editor'):
            stack.enter_context(module('sam3d_funscript.'+name).LOCK)
        return stack

    def prepare(self, job, info):
        directory = self.tasks/job['id']
        if (directory/'receipt.json').is_file():
            raise ValueError('This task already has a result; it must not execute twice.')
        if directory.exists():
            shutil.rmtree(directory)
        target = directory/'data'
        baseline = directory/'baseline'
        target.mkdir(parents=True)
        baseline.mkdir()
        payload = copy.deepcopy(job['payload'])
        manifest = {}
        with self.locks():
            paths = []
            if job['kind'] != 'diagnostic':
                folder = payload['folder']
                state = self.folders.read(folder)
                paths.append(Path('folders')/(folder+'.json'))
                # Global profiles, tag metadata and settings are small compared
                # with media. Existing generated audio is copied only for its clip.
                for name in ('foley/profiles.json', 'civitai'):
                    paths.append(Path(name))
                clip = payload.get('clip')
                if job['kind'] == 'timeline':
                    entry = self.folders.open(folder, clip)
                    timeline = self.folders.plans.read(entry['timeline'])
                    payload.update(entry=entry, source=str(self.folders.entry(folder, clip)[1]), session=entry['timeline'])
                    submitted = payload.setdefault('submitted', {})
                    if 'revision' in submitted and submitted['revision'] != timeline['revision']:
                        raise ValueError('The timeline changed after this job was queued. Queue the current plan again.')
                    submitted.setdefault('revision', timeline['revision'])
                    payload['editor_session'] = entry['editor_session']
                    paths += [Path('processing')/entry['timeline'], Path('editor_sessions')/(entry['editor_session']+'.json')]
                paths.append(Path('foley')/folder/(clip or ''))
                if clip and job['kind'] == 'graph':
                    paths += [Path('variants')/folder/clip, Path('foley')/'voice-library']
                # The saved Foley settings live on the folder record. Workers
                # retain their own localhost fallback, not the Docker app's.
                recovery = module('sam3d_funscript.folder_recovery').recovery_directory(self.root)
                for db in recovery.glob('*.sqlite3'):
                    if db.name == 'folders.sqlite3':
                        continue
                    backup_db(db, target/'folder_recovery'/db.name)
                    shutil.copy2(target/'folder_recovery'/db.name, baseline/('db-'+db.name))
            for relative in paths:
                source = self.root/relative
                if not source.exists():
                    continue
                files = [source] if source.is_file() else source.rglob('*')
                for path in files:
                    if not path.is_file() or path.is_symlink() or path.suffix in ('.tmp', '.lock'):
                        continue
                    rel = path.relative_to(self.root)
                    if rel.parts[0] == 'foley' and not payload.get('clip') and path.suffix != '.json':
                        continue
                    if str(rel) in manifest:
                        continue
                    dest = target/rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if path.suffix == '.json':
                        value = json.loads(path.read_text())
                        (baseline/(hashlib.sha256(str(rel).encode()).hexdigest()+'.json')).write_text(json.dumps(value))
                        dest.write_text(json.dumps(remap(value, str(self.root), str(target))))
                    else:
                        shutil.copy2(path, dest)
                    manifest[str(rel)] = fingerprint(path)
            (directory/'manifest.json').write_text(json.dumps(manifest))
            (directory/'request.json').write_text(json.dumps({'protocol': 1, 'task_id': job['id'], 'kind': job['kind'], 'payload': payload}))

    def collect_db(self, path, base, conflicts):
        recovery = module('sam3d_funscript.folder_recovery').recovery_directory(self.root)
        target = recovery/path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            backup_db(path, target)
            return
        with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(base)) as old, closing(sqlite3.connect(target, timeout=30)) as dst, dst:
            for table, sql in src.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                # These databases are created by this app, not by model output.
                quoted = '"'+table.replace('"','""')+'"'
                if not dst.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?', (table,)).fetchone():
                    dst.execute(sql)
                columns = src.execute('PRAGMA table_info('+quoted+')').fetchall()
                keys = [i for i, col in enumerate(columns) if col[5]]
                if not keys:
                    conflicts.append('database '+path.name+'/'+table+' has no stable key')
                    continue
                key = lambda row: tuple(row[i] for i in keys)
                before = {key(row): row for row in old.execute('SELECT * FROM '+quoted)} if old.execute('SELECT 1 FROM sqlite_master WHERE name=?',(table,)).fetchone() else {}
                current = {key(row): row for row in dst.execute('SELECT * FROM '+quoted)}
                for row in src.execute('SELECT * FROM '+quoted):
                    identity = key(row)
                    if before.get(identity) == row or current.get(identity) == row:
                        continue
                    if current.get(identity) != before.get(identity):
                        column_names = [column[1] for column in columns]
                        if identity in before and identity in current and 'payload' in column_names:
                            index = column_names.index('payload')
                            try:
                                merged = merge(json.loads(before[identity][index]), json.loads(current[identity][index]), json.loads(row[index]), 'database '+path.name+'/'+table+'/'+str(identity), conflicts)
                            except (ValueError, TypeError):
                                conflicts.append('database '+path.name+'/'+table+'/'+str(identity)); continue
                            updated = list(current[identity]); updated[index] = json.dumps(merged, allow_nan=False)
                            row = tuple(updated)
                        else:
                            conflicts.append('database '+path.name+'/'+table+'/'+str(identity)); continue
                    dst.execute('INSERT OR REPLACE INTO '+quoted+' VALUES ('+','.join('?' for _ in row)+')', row)

    def progress(self, job):
        if job['kind'] != 'graph':
            return None
        directory = self.tasks/job['id']
        source, baseline = directory/'data', directory/'baseline'
        conflicts = []
        folder = job['payload']['folder']
        with self.locks():
            # Review and speech records are keyed independently. Snapshot each
            # database with SQLite's backup API before reading a live writer.
            for path in (source/'folder_recovery').glob('*.sqlite3'):
                if path.name == 'folders.sqlite3':
                    continue
                stable = directory/('progress-'+path.name)
                backup_db(path, stable)
                # collect_db uses the file name to choose its target.
                progress_dir = directory/'progress'
                progress_dir.mkdir(exist_ok=True)
                snapshot = progress_dir/path.name
                stable.replace(snapshot)
                self.collect_db(snapshot, baseline/('db-'+path.name), conflicts)
                backup_db(snapshot, baseline/('db-'+path.name))
            relative = 'folders/'+folder+'.json'
            path = source/relative
            if path.is_file():
                incoming = json.loads(path.read_text())
                baseline_path = baseline/(hashlib.sha256(relative.encode()).hexdigest()+'.json')
                before = json.loads(baseline_path.read_text())
                current = self.folders.read(folder)
                # Only job status is streamed; generated files and selections
                # are collected after the worker has closed them.
                updates = {}
                for key in ('speech_batch',):
                    if key in incoming:
                        current[key] = merge(before.get(key, MISSING), current.get(key, MISSING), incoming[key], key, conflicts)
                        before[key] = incoming[key]
                        updates[key] = current[key]
                clip = job['payload'].get('clip')
                if clip:
                    for group in ('foley', 'variants'):
                        previous_job = before.get(group, {}).get('clips', {}).get(clip, {}).get('job', MISSING)
                        incoming_job = incoming.get(group, {}).get('clips', {}).get(clip, {}).get('job', MISSING)
                        if incoming_job is MISSING:
                            continue
                        record = current.setdefault(group, {}).setdefault('clips', {}).setdefault(clip, {})
                        record['job'] = merge(previous_job, record.get('job', MISSING), incoming_job, group+'/job', conflicts)
                        before.setdefault(group, {}).setdefault('clips', {}).setdefault(clip, {})['job'] = incoming_job
                        updates[group] = record['job']
                if updates:
                    self.folders.write(current)
                    baseline_path.write_text(json.dumps(before))
            audit = module('sam3d_funscript.category_audit_store').AuditStore(self.root).get('job', folder, {})
            if audit.get('prompt_id') == job['prompt_id']:
                return audit.get('progress')
            speech = self.folders.read(folder).get('speech_batch', {})
            if speech.get('prompt_id') == job['prompt_id']:
                return speech.get('progress')
        return None

    def collect(self, job, receipt):
        directory = self.tasks/job['id']
        source, baseline = directory/'data', directory/'baseline'
        manifest = json.loads((directory/'manifest.json').read_text())
        conflicts, count = [], 0
        processing_error = receipt.get('error')
        with self.locks():
            for path in source.rglob('*'):
                if not path.is_file() or path.is_symlink() or path.name.endswith(('-wal','-shm','.tmp')):
                    continue
                relative = path.relative_to(source)
                if relative.parts[0] == 'folder_recovery':
                    if path.suffix == '.sqlite3' and path.name != 'folders.sqlite3':
                        self.collect_db(path, baseline/('db-'+path.name), conflicts)
                    continue
                dest = self.root/relative
                original_hash = manifest.get(str(relative))
                if path.suffix == '.json':
                    incoming = remap(json.loads(path.read_text()), str(source), str(self.root))
                    base_path = baseline/(hashlib.sha256(str(relative).encode()).hexdigest()+'.json')
                    before = json.loads(base_path.read_text()) if base_path.exists() else MISSING
                    current = json.loads(dest.read_text()) if dest.exists() else MISSING
                    if incoming == before or incoming == current:
                        continue
                    # Edited Main is deliberately preserved; new detections
                    # still enter the candidate pool for comparison.
                    if relative.parts[0] == 'processing' and path.name == 'timeline.json' and current is not MISSING and before is not MISSING and current.get('revision') != before.get('revision'):
                        value = current
                        conflicts.append(str(relative)+': newer timeline edits kept')
                    elif relative.parts[0] == 'editor_sessions' and current is not MISSING and before is not MISSING and current != before:
                        editor = module('sam3d_funscript.editor')
                        incoming = {**current, 'revision': current['revision']+1,
                            'project': editor.merge_projects(current['project'], incoming['project'], preserve_main=True)}
                        value = incoming
                    else:
                        value = merge(before, current, incoming, str(relative), conflicts)
                    if value is not MISSING:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        module('sam3d_funscript.reference').atomic_json(dest, value)
                        count += 1
                elif fingerprint(path) != original_hash:
                    current_hash = fingerprint(dest)
                    if current_hash not in (None, original_hash, fingerprint(path)):
                        conflicts.append(str(relative)); continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    temp = dest.with_name(dest.name+'.workspace-tmp')
                    shutil.copy2(path, temp); temp.replace(dest); count += 1
            if job['payload'].get('folder'):
                folder = job['payload']['folder']
                # Refresh the independent recovery copy after importing fields.
                self.folders.write(self.folders.read(folder))
                if job['kind'] == 'timeline' and job['payload'].get('clip') and job['payload'].get('operation') in ('automatic', 'all', 'selected', 'unfinished', 'extract_anchors'):
                    clip = job['payload']['clip']
                    entry, _ = self.folders.entry(folder, clip)
                    saved = self.folders.editors.read(entry['editor_session'])
                    timeline = self.folders.plans.read(entry['timeline']) or {}
                    failures = [row.get('error', 'Tracking failed') for row in (timeline.get('report') or {}).get('jobs', []) if row.get('state') == 'error']
                    if failures or timeline.get('editor_only') or not timeline.get('project_path'):
                        processing_error = processing_error or '; '.join(failures[:3]) or 'No motion was generated. Review this clip manually.'
                    if saved:
                        self.folders.save_version(folder, clip, 'Worker result · '+job['worker'], project=saved['project'])
                        self.folders.record_auto_quality(folder, clip, saved['project'])
                        state = self.folders.read(folder)
                        state['decisions'].setdefault(clip, {}).update(batch_result='error' if conflicts or processing_error else 'ready', error=processing_error or ('Newer timeline edits were kept.' if conflicts else None))
                        for item in state.get('processing_queue', {}).get('items', []):
                            if item.get('clip') == clip and item['state'] == 'waiting':
                                item.update(state='error' if conflicts or processing_error else 'ready', error=processing_error or ('Review the preserved worker result.' if conflicts else None))
                        self.folders.write(state)
        return {'ui': remap(receipt.get('ui', {}), str(source), str(self.root)), 'files': count, 'conflicts': conflicts,
                'worker_result': receipt.get('result'), 'error': processing_error}
