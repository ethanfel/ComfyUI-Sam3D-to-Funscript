"""Persistent clip selection with separate download and inference passes."""
import copy
from pathlib import Path
import re
import threading
import time
import uuid

from .folder_store import LOCK, ACTIVE, BATCH_RUNNING, REVIEW_LEASES, FolderStore
from .processing_store import PlanConflict

RUNTIME = uuid.uuid4().hex
IN_FLIGHT = {'downloading', 'processing'}
RETRYABLE = {'error', 'deferred', 'interrupted'}


class FolderQueue:
    def __init__(self, root):
        self.folders = FolderStore(root)

    def _state(self, folder):
        state = self.folders.read(folder)
        queue = state.setdefault('processing_queue', {'stage': 'idle', 'items': []})
        changed=False
        for item in queue['items']:
            aside = state.get('civitai_set_aside', {}).get(item['id'])
            if aside and item.get('clip') and aside.get('clip') != item['clip']:
                aside.update(clip=item['clip'], name=item['name']);changed=True
            decision=state.get('decisions',{}).get(item.get('clip'),{})
            managed=state.get('civitai',{}).get(item.get('clip'))
            if managed and managed['name']!=item['name']:
                item['name']=managed['name'];changed=True
            if decision.get('status')=='approved' and item['state']=='ready':
                item.update(state='approved',note='Approved video and funscripts saved.');changed=True
            if decision.get('status')=='ignored' and item['state'] not in IN_FLIGHT and item['state']!='skipped':
                item.update(state='skipped',note='Rejected or ignored during review.',error=None);changed=True
        if queue.get('runtime') != RUNTIME and queue['stage'] in ('queued', 'running'):
            queue.update(stage='interrupted', pause=False)
            for item in queue['items']:
                if item['state'] in IN_FLIGHT:
                    item.update(state='interrupted', error='ComfyUI stopped. Retry this clip to continue.')
            self.folders.write(state)
        elif changed:self.folders.write(state)
        return state, queue

    def read(self, folder):
        with LOCK:
            _, queue = self._state(folder)
            return copy.deepcopy(queue)

    def change(self, folder, action, body):
        from .civitai_library import CivitaiLibrary, video_id, category_name, SITES, ID_PATTERN
        with LOCK:
            state, queue = self._state(folder)
            items = queue['items']
            if action == 'add':
                rows = body.get('items')
                if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
                    raise ValueError('Select clips to add to the queue.')
                # Validate the entire selection before saving any additions.
                library = CivitaiLibrary(self.folders.root).catalogue(folder)
                additions = []
                for row in rows:
                    identifier = video_id(row.get('id', ''))
                    if identifier in state.get('civitai_set_aside', {}):
                        raise ValueError('Return set-aside clips to review before adding them to the queue.')
                    category = category_name(row['category']) if row.get('category') else ''
                    site = row.get('site', 'civitai.red')
                    if site not in SITES:raise ValueError('Invalid Civitai site.')
                    copies = library['items'].get(identifier, [])
                    clip = row.get('clip')
                    entry = next((e for e in copies if e['id'] == clip), None) if clip else (copies[0] if copies else None)
                    if clip and entry is None:raise PlanConflict('A selected local copy changed. Refresh the browser.')
                    if identifier in library['ignored'] or entry and entry['status'] == 'ignored':
                        raise ValueError('Restore ignored clips before adding them to the queue.')
                    if any(item['id'] == identifier for item in items + additions):continue
                    ready = bool(entry and entry['processed'])
                    additions.append(dict(key=uuid.uuid4().hex, id=identifier, clip=entry['id'] if entry else None,
                        name=entry['name'] if entry else str(row.get('name') or 'Civitai '+identifier)[:200],
                        category=category, site=site, state='approved' if entry and entry['status']=='approved' else 'ready' if ready else 'waiting', error=None,
                        note='Existing funscript or draft kept.' if ready else '', added_at=time.time()))
                # Catalogue recovery may update the folder state; preserve those changes.
                state, queue = self._state(folder)
                queue['items'].extend(additions)
                if queue['stage']=='complete' and any(item['state']=='waiting' for item in additions):queue['stage']='idle'
            elif action in ('set_aside', 'restore_review'):
                rows = body.get('items')
                if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
                    raise ValueError('Select clips to set aside or return to review.')
                saved = copy.deepcopy(state.get('civitai_set_aside', {}))
                for row in rows:
                    identifier = video_id(row.get('id', ''))
                    if action == 'restore_review':
                        restored = saved.pop(identifier, {})
                        managed = state.get('civitai', {}).get(restored.get('clip'))
                        if managed and managed.get('temporary'):
                            managed['category'] = restored['category']
                        continue
                    queued = next((item for item in items if item['id'] == identifier), {})
                    old = saved.get(identifier, {})
                    clip = row.get('clip') or queued.get('clip') or old.get('clip')
                    name = queued.get('name') or old.get('name') or 'Civitai ' + identifier
                    if clip:
                        entry, path = self.folders.entry(folder, clip)
                        match = ID_PATTERN.search(path.name)
                        if not match or match.group(1) != identifier:
                            raise ValueError('The selected copy belongs to a different Civitai video.')
                        name = entry['name']
                    category = row.get('category', queued.get('category', old.get('category', '')))
                    category = category_name(category) if category else ''
                    site = row.get('site', queued.get('site', old.get('site', 'civitai.red')))
                    if site not in SITES:raise ValueError('Invalid Civitai site.')
                    saved[identifier] = dict(id=identifier, clip=clip, name=name, category=category, site=site)
                state['civitai_set_aside'] = saved
                # An active clip finishes safely. Waiting clips cannot be picked
                # up between this decision and the worker's next iteration.
                if action == 'set_aside':
                    queue['items'] = [item for item in items if item['id'] not in saved or item['state'] in IN_FLIGHT]
            elif action == 'method':
                method = body.get('method')
                if method not in ('sam3d', 'cotracker'):
                    raise ValueError('Choose SAM3D or CoTracker processing.')
                queue['automatic_method'] = method
            elif action == 'include_drafts':
                recheck=body.get('recheck',False)
                if type(recheck) is not bool:raise ValueError('Recheck completed drafts must be a boolean.')
                if queue['stage'] in ('queued', 'running') or folder in BATCH_RUNNING:
                    raise PlanConflict('Pause the queue before including existing drafts.')
                if queue.get('automatic_method', 'sam3d') != 'cotracker':
                    raise ValueError('Choose CoTracker mode to add candidates to existing drafts.')
                library = CivitaiLibrary(self.folders.root).catalogue(folder)
                state, queue = self._state(folder)
                added = 0
                for identifier, copies in library['items'].items():
                    if identifier in library['ignored'] or identifier in state.get('civitai_set_aside', {}):continue
                    item = next((i for i in queue['items'] if i['id'] == identifier), None)
                    if item and (item['state'] not in ({'ready','waiting',*RETRYABLE} if recheck else {'ready','waiting'})
                            or item.get('task') == 'add_cotracker' and not recheck):continue
                    candidates = [e for e in copies if not item or not item.get('clip') or e['id'] == item['clip']]
                    for entry in candidates:
                        decision = state['decisions'].get(entry['id'], {})
                        if decision.get('status') in ('approved', 'ignored'):continue
                        if entry['status'] != 'pending' or entry['existing'] or not entry['draft']:continue
                        plan = self.folders.plans.read(entry['timeline'])
                        if not plan or plan.get('editor_only') or not plan.get('project_path'):continue
                        if not recheck and decision.get('cotracker_pass_source') == plan['info']['source_id']:continue
                        if not any(r.get('automatic', {}).get('suggest', True) and r.get('automatic') and
                                   r['enabled'] and not r['locked'] for r in plan['plan']['tracking']):continue
                        if item is None:
                            item = dict(key=uuid.uuid4().hex, id=identifier, added_at=time.time(),
                                category=entry['category'], site='civitai.red')
                            queue['items'].append(item)
                        item.update(clip=entry['id'], name=entry['name'], state='waiting', task='add_cotracker',
                            error=None, note='Recheck tracking and compare recovery candidates.' if recheck else 'Add CoTracker candidates · compare with existing draft.')
                        added += 1
                        break
                queue['drafts_added'] = added
                if added and queue['stage'] == 'complete':queue['stage'] = 'idle'
            elif action == 'pause':
                queue['pause'] = True
                if queue['stage'] != 'running':queue['stage'] = 'paused'
            elif action == 'clear_finished':
                queue['items'] = [item for item in items if item['state'] not in ('ready', 'approved', 'skipped')]
            elif action in ('remove', 'retry', 'first'):
                item = next((item for item in items if item['key'] == body.get('key')), None)
                if item is None:raise ValueError('This clip is no longer in the queue.')
                if item['state'] in IN_FLIGHT:raise PlanConflict('This clip is active. Pause after it finishes.')
                if action != 'remove' and item['id'] in state.get('civitai_set_aside', {}):
                    raise ValueError('Return set-aside clips to review before queuing them again.')
                if action == 'remove':items.remove(item)
                elif action == 'retry':
                    if item['state'] not in RETRYABLE:raise ValueError('Only failed or interrupted clips need retrying.')
                    item.update(state='waiting', error=None, note='')
                else:
                    if item['state'] != 'waiting':raise ValueError('Only waiting clips can move to the front.')
                    items.remove(item);items.insert(0, item)
            else:raise ValueError('Unknown queue action.')
            self.folders.write(state)
            return copy.deepcopy(queue)

    def start(self, folder, *, download_only=False):
        if type(download_only) is not bool:raise ValueError('Invalid queue download mode.')
        with LOCK:
            state, queue = self._state(folder)
            if folder in BATCH_RUNNING or queue['stage'] in ('queued', 'running'):
                raise PlanConflict('This folder already has a queued or running job.')
            if not any(item['state'] == 'waiting' for item in queue['items']):
                raise ValueError('Add clips or retry a failed clip before starting.')
            queue.update(stage='queued', runtime=RUNTIME, ticket=uuid.uuid4().hex, pause=False, error=None, download_only=download_only)
            state['batch']=self.report(queue)
            self.folders.write(state)
            return copy.deepcopy(queue)

    def start_downloads(self, folder):
        queue = self.start(folder, download_only=True)
        def work():
            try:self.run(folder, queue['ticket'], None)
            except Exception as error:
                with LOCK:
                    state, current = self._state(folder)
                    if current.get('ticket') == queue['ticket']:
                        current.update(stage='interrupted', error=str(error))
                        self.folders.write(state)
        try:threading.Thread(target=work, daemon=True, name='s3f-queue-downloads').start()
        except Exception as error:
            self.failed_start(folder, queue['ticket'], str(error));raise
        return queue

    def failed_start(self, folder, ticket, message):
        with LOCK:
            state, queue = self._state(folder)
            if queue.get('ticket') == ticket and queue['stage'] == 'queued':
                queue.update(stage='interrupted', error=message)
                self.folders.write(state)
            return copy.deepcopy(queue)

    def run(self, folder, ticket, process, interrupt=lambda: None, interrupt_errors=(), progress=lambda report: None):
        from .civitai_library import CivitaiLibrary
        if not isinstance(ticket, str) or not re.fullmatch(r'[a-f0-9]{32}', ticket):raise ValueError('Invalid queue run.')
        library = CivitaiLibrary(self.folders.root)
        with LOCK:
            state, queue = self._state(folder)
            if queue.get('ticket') != ticket:raise PlanConflict('This queue run was replaced. Refresh its status.')
            if queue['stage'] != 'queued':return self.report(queue)
            if folder in BATCH_RUNNING:raise PlanConflict('This folder is already processing.')
            download_only = queue.get('download_only', False)
            BATCH_RUNNING.add(folder);queue['stage'] = 'running';self.folders.write(state)
        current = None; downloaded = set()

        def update(**values):
            with LOCK:
                state, queue = self._state(folder)
                item = next(row for row in queue['items'] if row['key'] == current['key'])
                item.update(values);self.folders.write(state)
                report = self.report(queue)
            progress(report)

        try:
            while True:
                interrupt()
                with LOCK:
                    state, queue = self._state(folder)
                    current = None
                    for item in queue['items']:
                        if item['state'] != 'waiting' or item['key'] in downloaded:continue
                        if download_only and item.get('clip') and (Path(state['root'])/item['name']).is_file():
                            downloaded.add(item['key']);continue
                        current = item;break
                    if queue.get('pause') or current is None:
                        queue['stage'] = 'paused' if queue.get('pause') or download_only else 'complete'
                        self.folders.write(state);break
                    current = copy.deepcopy(current)
                    update(state='downloading' if download_only or not current['clip'] else 'processing')
                entry = None
                try:
                    if current['id'] in library.settings(folder)['ignored']:
                        update(state='skipped',note='Clip is ignored.');continue
                    if current['clip'] and not download_only:
                        entry, _ = self.folders.entry(folder, current['clip'])
                    else:
                        entry = library.download(folder, current['id'], current['category'], current['site'])['entry']
                    update(clip=entry['id'], name=entry['name'])
                    interrupt()
                    if download_only:
                        with LOCK:
                            state, _ = self._state(folder)
                            skipped = current['id'] in state.get('civitai_set_aside', {}) or state['decisions'].get(entry['id'], {}).get('status') == 'ignored'
                            update(state='skipped' if skipped else 'waiting', error=None, note='Set aside or ignored during download.' if skipped else 'Downloaded · waiting for processing.')
                        downloaded.add(current['key']);continue
                    with LOCK:
                        entry, _ = self.folders.entry(folder, entry['id'])
                        decision = self.folders.read(folder)['decisions'].get(entry['id'], {})
                        plan = self.folders.plans.read(entry['timeline']) if entry['draft'] else None
                        if entry['status'] == 'ignored' or decision.get('status') == 'ignored':
                            update(state='skipped', note='Clip is ignored.');continue
                        adding = current.get('task') == 'add_cotracker'
                        if entry['status'] == 'approved' or decision.get('status') == 'approved' or entry['existing']:
                            update(state='approved' if entry['status'] == 'approved' or decision.get('status') == 'approved' else 'ready', note='Existing funscript kept.');continue
                        if not adding and (entry['batch_result'] == 'ready' or plan and plan.get('project_path') and not plan.get('editor_only')):
                            update(state='ready', note='Existing funscript or draft kept.');continue
                        if adding and (not plan or plan.get('editor_only') or not plan.get('project_path')):
                            raise PlanConflict('The draft is no longer available. Remove it and queue the clip again.')
                        if any(key[0] == folder and lease[0] == entry['id'] and lease[1] > time.monotonic() for key, lease in REVIEW_LEASES.items()):
                            update(state='deferred', error='Open for review. Close this clip, then retry it.');continue
                        ACTIVE[entry['timeline']] = ACTIVE[entry['editor_session']] = threading.get_ident()
                    update(state='processing')
                    process({**entry, '_queue_task': 'add_cotracker'} if adding else entry)
                except BaseException as error:
                    if isinstance(error, interrupt_errors) or not isinstance(error, Exception):raise
                    update(state='error', error=str(error))
                    if entry and not download_only and current.get('task') != 'add_cotracker':
                        with LOCK:
                            state = self.folders.read(folder)
                            state['decisions'].setdefault(entry['id'], {}).update(batch_result='error', error=str(error))
                            self.folders.write(state)
                else:
                    with LOCK:
                        state = self.folders.read(folder)
                        state['decisions'].setdefault(entry['id'], {}).update(batch_result='ready', error=None)
                        if adding:
                            state['decisions'][entry['id']]['cotracker_pass_source'] = plan['info']['source_id']
                        self.folders.write(state)
                    update(state='ready', error=None, task=None, note='CoTracker comparison ready · original candidates kept.' if adding else 'Draft funscript ready for review.')
                finally:
                    if entry:
                        with LOCK:
                            for key in (entry['timeline'], entry['editor_session']):
                                if ACTIVE.get(key) == threading.get_ident():ACTIVE.pop(key, None)
        except BaseException:
            with LOCK:
                state, queue = self._state(folder)
                queue['stage'] = 'interrupted'
                for item in queue['items']:
                    if item['state'] in IN_FLIGHT:item.update(state='interrupted', error='Processing stopped. Retry this clip to continue.')
                self.folders.write(state)
            raise
        finally:
            with LOCK:BATCH_RUNNING.discard(folder)
            progress(self.report(self.read(folder)))
        return self.report(self.read(folder))

    @staticmethod
    def report(queue):
        items = queue['items'];active = next((item for item in items if item['state'] in IN_FLIGHT), None)
        return dict(stage=queue['stage'], queue=True, download_only=queue.get('download_only',False), total=len(items), current=active['name'] if active else None,
            current_id=active['clip'] if active else None, completed=[i['name'] for i in items if i['state'] in ('ready','approved')],
            failed=[dict(name=i['name'], error=i['error']) for i in items if i['state'] in ('error', 'interrupted')],
            skipped=[i['name'] for i in items if i['state'] == 'skipped'], deferred=[i['name'] for i in items if i['state'] == 'deferred'])
