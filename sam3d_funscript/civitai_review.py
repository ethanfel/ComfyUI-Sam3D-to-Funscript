"""Keep staged clips until review, then publish the approved video and scripts."""
from pathlib import Path
import copy
import json
import os
import shutil
import time
import uuid

from .folder_store import LOCK, editing_session
from .processing_store import LOCK as PLAN_LOCK, PlanConflict
from .editor import LOCK as EDITOR_LOCK
from .reference import atomic_json, source_info
from .video import fingerprint
from .folder_recovery import remember, recovery_directory
from .timeline import GEOMETRY

STAGING = '.s3f-civitai-review'
NUMERIC_ARRAYS = {*GEOMETRY, 'valid', 'raw', 'processed', 'orientation_hints', 'anchor_indices', 'actions'}


def replace_source(value, old, new, old_id, new_id):
    if isinstance(value,dict):
        # Typed pose arrays and curve actions cannot contain source paths.
        return {k:v if k in NUMERIC_ARRAYS and isinstance(v,list) else replace_source(v,old,new,old_id,new_id) for k,v in value.items()}
    if isinstance(value,list):return [replace_source(v,old,new,old_id,new_id) for v in value]
    if isinstance(value,str):
        if value==old:return new
        if old_id and value==old_id:return new_id
    return value


