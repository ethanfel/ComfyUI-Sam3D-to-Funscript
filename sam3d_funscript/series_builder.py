"""Category-ordered series, matched visually within one known author."""
from .llm_profiles import CONNECTION_KEYS
import copy
from itertools import combinations
import math
from pathlib import Path
import time
import uuid

from .category_manager import category_memberships
from .civitai_library import CivitaiLibrary, category_name
from .folder_store import LOCK
from .foley import settings as foley_settings, source_stamp
from .processing_store import PlanConflict
from .series_vision import VisualComparisons, digest

ACTIVE=('queued','running','stopping')


def settings(value=None):
    if value is None:value={}
    if not isinstance(value,dict):raise ValueError('Send series settings as an object.')
    stages=value.get('stages',[])
    if not isinstance(stages,list) or len(stages)>500:raise ValueError('Use up to 500 category stages.')
    result=[];seen=set()
    for row in stages:
        if not isinstance(row,dict):raise ValueError('Each stage needs a category and position.')
        category=category_name(row.get('category'));position=row.get('position')
        if not category or category in seen:raise ValueError('Choose each category once.')
        if type(position) is not int or not 1<=position<=999:raise ValueError('Stage positions must be whole numbers from 1 to 999.')
        seen.add(category);result.append(dict(category=category,position=position))
    threshold=value.get('threshold',.85);automatic=value.get('auto_create',True)
    if type(threshold) not in (int,float) or not math.isfinite(threshold) or not .5<=threshold<=1:raise ValueError('Choose visual similarity from 0.5 to 1.')
    if type(automatic) is not bool:raise ValueError('Automatic creation must be on or off.')
    return dict(stages=sorted(result,key=lambda row:(row['position'],row['category'].casefold())),threshold=threshold,auto_create=automatic)


def stage_for(categories, options):
    choices=[row for row in options['stages'] if row['category'] in categories]
    return min(choices,key=lambda row:(row['position'],row['category'])) if choices else None


def groups_from_pairs(items, comparisons, threshold):
    """Every cross-pair must match; one bridging clip cannot merge unrelated scenes."""
    groups=[{item['id']} for item in items];by_id={item['id']:item for item in items}
    good={tuple(sorted(pair)):value for pair,value in comparisons.items()
          if value['same_person'] and value['same_setting'] and value['score']>=threshold}
    for pair,value in sorted(good.items(),key=lambda row:(-row[1]['score'],row[0])):
        left=next(group for group in groups if pair[0] in group);right=next(group for group in groups if pair[1] in group)
        if left is right:continue
        if by_id[pair[0]]['author'].casefold()!=by_id[pair[1]]['author'].casefold():continue
        if all(tuple(sorted((a,b))) in good for a in left for b in right):
            left.update(right);groups.remove(right)
    result=[]
    for members in groups:
        if len(members)<2:continue
        ordered=sorted((by_id[key] for key in members),key=lambda item:(item['stage']['position'],int(item['id'])))
        evidence=[good[tuple(sorted(pair))] for pair in combinations(sorted(members),2)]
        result.append(dict(id=digest(sorted(members))[:24],author=ordered[0]['author'],items=ordered,
                           score=min(value['score'] for value in evidence),reason=min(evidence,key=lambda value:value['score'])['reason']))
    return result


