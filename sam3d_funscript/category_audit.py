"""Queued visual second pass; hard rules remain authoritative."""
from collections import Counter
import copy
import time
import uuid
from pathlib import Path

from .category_audit_store import AuditStore, observation_key, reviewed_source, clip_review_key
from .category_manager import (CategoryManager, category_memberships, evaluate_chain,
    rule_chain, shared_rule, speech_status)
from .category_media import clip_durations
from .category_ranking import rank_matches
from .category_vision import VERSION, review_clip, MIN_CONFIDENCE
from .category_corrections import corrected_selection, parent_only, tag_state, apply_tags, restore_tags, validation_failure, review_provenance
from .folder_store import LOCK
from .foley import source_stamp
from .image_target import vision_options
from .processing_store import PlanConflict
from .series_vision import digest
from .vllm_client import CompletionSession

ACTIVE = ('queued','running','stopping')
DEFAULTS = dict(mode='ties',discover=False,parent='',minimum=5,auto_create=False,tag_corrections=True,confidence=.8,only_unreviewed=True)


def settings(value):
    if not isinstance(value,dict): raise ValueError('Review settings must be an object.')
    result = {**DEFAULTS,**{k:v for k,v in value.items() if k in DEFAULTS}}
    if type(result['confidence']) not in (int,float) or not .5 <= result['confidence'] <= 1: raise ValueError('Review confidence must be between 50% and 100%.')
    if result['mode'] not in ('ties','audit'): raise ValueError('Choose tie resolution or assignment audit.')
    if any(type(result[k]) is not bool for k in ('discover','auto_create','tag_corrections','only_unreviewed')): raise ValueError('Use boolean review options.')
    if type(result['minimum']) is not int or not 5 <= result['minimum'] <= 20: raise ValueError('New categories need 5–20 distinct clips.')
    if not isinstance(result['parent'],str): raise ValueError('Choose a discovery parent.')
    if result['auto_create'] and not result['discover']: raise ValueError('Enable discovery before auto-create.')
    return result


def labels(decision):
    return {k:copy.deepcopy(decision.get(k,default)) for k,default in (('category_paths',[]),('category_evidence',{}))}


