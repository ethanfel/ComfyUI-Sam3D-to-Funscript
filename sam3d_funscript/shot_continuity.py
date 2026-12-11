"""Resolve a disputed shot boundary before automatic motion tracking."""
import base64
from fractions import Fraction
import io
import json

from PIL import Image

from .scene_cuts import detect_cuts, small_frames
from .vllm_client import Unavailable, completion


def check_shot(info, region, root, options, check, progress, request=None):
    start, end = region['start_ms'], region['end_ms']
    trimmed = {**info, 'start': str(Fraction(str(start)) / 1000), 'end_ms': end}
    progress('Checking the reported shot change against the source video…')
    cuts = detect_cuts(trimmed, root / 'shot-checks', 'high', interrupt=check)
    if cuts['times_ms']:
        return {'status': 'cut', 'cut_times_ms': cuts['times_ms'],
                'reason': 'The source cut detector found a boundary inside this region.'}

    # Show the beginning and the actual last frame, even on variable-frame-rate media.
    content = []
    next_sample = 0
    last = None

    def add(at, frame):
        thumb = Image.fromarray(frame[:, :, ::-1])
        buf = io.BytesIO()
        thumb.save(buf, format='JPEG', quality=85)
        encoded = base64.b64encode(buf.getvalue()).decode('ascii')
        content.extend([{'type': 'text', 'text': f'{at / 1000:.3f} s'},
                        {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + encoded}}])

    last_added = None
    for at, frame in small_frames(trimmed, check):
        last = at, frame
        if next_sample < 6 and at >= start + (end - start) * next_sample / 6:
            add(at, frame)
            last_added = at
            next_sample += 1
    if last and last[0] != last_added:
        add(*last)
    if len(content) < 6:
        return {'status': 'uncertain', 'reason': 'Too few distinct source frames to verify continuity.'}
    instructions = (
        'Decide whether these timestamped frames belong to one continuous camera shot. They are in time order '
        'from the same video region. Compare background geometry, viewpoint, subjects and their motion. '
        'Subject movement, a pan, changing poses and temporary occlusion can occur within one shot. '
        'Use cut for a change of view caused by an edit. Use uncertain if continuity cannot be established. '
        'Return a JSON object with status (continuous, cut, or uncertain) and a short reason giving visible evidence.')
    payload = dict(messages=[dict(role='system', content=instructions), dict(role='user', content=content)],
                   temperature=0, max_tokens=300, response_format={'type': 'json_object'},
                   chat_template_kwargs={'enable_thinking': False})
    try:
        response = request(payload) if request is not None else completion(options, payload, check, progress)
        message = json.loads(response['choices'][0]['message']['content'])
        if isinstance(message, dict) and message.get('status') in ('continuous', 'cut', 'uncertain'):
            reason = message.get('reason')
            if isinstance(reason, str) and reason.strip():
                return {'status': message['status'], 'reason': reason.strip()[:500]}
    except (Unavailable, OSError, ValueError, TypeError, KeyError, IndexError):
        check()
    return {'status': 'uncertain', 'retryable': True, 'reason': 'The source-only continuity check was inconclusive.'}
