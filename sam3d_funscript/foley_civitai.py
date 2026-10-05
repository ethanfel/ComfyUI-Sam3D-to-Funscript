"""Read-only Civitai prompt examples; credentials never enter tool results."""
import json
import time
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError

from .civitai_library import CivitaiLibrary, SITES, fetch_json, video_id
from .civitai_metadata import source_tags
from .foley_examples import is_h3, tag_names


class CivitaiExamples:
    def __init__(self, root, context):
        self.library = CivitaiLibrary(root)
        self.site = context.get('site') if context.get('site') in SITES else 'civitai.com'
        self.tags = {tag_names([tag])[0]:tag['id'] for tag in source_tags(context.get('civitai_tags')) if tag_names([tag])}
        self.examples = {}
        self.pages = {}

    def request(self, path, params, check):
        check()
        # All paths are internal constants; a tool may supply neither a host
        # nor a URL. The browser's saved token stays on the Python side.
        for attempt in range(2):
            try:
                data = fetch_json(f'https://{self.site}{path}?'+urlencode(params), self.library.token())
                break
            except ValueError as error:
                cause = error.__cause__
                if attempt or not isinstance(cause,HTTPError) or cause.code not in (429,500,502,503,504):
                    raise URLError('Civitai prompt search is unavailable.') from error
                delay = cause.headers.get('Retry-After','2') if cause.headers else '2'
                delay = min(5,int(delay)) if delay.isdigit() else 2
                deadline = time.monotonic()+delay
                while time.monotonic()<deadline:
                    check(); time.sleep(min(.1,max(0,deadline-time.monotonic())))
                check()
        check()
        if not isinstance(data, dict): raise ValueError('Unexpected Civitai response.')
        return data

    def search(self, tags, cursor, check):
        ids = []; unresolved = []
        for tag in tags:
            if tag not in self.tags:
                params = dict(query=tag, entityType=['Image'], limit=20, page=1, nsfwLevel=31)
                data = self.request('/api/trpc/tag.getAll', {'input':json.dumps({'json':params})}, check)
                data = data.get('result', {}).get('data', {})
                if isinstance(data, dict): data = data.get('json', data)
                rows = source_tags(data.get('items')) if isinstance(data, dict) else []
                for row in rows:
                    names = tag_names([row])
                    if names: self.tags[names[0]] = row['id']
            if tag in self.tags: ids.append(self.tags[tag])
            else: unresolved.append(tag)
        if not ids: return dict(items=[], unresolved_tags=unresolved, next_cursor=None)
        signature = tuple(sorted(ids))
        if cursor and self.pages.get(cursor) != signature: raise ValueError('Use the next cursor returned for these tags.')
        params = dict(type='video', baseModels='MiniMax H3', tags=','.join(ids), withTags='true',
                      withMeta='true', flatMeta='true',
                      limit=60, period='AllTime', sort='Most Reactions', browsingLevel=31)
        if cursor: params['cursor'] = cursor
        data = self.request('/api/v1/images', params, check)
        items = []
        if not isinstance(data.get('items'), list): raise URLError('Unexpected Civitai search response.')
        for raw in data['items'][:60]:
            if not isinstance(raw, dict) or raw.get('type') != 'video': continue
            meta = raw.get('meta') if isinstance(raw.get('meta'), dict) else {}
            base = raw.get('baseModel') or meta.get('baseModel')
            prompt = meta.get('prompt')
            if not is_h3(base) or not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 24000: continue
            try: identifier = video_id(raw['id'])
            except (ValueError, KeyError): continue
            stats = raw.get('stats') if isinstance(raw.get('stats'), dict) else {}
            reactions = {key:stats[key] for key in ('likeCount','heartCount','commentCount','laughCount')
                         if type(stats.get(key)) is int and stats[key] >= 0}
            item = dict(id='civitai:'+identifier, source='civitai', prompt=prompt, prompt_excerpt=prompt[:800],
                prompt_length=len(prompt), tags=tag_names(raw.get('tags')), media={'type':'video'},
                model=dict(name='MiniMax H3', base_model=base),
                ranking=dict(score=reactions.get('likeCount',0)+reactions.get('heartCount',0),
                             method='likes_plus_hearts', reactions=reactions, quality_guaranteed=False),
                provenance=dict(image_id=identifier, creator=raw.get('username'), source_url=f'https://{self.site}/images/{identifier}'),
                generation={k:meta[k] for k in ('steps','sampler','cfgScale','seed') if k in meta})
            versions = raw.get('modelVersionIds')
            if isinstance(versions,list):
                item['model']['version_ids'] = [v for v in versions[:30] if type(v) is int and v>0]
            self.examples[item['id']] = item
            items.append(item)
        metadata = data.get('metadata') or {}
        next_cursor = metadata.get('nextCursor')
        if isinstance(next_cursor, (str, int)) and len(str(next_cursor)) <= 500:
            next_cursor = str(next_cursor); self.pages[next_cursor] = signature
        else: next_cursor = None
        return dict(items=items, unresolved_tags=unresolved, next_cursor=next_cursor,
                    candidates_scanned=len(data.get('items', [])))

    def get(self, identifier):
        if identifier not in self.examples: raise ValueError('Choose a returned Civitai example.')
        return self.examples[identifier]
