"""Prepare review data ahead of navigation without claiming a clip for editing."""
import copy
import hashlib
import json
import time
from collections import OrderedDict

from .plugin import module


def stamp(path):
    try:
        stat = path.stat()
        return (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    except FileNotFoundError:
        return None


def etag(path):
    value = stamp(path)
    return f'"{value[1]:x}-{value[3]:x}"' if value else None


class Review:
    def __init__(self, host):
        self.host, self.folders = host, host.folders
        self.prepared = OrderedDict()

    def tags(self, entry):
        return {'motion': etag(self.folders.editors.path(entry['editor_session'])),
                'timeline': etag(self.folders.plans.directory(entry['timeline'])/'timeline.json')}

    def decorate(self, folder, entry):
        return self.host.decorate_listing({'folder': folder, 'entries': [entry]})['entries'][0]

    def details_key(self, folder, clip, entry, tags):
        state = self.folders.read(folder)
        audio = state.get('foley', {})
        versions = sorted((p.name, stamp(p)) for p in self.folders.version_directory(folder, clip).glob('*.json'))
        recovery = module('sam3d_funscript.folder_recovery').recovery_directory(self.folders.root)
        value = [tags, versions, entry.get('name'), entry.get('category_paths'), audio.get('settings'),
                 audio.get('last_used'), audio.get('clips', {}).get(clip),
                 stamp(self.folders.root/'foley'/'profiles.json'), stamp(recovery/'speech.sqlite3'),
                 stamp(recovery/'speech.sqlite3-wal')]
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def open(self, folder, clip, client=None, *, prefetch=False):
        with self.host.snapshots.locks():
            entry, path = self.folders.entry(folder, clip)
            entry = self.decorate(folder, entry)
            if prefetch and (entry.get('processing') or entry.get('queue_state') in ('waiting', 'processing', 'downloading')):
                raise ValueError('This clip is queued or processing; it will be prepared after its result is ready.')
            key = (folder, clip)
            cached = self.prepared.get(key)
            tags, source = self.tags(entry), stamp(path)
            reusable = cached and cached['source'] == source and cached['tags'] == tags and all(tags.values())
            if not reusable:
                entry = self.decorate(folder, self.folders.open(folder, clip))
                tags = self.tags(entry)
            else:
                entry['script_versions'] = self.folders.script_versions(path)
            if client and not prefetch:
                self.folders.hold_review(folder, clip, client)
            details_key = self.details_key(folder, clip, entry, tags)
            if cached and cached['details_key'] == details_key:
                details = cached['details']
            else:
                details = {'issues': self.folders.issues(folder, clip), 'versions': self.folders.versions(folder, clip)}
                if not entry.get('h3'):
                    details['foley'] = module('sam3d_funscript.foley').FoleyStore(self.folders.root).read(folder, clip)
            self.prepared[key] = {'source': source, 'tags': tags, 'details_key': details_key, 'details': details}
            self.prepared.move_to_end(key)
            while len(self.prepared) > 16:
                self.prepared.popitem(last=False)
            return {**entry, 'snapshot_tags': tags, 'review_bundle': copy.deepcopy(details)}

    def approve(self, folder, body):
        start = time.perf_counter()
        clip = body['clip']
        entry = self.decorate(folder, self.folders.entry(folder, clip)[0])
        if entry.get('processing'):
            raise ValueError('Wait for this clip to finish processing before approving it.')
        if entry.get('civitai_temporary'):
            library = module('sam3d_funscript.civitai_library').CivitaiLibrary(self.folders.root)
            review = module('sam3d_funscript.civitai_review').CivitaiReview(library)
            result = review.approve(folder, clip, body.get('category', ''), body['revision'],
                                   body.get('replace', False), body.get('expected'), compact=True)
        else:
            result = self.folders.approve(folder, clip, body['revision'], body.get('replace', False), body.get('expected'), compact=True)
        saved = time.perf_counter()
        if body.get('advance_to'):
            try:
                result['opened'] = self.open(folder, body['advance_to'], body.get('client'))
            except (ValueError, OSError, KeyError) as error:
                # Approval succeeded. Never report it as failed or repeat export
                # merely because the next clip moved or became unavailable.
                result['advance_error'] = str(error)
        result['timings'] = {'save_ms': round((saved-start)*1000, 1),
                             'next_ms': round((time.perf_counter()-saved)*1000, 1)}
        return result