class CategoryAudit:
    def __init__(self, root):
        self.root = Path(root)
        self.manager = CategoryManager(root)
        self.db = AuditStore(root)
        self.cache = self.root / 'category-review' / 'frames'

    def snapshot(self, folder):
        """One material scan for a whole pass, never one scan per clip."""
        listing,state,timings = self.manager.material(folder)
        timings = self.manager.sorting_transcripts(folder,state,timings)
        categories = self.manager.categories(state)
        shared = shared_rule(state)
        rules_key = digest([categories,shared])
        options = vision_options(state.get('foley',{}).get('settings',{}))
        durations = clip_durations(self.root,folder,listing['root'],listing['entries'],timings)
        counts = Counter(tag for e in listing['entries'] for tag in set(e['tags']))
        total = sum(bool(e['tags']) for e in listing['entries'])
        chains = {c['id']:rule_chain(c,categories,shared) for c in categories if c['enabled']}
        rows = {}
        for entry in listing['entries']:
            clip = entry['id']; path = Path(listing['root']) / entry['name']; stamp = source_stamp(path)
            timing = timings.get(clip)
            if timing and timing.get('source') != stamp: timing = None
            decision = state['decisions'].get(clip,{})
            matches = []
            for category in categories:
                evidence = evaluate_chain(chains[category['id']],entry['tags'],timing,duration=durations.get(clip)) if category['enabled'] else None
                if evidence is not None: matches.append(dict(id=category['id'],path=category['path'],evidence=evidence))
            matches,ambiguous = rank_matches(matches,entry['tag_details'],tag_counts=counts,tagged_clips=total)
            original = ' '.join(w['text'].strip() for w in (timing or {}).get('words',[]))
            translation = ' '.join(line['text'] for line in (timing or {}).get('translation',{}).get('lines',[]))
            row = dict(clip=clip,name=entry['name'],path=str(path),source=stamp,tags=entry['tags'],scores=entry['tag_details'],
                timing=timing,duration=durations.get(clip),matches=matches,ambiguous=ambiguous,
                current=category_memberships(entry),assignment=labels(decision),speech_state=speech_status(timing),
                speech=dict(original=original[:4000],translation=translation[:4000],truncated=len(original)>4000 or len(translation)>4000),
                ignored=entry['status']=='ignored' or bool(entry.get('civitai_set_aside')),civitai_id=entry.get('civitai_tag_id'))
            row['key'] = digest([VERSION,folder,clip,stamp,row['tags'],row['scores'],timing,row['duration'],
                row['current'],row['assignment'],matches,rules_key,options])
            row['evidence_key'] = digest([VERSION,folder,clip,stamp,row['tags'],row['scores'],timing,row['duration'],options])
            rows[clip] = row
        return dict(rows=rows,state=state,categories=categories,shared=shared,rules_key=rules_key,options=options,
            vision_categories=[dict(c,chain=chains[c['id']]) for c in categories if c['enabled']],
            token=digest([rules_key,[(clip,row['key']) for clip,row in sorted(rows.items())]]))

    def read(self, folder, active=None):
        with LOCK:
            job = self.db.get('job',folder,dict(stage='idle',items=[],proposals=[],progress=''))
            if active is not None and job['stage'] in ACTIVE and job['prompt_id'] not in active and time.time()-job['submitted']>5:
                job.update(stage='stopped',cancel=True,progress='Interrupted. Resume to reuse completed reviews.')
                self.db.put('job',folder,job)
            return job

    def status(self, folder, active=None):
        job = self.read(folder,active)
        state = self.manager.folders.read(folder)
        options={**DEFAULTS,**job.get('settings',{})}
        categories=self.manager.categories(state)
        for item in job['items']:
            review=item.get('review',{})
            review['actionable']=self.actionable(review,options)
            if validation_failure(review): review['validation_error']=validation_failure(review)
            item['parent_only']=parent_only(item.get('proposed'),categories)
        history = state.get('category_review_history',[])
        # No scans and no private undo snapshots in progress responses.
        return dict(job=job,settings={**DEFAULTS,**self.db.get('settings',folder,{})},capabilities=dict(unreviewed_filter=True),
            history=[{k:v for k,v in item.items() if k not in ('before','after','created','tags_before','tags_after')} for item in reversed(history[-30:])])

    @staticmethod
    def actionable(review, options):
        return bool(review.get('category') and not validation_failure(review) and review.get('clear') and review.get('confidence',0)>=options.get('confidence',DEFAULTS['confidence']))

    def update(self, folder, job_id, **changes):
        with LOCK:
            job = self.read(folder)
            if job.get('id') != job_id: raise InterruptedError('The review job was replaced.')
            job.update(changes)
            return self.db.put('job',folder,job)

    def prepare(self, folder, body):
        with LOCK:
            previous = self.read(folder)
            if previous['stage'] in ACTIVE: raise PlanConflict('A category review is already queued or running.')
            options = settings(body.get('settings',self.db.get('settings',folder,DEFAULTS)))
            snap = self.snapshot(folder)
            ids = body.get('clip_ids',list(snap['rows']))
            if not isinstance(ids,list) or any(not isinstance(i,str) for i in ids): raise ValueError('Choose clips to review.')
            if set(ids)-snap['rows'].keys(): raise PlanConflict('Clips changed. Refresh the library.')
            if options['discover']:
                from .category_discovery import discovery_parent
                options['parent']=discovery_parent(snap,options['parent'])['path']
            completed = self.completed_clips(folder, snap, previous)
            ids = set(ids)
            candidates = [r for i,r in snap['rows'].items() if i in ids and not r['ignored'] and
                (options['mode']=='audit' or r['ambiguous'] or options['discover'])]
            skipped = 0
            if options['only_unreviewed'] and body.get('force') is not True:
                skipped = sum(r['clip'] in completed for r in candidates)
                candidates = [r for r in candidates if r['clip'] not in completed]
            progress = f'Waiting in ComfyUI queue · {len(candidates)} clips to review.' if candidates else 'No clips need this review.'
            job = dict(id=uuid.uuid4().hex,prompt_id=str(uuid.uuid4()),submitted=time.time(),stage='queued' if candidates else 'complete',
                settings=options,rules_key=snap['rules_key'],cancel=False,force=body.get('force') is True,
                items=[dict(clip=r['clip'],name=r['name'],state='pending') for r in candidates],
                proposals=[],done=0,cached=0,skipped_reviewed=skipped,total=len(candidates),progress=progress)
            self.db.put('settings',folder,options)
            return self.db.put('job',folder,job)

    def completed_clips(self, folder, snap, previous):
        """Import earlier visual work once, independently of inference cache keys."""
        rows = snap['rows']; keys = {clip:clip_review_key(folder,clip) for clip in rows}
        saved = self.db.get_many('clip_reviewed', keys.values())
        completed = {clip for clip,row in rows.items() if saved.get(keys[clip],{}).get('source') == reviewed_source(row['source'])}
        # Existing markers with a changed source must not be revived by legacy metadata.
        missing = {clip for clip in rows if keys[clip] not in saved}
        imported = {}
        def record(clip, source=None):
            if clip in missing and (source is None or reviewed_source(source) == reviewed_source(rows[clip]['source'])):
                imported[clip] = rows[clip]['source']
        def assignments(decisions):
            for clip,decision in decisions.items():
                if clip not in missing: continue
                for evidence in decision.get('category_evidence',{}).values():
                    if evidence.get('visual_review'):
                        record(clip, evidence.get('review_context',{}).get('source'))
        state = snap['state']
        assignments(state.get('decisions',{}))
        for history in state.get('category_review_history',[]):
            # Undo changes the assignment, not whether its frames have been reviewed.
            assignments(history.get('before',{})); assignments(history.get('after',{}))
        for item in previous.get('items',[]):
            if item.get('state') == 'done' and item.get('review'): record(item['clip'],item.get('source'))
        observations = self.db.get_many('clip_observation', (keys[c] for c in missing-imported.keys()))
        for clip in missing-imported.keys():
            row = rows[clip]; observation = observations.get(keys[clip],{})
            if observation.get('source'):
                record(clip, observation['source'])
            elif observation.get('input_key') == observation_key(row['source'],row['tags'],row['scores'],row['timing']):
                record(clip)
        self.db.mark_reviewed(folder, imported)
        return completed | imported.keys()

    def stop(self, folder):
        job = self.read(folder)
        if job['stage'] not in ACTIVE: return job
        return self.update(folder,job['id'],cancel=True,stage='stopping',progress='Stopping; finished reviews are saved.')

    def retry(self, folder):
        with LOCK:
            job = self.read(folder)
            if job['stage'] in ACTIVE or not job.get('id'): raise ValueError('No stopped review to resume.')
            return self.update(folder,job['id'],stage='queued',cancel=False,submitted=time.time(),prompt_id=str(uuid.uuid4()),force=False,
                progress='Waiting in ComfyUI queue; completed reviews will be reused.')

    def refine(self, folder, body):
        """Revisit only unresolved/uncertain/parent choices, retaining good leaf reviews."""
        with LOCK:
            job=self.read(folder)
            if job['stage'] in ACTIVE or not job.get('id'): raise PlanConflict('Finish the current review first.')
            options=settings({**job.get('settings',{}),**body.get('settings',{})})
            categories=self.manager.categories(self.manager.folders.read(folder))
            ids=[i['clip'] for i in job['items'] if not i.get('applied') and
                (i['state']!='done' or not self.actionable(i.get('review',{}),options) or parent_only(i.get('proposed'),categories))]
            requested=body.get('clip_ids')
            if requested is not None:
                if not isinstance(requested,list) or not requested or any(not isinstance(c,str) for c in requested): raise ValueError('Choose reviewed clips to recheck.')
                available={i['clip'] for i in job['items'] if not i.get('applied')}
                if set(requested)-available: raise ValueError('Choose unapplied clips from this review.')
                ids=list(dict.fromkeys(requested))
            if not ids: raise ValueError('No unresolved or parent-only reviews remain.')
            self.db.put('settings',folder,options)
            return self.update(folder,job['id'],settings=options,recheck_ids=ids,refine_clips_only=requested is not None,stage='queued',cancel=False,
                submitted=time.time(),prompt_id=str(uuid.uuid4()),force=False,proposals=job.get('proposals',[]) if requested is not None else [],
                progress=f'Queued {len(ids)} reviews to refine; other results will be kept.')

    def run(self, folder, job_id, *, interrupt=lambda:None, session_factory=CompletionSession):
        job = self.read(folder)
        if job.get('id')!=job_id or job['stage']!='queued': return job
        last_check = 0
        def check():
            nonlocal last_check
            interrupt()
            if time.monotonic()-last_check<.4: return
            last_check=time.monotonic()
            if self.read(folder).get('cancel'): raise InterruptedError('Category review stopped.')
        def progress(text): self.update(folder,job_id,progress=text)
        self.update(folder,job_id,stage='running',progress='Reading saved rules and evidence…')
        try:
            check()
            with LOCK: snap=self.snapshot(folder)
            if snap['rules_key']!=job['rules_key']: raise PlanConflict('Rules changed. Start a new review with the saved rules.')
            options={**DEFAULTS,**job['settings']};recheck=set(job.get('recheck_ids',[]));targets=set(recheck)
            results=[];done=0;cached=0
            with session_factory(snap['options'],check,progress) as request:
                for item in job['items']:
                    check();row=snap['rows'].get(item['clip']);output=dict(clip=item['clip'],name=item['name'],state='error')
                    if item.get('applied') or targets and item['clip'] not in targets:
                        done+=1;cached+=1
                        if row and row['key']==item.get('key') and item.get('review'): results.append(dict(row,review=item['review']))
                        continue
                    try:
                        if not row or row['ignored']: raise ValueError('Clip is missing or ignored.')
                        cache_key=digest(['tag-corrections-v1',row['key']]) if options['tag_corrections'] else row['key']
                        result=None if job['force'] or item['clip'] in recheck else self.db.get('review',cache_key)
                        if result and validation_failure(result) and result.get('validation_version',0)<3: result=None
                        # Legacy, successful leaf results are still usable without another inference.
                        if result is None and not job['force'] and item['clip'] not in recheck:
                            legacy=self.db.get('review',row['key'])
                            definition=next((c for c in snap['categories'] if c['id']==(legacy or {}).get('category')),None)
                            if legacy and self.actionable(legacy,options) and definition and not parent_only(definition['path'],snap['categories']): result=legacy
                        if result is None:
                            progress(f'Reviewing {done+1} / {len(job["items"])} · {row["name"]}')
                            result=review_clip(row,snap['vision_categories'],self.cache,check,request,corrections=options['tag_corrections'])
                            check()
                            if source_stamp(row['path'])!=row['source']: raise ValueError('Clip changed during visual review.')
                            self.db.put('review',cache_key,result)
                        else: cached+=1
                        result['actionable']=self.actionable(result,options)
                        chosen=next((m for m in snap['categories'] if m['id']==result['category']),None)
                        output.update(state='done',source=reviewed_source(row['source']),key=row['key'],current=row['current'],review=result,
                            proposed=chosen['path'] if chosen else None,parent_only=parent_only(chosen['path'],snap['categories']) if chosen else False,
                            change=bool(chosen and (result.get('tag_changes') or chosen['path'] not in row['current'] or
                                row['assignment']['category_evidence'] and set(row['assignment']['category_evidence'])!={chosen['id']})))
                        self.db.put_observation(folder,row['clip'],row['source'],row['tags'],row['scores'],row['timing'],result)
                        self.db.mark_reviewed(folder,{row['clip']:row['source']})
                        results.append(dict(row,review=result))
                    except InterruptedError: raise
                    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as error:
                        output.update(state='error',error=str(error)[:700])
                    done+=1;item.clear();item.update(output)
                    if output['state']=='done': recheck.discard(item['clip'])
                    self.update(folder,job_id,items=job['items'],done=done,cached=cached,recheck_ids=sorted(recheck))
                if job['settings']['discover'] and not job.get('refine_clips_only'):
                    from .category_discovery import discover
                    proposals=discover(self,snap,results,job['settings'],request,check,progress,force=job['force'])
                    self.update(folder,job_id,proposals=proposals)
                else: proposals=[]
            last_check=0;check()
            if job['settings']['auto_create']:
                for proposal in proposals:
                    check()
                    if proposal['ready']:
                        try: self.create(folder,job_id,proposal['id'],automatic=True)
                        except (ValueError,PlanConflict) as error:
                            current=self.read(folder)['proposals']
                            next(p for p in current if p['id']==proposal['id'])['auto_error']=str(error)
                            self.update(folder,job_id,proposals=current)
            errors=sum(i['state']=='error' for i in job['items'])
            self.update(folder,job_id,stage='complete',done=done,cached=cached,progress=f'{done-errors} reviewed · {cached} reused · {errors} errors. Changes are ready to review.')
        except BaseException as error:
            self.update(folder,job_id,stage='stopped' if isinstance(error,InterruptedError) else 'error',progress=str(error)[:700])
            if not isinstance(error,(InterruptedError,ValueError,OSError,KeyError,TypeError,RuntimeError)): raise
        return self.read(folder)

    def apply(self, folder, job_id, clips):
        if not isinstance(clips,list) or not clips or any(not isinstance(c,str) for c in clips): raise ValueError('Select reviews to apply.')
        with LOCK:
            job=self.read(folder)
            if job.get('id')!=job_id: raise PlanConflict('The review changed. Refresh it.')
            if job['stage'] in ACTIVE: raise PlanConflict('Wait for the review to finish before applying it.')
            snap=self.snapshot(folder);saved={i['clip']:i for i in job['items']};chosen=[];conflicts=[]
            for clip in dict.fromkeys(clips):
                item=saved.get(clip,{});row=snap['rows'].get(clip);review=item.get('review',{})
                try:
                    match,edits=corrected_selection(row,snap['vision_categories'],review.get('category'),review.get('tag_changes',[]),
                        corrections=bool(review.get('tag_corrections'))) if row else (None,[])
                except (ValueError,TypeError): match=None
                if (not row or row['key']!=item.get('key') or row['ignored'] or not self.actionable(review,job.get('settings',{})) or not match):
                    conflicts.append(clip);continue
                chosen.append((row,match,dict(review,tag_changes=edits,visual_override=bool(match['evidence'].get('visual_override')),
                    overridden_tag_rules=match['evidence'].get('overridden_tag_rules',[]))))
            log=self.commit(snap,chosen,kind='assignments') if chosen else None
            if log:
                for row,_,_ in chosen: saved[row['clip']]['applied']=True
                self.update(folder,job_id,items=job['items'])
            return dict(applied=[r['clip'] for r,_,_ in chosen],conflicts=conflicts,history_id=log['id'] if log else None)

    def assign(self, folder, job_id, clip, path):
        """An explicit user correction may override automatic matching rules."""
        with LOCK:
            job=self.read(folder)
            if job.get('id')!=job_id or job['stage'] in ACTIVE: raise PlanConflict('Finish the current review before correcting assignments.')
            item=next((i for i in job['items'] if i['clip']==clip),None)
            if not item: raise ValueError('Choose a reviewed clip.')
            from .civitai_library import category_name
            path=category_name(path)
            # A manual choice needs only this clip, not a full-library rule evaluation.
            entry,_=self.manager.folders.entry(folder,clip)
            if entry['status']=='ignored' or entry.get('civitai_set_aside'): raise PlanConflict('Clip is ignored.')
            state=self.manager.folders.read(folder);categories=self.manager.categories(state)
            snap=dict(state=state,categories=categories);row=dict(clip=clip)
            known={c['path'] for c in categories}|{p for i in job['items'] for p in i.get('current',[])}
            known.update(p for d in state['decisions'].values() for p in d.get('category_paths',[]))
            known.update(p.as_posix() for name in list(known) for p in Path(name).parents if p.as_posix()!='.')
            if path not in known and not (Path(state['root'])/path).is_dir(): raise ValueError('Choose an existing category.')
            category=next((c for c in categories if c['path']==path),dict(id='manual:'+digest(path),path=path))
            match=dict(id=category['id'],path=path,evidence={})
            log=self.commit(snap,[(row,match,dict(manual=True))],kind='manual')
            item.update(applied=True,manual_path=path)
            self.update(folder,job_id,items=job['items'])
            return dict(assigned=path,history_id=log['id'])

    def commit(self, snap, chosen, *, kind, created=None):
        """Folder state and undo data are written together under the folder lock."""
        state=snap['state'];before={};after={};tags_before={};tags_after={};owned={c['id']:c['path'] for c in snap['categories']}
        if created:
            state.setdefault('category_manager',{}).setdefault('categories',[]).append(created)
            state['category_manager']['categories'].sort(key=lambda c:c['path'].casefold())
        for row,match,review in chosen:
            clip=row['clip'];decision=state['decisions'].setdefault(clip,{})
            before[clip]=labels(decision);paths=set(decision.get('category_paths',[]));previous=decision.get('category_evidence',{})
            if review.get('manual'): paths.clear()
            if review.get('tag_changes'):
                tags_before[clip]=tag_state(decision);apply_tags(decision,review['tag_changes']);tags_after[clip]=tag_state(decision)
            for category in previous: paths.discard(owned.get(category))
            was_manual=match['path'] in decision.get('category_paths',[]) and match['id'] not in previous
            paths.add(match['path']);decision['category_paths']=sorted(paths)
            decision['category_evidence']={} if was_manual or review.get('manual') else {match['id']:dict(match['evidence'],visual_review=review,updated=time.time())}
            if decision['category_evidence']:
                categories=state['category_manager']['categories']
                category=next(c for c in categories if c['id']==match['id'])
                decision['category_evidence'][match['id']]['review_context']=review_provenance(
                    row['source'], match['path'], rule_chain(category,categories,shared_rule(state)))
            decision['categories_updated_at']=time.time();after[clip]=labels(decision)
        log=dict(id=uuid.uuid4().hex,kind=kind,created_at=time.time(),count=len(chosen),path=created['path'] if created else None,
            before=before,after=after,tags_before=tags_before,tags_after=tags_after,created=created,undone=False)
        state.setdefault('category_review_history',[]).append(log)
        self.manager.folders.write(state)
        return log

    def create(self, folder, job_id, proposal_id, *, automatic=False):
        from .category_discovery import validate_proposal
        with LOCK:
            job=self.read(folder)
            if job.get('id')!=job_id: raise PlanConflict('The review changed. Refresh it.')
            if not automatic and job['stage'] in ACTIVE: raise PlanConflict('Wait for discovery to finish.')
            if automatic and (job.get('cancel') or job['stage']!='running'): raise InterruptedError('Category discovery stopped.')
            proposal=next((p for p in job.get('proposals',[]) if p['id']==proposal_id),None)
            if not proposal or not proposal['ready']: raise ValueError('This proposal did not pass the discovery checks.')
            if proposal.get('created'): raise ValueError('This category has already been created.')
            snap=self.snapshot(folder)
            # Earlier creations from this job may add rules. All other rule/evidence changes require review.
            added={p['created'] for p in job['proposals'] if p.get('created')}
            original_rules=digest([[c for c in snap['categories'] if c['id'] not in added],snap['shared']])
            if original_rules!=job['rules_key']: raise PlanConflict('Rules changed. Rerun discovery before creating this category.')
            if digest([(clip,r['evidence_key']) for clip,r in sorted(snap['rows'].items())])!=proposal['evidence_snapshot']:
                raise PlanConflict('Library evidence changed. Rerun discovery before creating this category.')
            fresh=validate_proposal(proposal,snap,job['settings'])
            if not fresh['ready']: raise PlanConflict('; '.join(fresh['issues']))
            verified=proposal['verified'];chosen=[]
            category=dict(id=uuid.uuid4().hex,path=proposal['path'],rule=proposal['rule'],enabled=True,inherit=True,revision=1)
            for clip in fresh['matches']:
                proof=verified.get(clip,{});row=snap['rows'][clip]
                if proof.get('evidence_key')!=row['evidence_key'] or not proof.get('matches') or proof.get('confidence',0)<MIN_CONFIDENCE: continue
                # Do not overwrite assignments changed manually since discovery.
                if labels(snap['state']['decisions'].get(clip,{}))!=proposal['assignments'].get(clip): continue
                evidence=evaluate_chain(rule_chain(category,snap['categories']+[category],snap['shared']),row['tags'],row['timing'],duration=row['duration'])
                chosen.append((row,dict(id=category['id'],path=category['path'],evidence=evidence),proof))
            if len({r['clip'] for r,_,_ in chosen}&set(proposal['distinct']))<job['settings']['minimum'] or len(chosen)<.9*len(fresh['matches']):
                raise PlanConflict('Too few current, visually verified clips. Rerun discovery.')
            log=self.commit(snap,chosen,kind='create',created=category)
            proposal['created']=category['id'];self.update(folder,job_id,proposals=job['proposals'])
            return dict(created=category,assigned=len(chosen),history_id=log['id'])

    def undo(self, folder, history_id):
        with LOCK:
            if self.read(folder)['stage'] in ACTIVE: raise PlanConflict('Stop the review before undoing changes.')
            state=self.manager.folders.read(folder)
            log=next((l for l in state.get('category_review_history',[]) if l['id']==history_id),None)
            if not log or log['undone']: raise ValueError('This change is no longer available to undo.')
            if any(labels(state['decisions'].get(clip,{}))!=after for clip,after in log['after'].items()):
                raise PlanConflict('These assignments were edited later. Undo the newer changes first.')
            if any(tag_state(state['decisions'].get(clip,{}))!=after for clip,after in log.get('tags_after',{}).items()):
                raise PlanConflict('These tags were edited later. Undo the newer changes first.')
            created=log.get('created')
            if created:
                categories=state.get('category_manager',{}).get('categories',[])
                current=next((c for c in categories if c['id']==created['id']),None)
                if current!=created or any(c['path'].startswith(created['path']+'/') for c in categories):
                    raise PlanConflict('The created category was edited or has subcategories. Keep it and edit its assignments manually.')
                if any(clip not in log['after'] and created['path'] in d.get('category_paths',[]) for clip,d in state['decisions'].items()):
                    raise PlanConflict('Other clips now use this category. Remove those labels before undoing.')
                # Includes physical folders and Foley labels, which this feature does not own.
                listing=self.manager.folders.scan(folder)
                if any(created['path'] in category_memberships(e) and e['id'] not in log['after'] for e in listing['entries']):
                    raise PlanConflict('Other media now use this category.')
                if any(created['path'] in {p for take in e.get('foley_categories',[]) for p in take['category_paths']} or
                    not e.get('civitai_temporary') and created['path'] in {p.as_posix() for p in Path(e['name']).parents}
                    for e in listing['entries']):
                    raise PlanConflict('A physical folder or Foley take now uses this category.')
                categories.remove(current)
            for clip,before in log['before'].items():
                state['decisions'][clip].update(copy.deepcopy(before),categories_updated_at=time.time())
                if clip in log.get('tags_before',{}): restore_tags(state['decisions'][clip],log['tags_before'][clip])
            log['undone']=True;self.manager.folders.write(state)
            job=self.read(folder)
            if job.get('id'):
                for item in job['items']:
                    if item['clip'] in log['before']: item.pop('applied',None);item.pop('manual_path',None)
                for proposal in job.get('proposals',[]):
                    if created and proposal.get('created')==created['id']: proposal.pop('created',None)
                self.db.put('job',folder,job)
            return dict(undone=history_id)
