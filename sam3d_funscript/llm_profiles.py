"""Named prompt backends. Model identity always includes its endpoint."""
FABLE = dict(id='fable', label='Fable', base_url='http://192.168.1.12:8000/v1',
             llm_model='qwen3.8-27b-twin-turbo-ultra')
TURBO = dict(id='turbo_brilliance', label='Turbo Brilliance — Flash-Next',
             base_url='http://192.168.1.12:18000/v1',
             llm_model='qwen3.8-flash-next-turbo-brilliance', context_limit=262144)
QWEN4 = dict(id='qwen4_fp8', label='Qwen4 35B-A3B FP8', base_url='http://192.168.1.12:18004/v1',
             llm_model='Qwen/Qwen4-35B-A3B-FP8', context_limit=262144)
PROFILES = (FABLE, TURBO, QWEN4)
SAMPLING = dict(temperature=.7, top_p=.95, top_k=20, min_p=0,
                presence_penalty=0, frequency_penalty=0, repetition_penalty=1)
CONNECTION_KEYS = ('base_url', 'llm_model', 'fallback_enabled', 'force_local',
                   'fallback_base_url', 'fallback_model', 'enable_thinking')


def profile_for(url, model=None):
    return next((p for p in PROFILES if p['base_url'] == url.rstrip('/') and
                 (model is None or p['llm_model'] == model)), None)


def request_body(url, model, payload, options):
    """Do not change prompts, output limits, tools or structured-output schemas."""
    body = {**payload, 'model': model}
    profile = profile_for(url, model)
    if profile is TURBO:
        body.update(SAMPLING)
        for key in ('max_tokens', 'max_completion_tokens'):
            if key in body and (type(body[key]) is not int or not 0 < body[key] < TURBO['context_limit']):
                raise ValueError('Turbo output tokens must leave room for input within 262144 tokens.')
    if model == QWEN4['llm_model']:
        template = dict(body.get('chat_template_kwargs', {}))
        legacy = template.pop('enable_thinking', False)
        if 'enable_thinking' in options or 'reasoning_effort' not in template:
            enabled = options.get('enable_thinking', legacy)
            if type(enabled) is not bool: raise ValueError('Thinking must be on or off.')
            template['reasoning_effort'] = 'low' if enabled else 'off'
        body['chat_template_kwargs'] = template
    elif 'enable_thinking' in options or profile is TURBO:
        enabled = options.get('enable_thinking', False)
        if type(enabled) is not bool: raise ValueError('Thinking must be on or off.')
        body['chat_template_kwargs'] = {**body.get('chat_template_kwargs', {}), 'enable_thinking': enabled}
    return body
