"""Video alternatives share their source clip's scripts and durable folder record."""
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import re
import time
import uuid
import zipfile

from PIL import Image, ImageOps

from .folder_store import FolderStore, LOCK
from .foley import ACTIVE, source_stamp, checksum, settings as foley_settings, DEFAULTS as FOLEY_DEFAULTS
from .processing_store import PlanConflict
from .reference import atomic_json

DMD = 'minimax_h3_dmd_ref2va_8step_turbo_pruned.safetensors'
DMAD = 'minimax_h3_DMAD_4step_full_lora_avg_rank_39_bf16.safetensors'
ENGINES = dict(dmd=dict(lora=DMD, steps=8, strength=1., scheduler='simple', shift_audio=3),
               dmad=dict(lora=DMAD, steps=4, strength=.8, scheduler='beta57', shift_audio=2))
DEFAULTS = {k:v for k,v in FOLEY_DEFAULTS.items() if k not in ('steps','lora','lora_strength','megapixels')}
DEFAULTS.update(model='minimax_h3_ref2va_pruned_int8_convrot.safetensors', engine='dmd',
                video_megapixels=.5, size_multiple=128,
                guide_mode='native reference video (Video 1)', body_lora='', body_strength=1.,
                mask_model='sam2.1_base_plus', mask_text='person', mask_time=0., mask_feather=4, mask_confidence=.35)
INSTRUCTION = 'Use the supplied face and body references for the subject. Preserve the source actions, motion timing, camera and scene.'


def identifier(value):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{32}',value):
        raise ValueError('Invalid video variant identifier.')
    return value


def settings(raw):
    if not isinstance(raw,dict): raise ValueError('Send video variant settings as an object.')
    values={**DEFAULTS, **{k:v for k,v in raw.items() if k in DEFAULTS}}
    common=foley_settings(values)
    for key in common.keys() & values.keys(): values[key]=common[key]
    if values['engine'] not in ENGINES: raise ValueError('Choose DMD or DMAD.')
    if values['guide_mode'] not in ('native reference video (Video 1)','both'):
        raise ValueError('Choose a reference video or reference video with an aligned guide.')
    if values['mask_model'] not in ('sam2.1_base_plus','sam2.1_tiny','sam3'):
        raise ValueError('Choose an installed SAM2Matting model variant.')
    for key,limit in [('mask_text',300),('body_lora',500)]:
        if not isinstance(values[key],str) or len(values[key])>limit: raise ValueError('Invalid '+key+'.')
        values[key]=values[key].strip()
    for key,lo,hi in [('mask_time',0,3600),('body_strength',-10,10),('mask_feather',0,64),('mask_confidence',.01,1),('video_megapixels',.05,16)]:
        if type(values[key]) not in (int,float) or not math.isfinite(values[key]) or not lo<=values[key]<=hi:
            raise ValueError('Invalid '+key+'.')
    if type(values['size_multiple']) is not int or not 32<=values['size_multiple']<=1024 or values['size_multiple']%32:
        raise ValueError('Size multiple must be a multiple of 32 between 32 and 1024.')
    return values


def signature(source, options, assets):
    """Only mask inputs affect mask reuse; references and prompts do not."""
    size={'video_megapixels':options['video_megapixels'],'size_multiple':options['size_multiple'],'fit':'bfs-cover-v1'} if 'video_megapixels' in options else {'megapixels':options.get('megapixels',.3)}
    value=[source,{**size,**{k:options.get(k,DEFAULTS[k]) for k in ('mask_model','mask_text','mask_time','mask_confidence')}},assets.get('seed')]
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()[:32]