class CivitaiReview:
    def __init__(self, library):
        self.library=library;self.folders=library.folders

    def journal_path(self,folder):
        self.folders.path(folder)
        return self.library.root/'civitai'/(folder+'-move.json')

    def recover(self,folder):
        """Finish a committed move, or roll back one interrupted before commit."""
        path=self.journal_path(folder)
        with LOCK,PLAN_LOCK,EDITOR_LOCK:
            if not path.is_file():return
            journal=json.loads(path.read_text())
            if journal['committed']:
                for name in journal['old_files']:Path(name).unlink(missing_ok=True)
            else:
                for name in journal['new_files']:Path(name).unlink(missing_ok=True)
                # Older journals embedded every project. New transfers copy the
                # original bytes once and keep only filenames in the journal.
                for name,value in journal.get('states', {}).items():atomic_json(Path(name),value)
                for name,backup in journal.get('state_backups', {}).items():
                    target = Path(name)
                    temporary = target.with_name('.' + target.name + '.' + uuid.uuid4().hex + '.tmp')
                    try:
                        shutil.copyfile(backup, temporary)
                        os.replace(temporary, target)
                    finally:
                        temporary.unlink(missing_ok=True)
                # A rolled-back move must also roll back the independent copy.
                remember(recovery_directory(self.folders.root), folder, self.folders.path(folder).read_bytes())
            # Remove the recovery record before its backups: interrupted cleanup
            # can leave unused backup files, but never an unusable live journal.
            path.unlink()
            for backup in journal.get('state_backups', {}).values():Path(backup).unlink(missing_ok=True)

    def approve(self,folder,clip,category,revision,replace=False,expected=None,*,compact=False):
        from .civitai_library import category_name
        with LOCK,PLAN_LOCK,EDITOR_LOCK:
            self.recover(folder)
            entry,video=self.folders.entry(folder,clip)
            if not entry.get('civitai_temporary'):
                return self.folders.approve(folder,clip,revision,replace,expected,compact=compact)
            category=category_name(category)
            state=self.folders.read(folder);root=Path(state['root']).resolve();destination=root/category
            if not destination.resolve().is_relative_to(root):raise ValueError('The category points outside the library.')
            destination.mkdir(parents=True,exist_ok=True)
            target=destination/video.name
            # Check every destination before exporting the staging copy.
            from .core import SUFFIXES
            targets=[target,*[target.with_name(target.stem+s+'.funscript') for s in SUFFIXES.values()]]
            if any(p.exists() or p.is_symlink() for p in targets):raise PlanConflict('This category already has a matching video or script. Choose another category.')
            result=self.folders.approve(folder,clip,revision,replace,expected,compact=True)
            result.update(self._relocate(folder,entry,video,target,category,list(map(Path,result['files'])),approved=True,compact=compact))
            return result

    def _relocate(self,folder,entry,video,target,category,scripts,*,approved=False,compact=False):
        """Caller holds the stores' locks; move bytes without changing review decisions."""
        state=self.folders.read(folder);root=Path(state['root']).resolve()
        clip=entry['id'];destination=target.parent
        editor=self.folders.editors.read(entry['editor_session']);plan=self.folders.plans.read(entry['timeline'])
        old_files=[video,*scripts];new_files=[destination/p.name for p in old_files]
        state_paths={self.folders.path(folder):state}
        if editor:state_paths[self.folders.editors.path(entry['editor_session'])]=editor
        if plan:
            state_paths[self.folders.plans.directory(entry['timeline'])/'timeline.json']=plan
            if plan.get('project_path') and Path(plan['project_path']).is_file():
                project_path=Path(plan['project_path'])
                state_paths[project_path]=json.loads(project_path.read_text())
                # Playback reads these small manifests, not project.json.
                # They must move with the draft or approval leaves a dead URL.
                for name in ('source.json','original-source.json','reference-preview.json'):
                    manifest=project_path.with_name(name)
                    if manifest.is_file():state_paths[manifest]=json.loads(manifest.read_text())
        journal={'committed':False,'old_files':list(map(str,old_files)),'new_files':[], 'state_backups':{}}
        path=self.journal_path(folder);path.parent.mkdir(parents=True,exist_ok=True)
        token=uuid.uuid4().hex
        try:
            for index,filename in enumerate(state_paths):
                backup=path.with_name(f'{path.stem}-{token}-{index}.backup')
                journal['state_backups'][str(filename)]=str(backup)
                shutil.copyfile(filename,backup)
            atomic_json(path,journal)
        except BaseException:
            for backup in journal['state_backups'].values():Path(backup).unlink(missing_ok=True)
            raise
        try:
            for source,dest in zip(old_files,new_files):
                # The journal removes the old name only after commit. Approval
                # and category moves can both avoid copying unchanged bytes.
                try:os.link(source,dest)
                except FileExistsError:raise
                except OSError:pass
                else:
                    journal['new_files'].append(str(dest));atomic_json(path,journal)
                    continue
                # Exclusive creation also works when an Unraid share spans disks.
                with source.open('rb') as inp,dest.open('xb') as out:
                    journal['new_files'].append(str(dest));atomic_json(path,journal)
                    shutil.copyfileobj(inp,out,1024*1024);out.flush();os.fsync(out.fileno())
                shutil.copystat(source,dest)
            info=source_info(target)
            old_id=(plan or {}).get('info',{}).get('source_id')
            for filename,value in state_paths.items():
                if filename==self.folders.path(folder):continue
                updated=replace_source(value,str(video),str(target),old_id,info['source_id'])
                if filename==self.folders.editors.path(entry['editor_session']):updated['revision']+=1
                if plan and filename==self.folders.plans.directory(entry['timeline'])/'timeline.json':
                    updated['info']=info;updated['revision']+=1
                atomic_json(filename,updated)
            from .civitai_library import ID_PATTERN
            updated=copy.deepcopy(state)
            managed=updated.setdefault('civitai',{}).setdefault(clip,{'id':ID_PATTERN.search(video.name).group(1),'state':'local'})
            managed.update(name=target.relative_to(root).as_posix(),source=fingerprint(target),temporary=False,category=category)
            if approved:managed['state']='approved'
            self._category_records(updated,managed['id'],clip,category,managed['name'])
            self.folders.write(updated)
            journal['committed']=True;atomic_json(path,journal)
        except Exception:
            self.recover(folder)
            raise
        self.recover(folder)
        try:video.parent.rmdir()
        except OSError:pass
        return dict(files=list(map(str,new_files[1:])),listing=self.folders.clip_listing(folder,clip) if compact else self.folders.scan(folder),
                    script_versions=self.folders.script_versions(target),relocated=True)

    @staticmethod
    def _category_records(state,identifier,clip,category,name=None):
        records=[*state.get('processing_queue',{}).get('items',[]),
                 *state.get('civitai_set_aside',{}).values()]
        for row in records:
            if row.get('id')==identifier and (not row.get('clip') or row['clip']==clip):
                row['category']=category
                if name:row.update(clip=clip,name=name)

    def categorize(self,folder,identifier,clip,category,client=None):
        """Set a queued destination, or move exactly one local copy with its scripts."""
        from .civitai_library import category_name, video_id, ID_PATTERN, DOWNLOAD_LOCK, DOWNLOADS
        from .folder_store import REVIEW_LEASES
        from .core import SUFFIXES
        identifier=video_id(identifier);category=category_name(category)
        with LOCK,PLAN_LOCK,EDITOR_LOCK:
            self.recover(folder)
            state=self.folders.read(folder)
            if state.get('kind')=='h3':raise ValueError('H3 takes stay inside their project.')
            queued=next((row for row in state.get('processing_queue',{}).get('items',[])
                         if row['id']==identifier and (not clip or not row.get('clip') or row['clip']==clip)),None)
            if queued and queued['state'] in ('downloading','processing'):
                raise PlanConflict('This clip is processing or downloading. Apply its category after it finishes.')
            with DOWNLOAD_LOCK:
                if DOWNLOADS.get((folder,identifier),{}).get('state')=='downloading':
                    raise PlanConflict('This clip is downloading. Apply its category after it finishes.')
            if not clip:
                if not queued:raise PlanConflict('Add this clip to the queue or download it before applying a category.')
                if queued.get('clip'):raise PlanConflict('This clip finished downloading. Refresh the browser before applying its category.')
                self._category_records(state,identifier,None,category)
                self.folders.write(state)
                return dict(category=category,relocated=False,listing=self.folders.scan(folder))
            entry,video=self.folders.entry(folder,clip)
            match=ID_PATTERN.search(video.name)
            if not match or match.group(1)!=identifier:raise PlanConflict('This local copy does not match the selected Civitai video.')
            with editing_session(entry['timeline']),editing_session(entry['editor_session']):pass
            if any(key[0]==folder and key[1]!=client and lease[0]==clip and lease[1]>time.monotonic()
                   for key,lease in REVIEW_LEASES.items()):
                raise PlanConflict('This clip is open in another review window. Close it there before changing its category.')
            root=Path(state['root']).resolve();destination=root/category;target=destination/video.name
            if not state['recursive']:raise ValueError('Enable include_subfolders on the Folder node before using categories.')
            if not destination.resolve().is_relative_to(root):raise ValueError('The category points outside the library.')
            # Temporary clips keep their staging files until approval. Category is
            # only their destination; changing it must never approve a draft.
            if entry.get('civitai_temporary') or target==video:
                managed=state.get('civitai',{}).get(clip)
                if managed:managed['category']=category
                self._category_records(state,identifier,clip,category,entry['name'])
                self.folders.write(state)
                return dict(category=category,relocated=False,listing=self.folders.scan(folder))
            targets=[target,*[target.with_name(target.stem+suffix+'.funscript') for suffix in SUFFIXES.values()]]
            if any(path.exists() or path.is_symlink() for path in targets):
                raise PlanConflict('This category already has a matching video or script. Choose another category.')
            scripts=[video.parent/name for name in self.folders.script_versions(video)]
            destination.mkdir(parents=True,exist_ok=True)
            result=self._relocate(folder,entry,video,target,category,scripts)
            result['category']=category
            return result

    def reject(self,folder,clip):
        """Only this browser's registered temporary downloads can be deleted."""
        with LOCK,PLAN_LOCK,EDITOR_LOCK:
            self.recover(folder)
            entry,video=self.folders.entry(folder,clip)
            with editing_session(entry['timeline']):pass
            if not entry.get('civitai_temporary'):
                self.folders.ignore(folder,clip,True,entry['note'])
                return {'deleted':False,'listing':self.folders.scan(folder)}
            state=self.folders.read(folder);record=state['civitai'][clip]
            expected=Path(state['root'])/STAGING/record['id']
            if video.parent!=expected or video.is_symlink() or fingerprint(video)!=record['source']:
                raise PlanConflict('The temporary video changed. Refresh before rejecting it.')
            scripts=self.folders.script_versions(video)
            # Persist rejection before deletion so a restart never adds it to bulk processing.
            self.folders.ignore(folder,clip,True,entry['note'])
            for name in scripts:(video.parent/name).unlink()
            video.unlink()
            state=self.folders.read(folder);state['civitai'][clip]['state']='rejected';self.folders.write(state)
            self.library.ignore(folder,record['id'],True)
            try:video.parent.rmdir()
            except OSError:pass
            return {'deleted':True,'listing':self.folders.scan(folder)}