class SeriesBuilder:
    def __init__(self, root):
        self.library=CivitaiLibrary(root);self.folders=self.library.folders;self.visual=VisualComparisons(root)

    def inventory(self, folder, options=None):
        catalogue=self.library.catalogue(folder);state=self.folders.read(folder)
        if state.get('kind')=='h3':raise ValueError('Choose a local video library for series matching.')
        options=settings(options if options is not None else state.get('series_builder',{}).get('settings'))
        rows=[];paths=set(catalogue['categories']);paths.update(c['path'] for c in state.get('category_manager',{}).get('categories',[]))
        for identifier,copies in catalogue['items'].items():
            usable=[entry for entry in copies if identifier not in catalogue['ignored'] and entry['status']!='ignored' and not entry.get('civitai_set_aside')]
            entry=min(usable or copies,key=lambda row:row['name'])
            categories=set()
            for row in copies:
                categories.update(category_memberships(row))
                if row.get('category'):categories.add(row['category'])
            paths.update(categories)
            rows.append(dict(id=identifier,clip=entry['id'],name=entry['name'],source=source_stamp(Path(catalogue['root'])/entry['name']),
                author=entry.get('creator_username') or '',categories=sorted(categories),stage=stage_for(categories,options),
                series=catalogue['series'].get(identifier),ignored=not usable))
        return catalogue,state,options,rows,sorted(paths,key=str.casefold)

    def status(self, folder):
        catalogue,state,options,rows,paths=self.inventory(folder)
        return dict(settings=options,categories=paths,entries=rows,series=catalogue['series'],
                    authors=sorted({row['author'] for row in rows if row['author']},key=str.casefold),job=self.read(folder))

    def fetch_authors(self, folder):
        _,_,_,rows,_=self.inventory(folder)
        missing=[row['id'] for row in rows if not row['author'] and not row['ignored']]
        return self.library.metadata.start(folder,missing,'civitai.red',self.library.token(),True)

    def save(self, folder, value):
        options=settings(value)
        with LOCK:
            state=self.folders.read(folder)
            if state.get('series_builder',{}).get('job',{}).get('stage') in ACTIVE:raise PlanConflict('Stop the current series search before changing its sequence.')
            state.setdefault('series_builder',{})['settings']=options;self.folders.write(state)
        return options

    def read(self, folder, active_ids=None):
        with LOCK:
            state=self.folders.read(folder);job=state.get('series_builder',{}).get('job',dict(stage='idle',groups=[],done=0,total=0,errors=[]))
            if active_ids is not None and job['stage'] in ACTIVE and job.get('prompt_id') not in active_ids and time.time()-job.get('submitted',0)>5:
                job.update(stage='interrupted',progress='Series search interrupted. Resume to reuse saved comparisons.');self.folders.write(state)
            return copy.deepcopy(job)

    def update(self, folder, job_id, **values):
        with LOCK:
            state=self.folders.read(folder);job=state.get('series_builder',{}).get('job',{})
            if job.get('id')!=job_id:raise PlanConflict('This series search has been replaced.')
            job.update(copy.deepcopy(values));self.folders.write(state)

    def prepare(self, folder, body):
        with LOCK:
            if self.read(folder)['stage'] in ACTIVE:raise PlanConflict('A series search is already queued or running.')
            catalogue,state,options,rows,_=self.inventory(folder,body.get('settings'))
            if not options['stages']:raise ValueError('Add at least one category to the sequence.')
            author=body.get('author','')
            if not isinstance(author,str):raise ValueError('Choose an author or all authors.')
            candidates=[row for row in rows if row['author'] and row['stage'] and not row['series'] and not row['ignored'] and (not author or row['author'].casefold()==author.casefold())]
            pairs=[(a['id'],b['id']) for a,b in combinations(candidates,2) if a['author'].casefold()==b['author'].casefold()]
            involved={key for pair in pairs for key in pair};candidates=[row for row in candidates if row['id'] in involved]
            full=foley_settings(state.get('foley',{}).get('settings',{}))
            vllm={key:full[key] for key in CONNECTION_KEYS}
            job=dict(id=uuid.uuid4().hex,prompt_id=str(uuid.uuid4()),submitted=time.time(),stage='queued' if pairs else 'complete',
                settings=options,author=author,items=candidates,pairs=pairs,vllm=vllm,done=0,total=len(pairs),cached=0,errors=[],groups=[],cancel=False,
                progress='Waiting in ComfyUI queue.' if pairs else 'No unassigned same-author pairs in these categories. Download clips and refresh author metadata first.')
            state.setdefault('series_builder',{}).update(settings=options,job=job);self.folders.write(state)
            return copy.deepcopy(job)

    def stop(self, folder):
        job=self.read(folder)
        if job['stage'] in ACTIVE:self.update(folder,job['id'],cancel=True,stage='stopping',progress='Stopping; finished comparisons are saved.')
        return self.read(folder)

    def retry(self, folder):
        job=self.read(folder)
        if job['stage'] not in ('interrupted','stopped','complete_with_errors','error'):raise ValueError('There is no unfinished series search to resume.')
        self.update(folder,job['id'],stage='queued',cancel=False,prompt_id=str(uuid.uuid4()),submitted=time.time(),errors=[],done=0,cached=0,progress='Resuming with saved comparisons.')
        return self.read(folder)

    def create(self, folder, job_id, group_ids):
        if not isinstance(group_ids,list) or not group_ids or any(not isinstance(key,str) for key in group_ids):raise ValueError('Choose matched groups to create.')
        with LOCK:
            job=self.read(folder)
            if job.get('id')!=job_id:raise PlanConflict('This match preview has been replaced.')
            groups={group['id']:group for group in job['groups']}
            if set(group_ids)-groups.keys():raise ValueError('Unknown matched group.')
            _,state,options,current,_=self.inventory(folder)
            if options!=job['settings']:raise PlanConflict('The sequence changed. Run the series search again; cached comparisons will be reused.')
            current={row['id']:row for row in current};labels=state.setdefault('civitai_series',{});names={label['name'] for label in labels.values()};created=[]
            for key in dict.fromkeys(group_ids):
                group=groups[key]
                if group.get('saved_name'):continue
                for item in group['items']:
                    row=current.get(item['id'])
                    if not row or any(row[field]!=item[field] for field in ('source','author','stage','ignored')) or row['series']:
                        raise PlanConflict('A matched clip changed or was assigned to a series. Refresh and run the search again.')
                number=1;base=group['author'][:120]+' · Series '
                while base+str(number) in names:number+=1
                name=base+str(number);names.add(name)
                for position,item in enumerate(group['items'],1):labels[item['id']]=dict(name=name,number=position)
                group['saved_name']=name;created.append(name)
            state['series_builder']['job']['groups']=list(groups.values());self.folders.write(state)
            return dict(created=created)

    def run(self, folder, job_id, *, interrupt=lambda:None, comparer=None):
        job=self.read(folder)
        if job.get('id')!=job_id:raise PlanConflict('This series search has been replaced.')
        if job['stage'] in ('complete','complete_with_errors'):return job
        items={item['id']:item for item in job['items']};comparisons={};errors=[];cached=0;last=0
        def check():
            interrupt();state=self.read(folder)
            if state.get('id')!=job_id or state.get('cancel'):raise InterruptedError('Stopped. Finished comparisons are saved.')
        def progress(message):
            nonlocal last
            check()
            if time.monotonic()-last>=2:self.update(folder,job_id,progress=message);last=time.monotonic()
        try:
            check();self.update(folder,job_id,stage='running',errors=[])
            for index,pair in enumerate(job['pairs']):
                check();left,right=[items[key] for key in pair]
                self.update(folder,job_id,progress=f'Comparing {left["author"]} · {index+1}/{len(job["pairs"])}')
                try:
                    paths=[self.folders.entry(folder,item['clip'])[1] for item in (left,right)]
                    if any(source_stamp(path)!=item['source'] for path,item in zip(paths,(left,right))):raise ValueError('Video changed since this search started.')
                    result=self.visual.get(left,right,job['vllm'])
                    if result is None:
                        result=(comparer or self.visual.compare)(left,right,paths,job['vllm'],check,progress)
                        check()
                        if any(source_stamp(path)!=item['source'] for path,item in zip(paths,(left,right))):raise ValueError('Video changed during comparison.')
                        result=self.visual.put(left,right,job['vllm'],result)
                    else:cached+=1
                    comparisons[tuple(pair)]=result
                except InterruptedError:raise
                except Exception as error:errors.append(dict(pair=pair,error=str(error)[:600]))
                self.update(folder,job_id,done=index+1,cached=cached,errors=errors)
            check();groups=groups_from_pairs(job['items'],comparisons,job['settings']['threshold'])
            # A retry may include groups already saved before interruption.
            previous={group['id']:group.get('saved_name') for group in job.get('groups',[])}
            for group in groups:
                if previous.get(group['id']):group['saved_name']=previous[group['id']]
            self.update(folder,job_id,groups=groups)
            if job['settings']['auto_create']:
                for group in groups:
                    check()
                    if group.get('saved_name'):continue
                    try:self.create(folder,job_id,[group['id']])
                    except (ValueError,PlanConflict) as error:errors.append(dict(pair=[item['id'] for item in group['items']],error=str(error)))
            self.update(folder,job_id,stage='complete_with_errors' if errors else 'complete',errors=errors,
                        progress=f'{len(groups)} matching series found · {cached} comparisons reused.'+(' Review results below.' if groups else ' No confident groups found.'))
        except BaseException as error:
            self.update(folder,job_id,stage='stopped' if isinstance(error,InterruptedError) else 'interrupted',progress=str(error)[:600])
            if not isinstance(error,InterruptedError):raise
        return self.read(folder)