class VariantStore:
    def __init__(self,root):
        self.folders=FolderStore(root)
        self.root=self.folders.root/'variants'

    def directory(self,folder,clip):
        return self.root/identifier(folder)/identifier(clip)

    def read(self,folder,clip):
        with LOCK:
            entry,path=self.folders.entry(folder,clip)
            data=self.folders.read(folder).get('variants',{})
            record=copy.deepcopy(data.get('clips',{}).get(clip,{}))
            options=settings({**data.get('settings',{}),**record.get('settings',{})})
            assets=record.get('assets',{}); stamp=source_stamp(path)
            for take in record.get('takes',[]):
                take['compatible']=take['source']==stamp and (self.directory(folder,clip)/take['id']/'video.mp4').is_file()
            mask=record.get('mask')
            mask_current=bool(mask and mask['key']==signature(stamp,options,assets)
                              and (self.directory(folder,clip)/'masks'/mask['key']/'alpha.mkv').is_file())
            return dict(clip=clip,name=entry['name'],eligible=bool(entry['existing']) and not entry.get('script_warning'),
                settings=options,assets=assets,instruction=record.get('instruction',INSTRUCTION),prompt=record.get('prompt',''),
                mask=mask,mask_current=mask_current,takes=record.get('takes',[]),job=record.get('job',{}),
                script_owner=clip,source=stamp)

    def save(self,folder,clip,body):
        with LOCK:
            self.folders.entry(folder,clip)
            state=self.folders.read(folder); data=state.setdefault('variants',{})
            record=data.setdefault('clips',{}).setdefault(clip,{})
            if record.get('job',{}).get('state') in ACTIVE: raise PlanConflict('Wait for this variant request or stop it first.')
            for field,default,limit in [('instruction',INSTRUCTION,4000),('prompt','',16000)]:
                value=body.get(field,record.get(field,default))
                if not isinstance(value,str) or len(value)>limit: raise ValueError('Invalid '+field+'.')
                record[field]=value
            options=settings(body.get('settings',record.get('settings',data.get('settings',{}))))
            record['settings']=options;data['settings']=options
            self.folders.write(state)
        return self.read(folder,clip)

    def asset(self,folder,clip,asset_id):
        return self.directory(folder,clip)/'assets'/(identifier(asset_id)+'.png')

    def upload(self,folder,clip,role,content,*,seed_time=None):
        if role not in ('face','body','seed'): raise ValueError('Choose face, body or seed mask.')
        if seed_time is not None:
            if role!='seed': raise ValueError('Only seed masks have a frame time.')
            settings({'mask_time':seed_time})
        if not content or len(content)>20*1024*1024: raise ValueError('Choose an image smaller than 20 MB.')
        with Image.open(io.BytesIO(content)) as source:
            if source.width*source.height>24_000_000: raise ValueError('Choose an image under 24 megapixels.')
            picture=ImageOps.exif_transpose(source).convert('L' if role=='seed' else 'RGB')
            if role=='seed' and not picture.getbbox(): raise ValueError('Paint the subject before saving the seed mask.')
            if role!='seed': picture.thumbnail((2048,2048))
            output=io.BytesIO();picture.save(output,format='PNG');content=output.getvalue()
        asset_id=hashlib.sha256(content).hexdigest()[:32]
        with LOCK:
            self.folders.entry(folder,clip)
            state=self.folders.read(folder);data=state.setdefault('variants',{});record=data.setdefault('clips',{}).setdefault(clip,{})
            if record.get('job',{}).get('state') in ACTIVE: raise PlanConflict('Wait for this variant request or stop it first.')
            path=self.asset(folder,clip,asset_id);path.parent.mkdir(parents=True,exist_ok=True)
            if not path.exists():
                temporary=path.with_suffix('.tmp');temporary.write_bytes(content);temporary.replace(path)
            record.setdefault('assets',{})[role]=asset_id
            if seed_time is not None:
                record['settings']=settings({**data.get('settings',{}),**record.get('settings',{}),'mask_time':seed_time})
            self.folders.write(state)
        return self.read(folder,clip)

    def remove_asset(self,folder,clip,role):
        if role not in ('face','body','seed'): raise ValueError('Unknown reference role.')
        with LOCK:
            state=self.folders.read(folder);record=state.get('variants',{}).get('clips',{}).get(clip,{})
            if record.get('job',{}).get('state') in ACTIVE: raise PlanConflict('Wait for this variant request or stop it first.')
            record.get('assets',{}).pop(role,None);self.folders.write(state)
        return self.read(folder,clip)

    def prepare(self,folder,clip,kind,request_id):
        identifier(request_id)
        if kind not in ('prompt','mask','generate'): raise ValueError('Unknown variant operation.')
        with LOCK:
            value=self.read(folder,clip)
            if not value['eligible']: raise ValueError('Save a valid Main funscript next to this video first.')
            if value['job'].get('id')==request_id:return copy.deepcopy(value['job'])
            if value['job'].get('state') in ACTIVE: raise PlanConflict('This clip already has a queued variant request.')
            if kind=='generate':
                if not value['mask_current']: raise ValueError('Create and review the subject mask first.')
                if not value['prompt'].strip(): raise ValueError('Generate or write a prompt first.')
                if not any(value['assets'].get(k) for k in ('face','body')): raise ValueError('Add a face or body reference first.')
            job=dict(id=request_id,prompt_id=str(uuid.uuid4()),kind=kind,state='queued',created=time.time(),cancel=False,
                source=value['source'],settings=value['settings'],assets=value['assets'],mask=value['mask'],
                instruction=value['instruction'],prompt=value['prompt'],progress='Waiting in ComfyUI queue.')
            state=self.folders.read(folder)
            state.setdefault('variants',{}).setdefault('clips',{}).setdefault(clip,{})['job']=job
            self.folders.write(state)
            return copy.deepcopy(job)

    def update(self,folder,clip,job_id,**fields):
        with LOCK:
            state=self.folders.read(folder);job=state['variants']['clips'][clip]['job']
            if job['id']!=job_id: raise PlanConflict('This variant request has been replaced.')
            job.update(fields);self.folders.write(state)

    def reconcile(self,folder,clip,active_ids):
        value=self.read(folder,clip);job=value['job']
        if job.get('state') in ACTIVE and job['prompt_id'] not in active_ids and time.time()-job.get('submitted',job['created'])>5:
            self.update(folder,clip,job['id'],state='interrupted',progress='Request interrupted. Saved variants and completed segments are kept; retry when ready.')
            value=self.read(folder,clip)
        return value

    def retry(self,folder,clip):
        with LOCK:
            value=self.read(folder,clip);job=value['job']
            if job.get('state') not in ('error','interrupted','stopped'): raise ValueError('No interrupted request to retry.')
            if job['source']!=value['source']: raise ValueError('The source changed. Start a new request.')
            self.update(folder,clip,job['id'],prompt_id=str(uuid.uuid4()),state='queued',cancel=False,submitted=time.time(),progress='Retry queued; completed segments will be reused.')
            return copy.deepcopy(self.folders.read(folder)['variants']['clips'][clip]['job'])

    def stop(self,folder,clip):
        value=self.read(folder,clip)
        if value['job'].get('state') in ACTIVE:
            self.update(folder,clip,value['job']['id'],cancel=True,progress='Stopping this request…')
        return self.read(folder,clip)

    def media(self,folder,clip,take_id):
        take_id=identifier(take_id)
        take=next((t for t in self.read(folder,clip)['takes'] if t['id']==take_id and t['compatible']),None)
        if take is None: raise ValueError('This alternative is unavailable or belongs to an older source video.')
        return self.directory(folder,clip)/take_id/'video.mp4',take

    def rename(self,folder,clip,take_id,name):
        if not isinstance(name,str) or not 1<=len(name.strip())<=100: raise ValueError('Use a variant name between 1 and 100 characters.')
        self.media(folder,clip,take_id)
        with LOCK:
            state=self.folders.read(folder)
            take=next(t for t in state['variants']['clips'][clip]['takes'] if t['id']==take_id)
            take['name']=name.strip();self.folders.write(state)
        return self.read(folder,clip)

    def script_bundle(self,folder,clip,take_id):
        """Snapshot every current axis with filenames matching the video download."""
        from .core import SUFFIXES
        with LOCK:
            self.media(folder,clip,take_id)
            _,source=self.folders.entry(folder,clip)
            stem=source.stem+'-alt-'+take_id[:8]
            output=io.BytesIO()
            with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                for suffix in SUFFIXES.values():
                    path=source.with_name(source.stem+suffix+'.funscript')
                    if path.is_symlink():raise ValueError('Symlinked scripts are unavailable.')
                    if path.is_file():archive.writestr(stem+suffix+'.funscript',path.read_bytes())
            return output.getvalue(),stem+'-scripts.zip'

    def run(self,folder,clip,job_id,*,workers=None,interrupt=lambda:None):
        from . import variant_media
        workers=workers or {'prompt':variant_media.describe,'mask':variant_media.create_mask,'generate':variant_media.generate}
        with LOCK:
            job=copy.deepcopy(self.folders.read(folder)['variants']['clips'][clip]['job'])
        if job['id']!=job_id: raise PlanConflict('This variant request has been replaced.')
        if job['state']=='complete':return self.read(folder,clip)
        def check():
            interrupt()
            live=self.folders.read(folder)['variants']['clips'][clip]['job']
            if live['id']!=job_id or live.get('cancel'): raise InterruptedError('Video variant request stopped.')
        def progress(message):
            check();self.update(folder,clip,job_id,progress=message)
        try:
            check();_,source=self.folders.entry(folder,clip)
            if source_stamp(source)!=job['source']: raise ValueError('The source video changed after queuing.')
            self.update(folder,clip,job_id,state='running')
            directory=self.directory(folder,clip);directory.mkdir(parents=True,exist_ok=True)
            result=workers[job['kind']](source,directory,job,check,progress)
            check()
            if source_stamp(source)!=job['source']: raise ValueError('The source video changed during this request.')
            with LOCK:
                state=self.folders.read(folder);record=state['variants']['clips'][clip]
                if record['job']['id']!=job_id or record['job'].get('cancel'):
                    raise InterruptedError('Video variant request stopped.')
                if job['kind']=='prompt':
                    if not isinstance(result,str) or not 1<=len(result.strip())<=16000: raise ValueError('vLLM returned an empty or oversized prompt.')
                    record['prompt']=result.strip();message='Prompt ready to review.'
                elif job['kind']=='mask':
                    record['mask']=result;message='SAM2Matting mask ready to review.'
                else:
                    take=dict(id=job_id,name='Variant '+str(len(record.get('takes',[]))+1),source=job['source'],
                        created=time.time(),prompt=job['prompt'],instruction=job['instruction'],settings=job['settings'],assets=job['assets'],
                        script_owner=clip,sha256=checksum(directory/job_id/'video.mp4'),**result)
                    atomic_json(directory/job_id/'variant.json',take)
                    if not any(t['id']==job_id for t in record.setdefault('takes',[])): record['takes'].append(take)
                    message='Alternative saved. Preview its motion against the shared script.'
                record['job'].update(state='complete',progress=message);self.folders.write(state)
        except BaseException as error:
            live=self.folders.read(folder)['variants']['clips'][clip]['job']
            if live['id']==job_id:
                self.update(folder,clip,job_id,state='stopped' if isinstance(error,InterruptedError) or live.get('cancel') else 'error',progress=str(error)[:700] or 'Generation interrupted.')
            raise
        return self.read(folder,clip)
