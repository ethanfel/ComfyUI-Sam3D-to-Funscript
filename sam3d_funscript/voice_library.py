"""Private HF voice previews: pinned downloads, local credentials and lazy caching."""
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import threading

from .reference import atomic_json

REPO = 'ethanfel/private-voice-library'
PREFIX = 'curated'
ENDPOINT = 'https://huggingface.co'
LOCK = threading.RLock()


def credential_path():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'sam3d-funscript'/'voice-library-token'


def digest(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def voice_key(voice):
    # Stable across catalogue reordering and updated recordings, and distinct
    # even when two approved previews belong to the same model ID.
    return hashlib.sha256(voice['path'].encode()).hexdigest()[:32]


def audio_path(value):
    if not isinstance(value, str): raise ValueError('Invalid voice preview path.')
    path = PurePosixPath(value)
    if (path.is_absolute() or '..' in path.parts or '\\' in value or
            len(path.parts) < 2 or path.parts[0] != 'previews' or
            path.suffix.lower() not in ('.mp3', '.wav', '.flac', '.ogg', '.m4a')):
        raise ValueError('Invalid voice preview path.')
    return str(path)


def catalog_entries(catalog, revision):
    if not isinstance(revision, str) or not re.fullmatch(r'[a-f0-9]{40}', revision):
        raise ValueError('Voice library returned an invalid revision.')
    if not isinstance(catalog, dict) or not isinstance(catalog.get('voices'), list):
        raise ValueError('Voice library catalogue has no voices.')
    result = []; seen = set()
    for item in catalog['voices']:
        if not isinstance(item, dict) or item.get('decision') != 'keep': continue
        path = audio_path(item.get('preview_file'))
        sha = item.get('audio_metrics', {}).get('file_sha256')
        if not isinstance(sha, str) or not re.fullmatch(r'[a-f0-9]{64}', sha):
            raise ValueError('An approved voice preview is missing its checksum.')
        duration = item.get('duration_seconds')
        if type(duration) not in (int, float) or not math.isfinite(duration) or not 0 < duration <= 60:
            raise ValueError('An approved voice preview has an invalid duration.')
        if path in seen: continue
        seen.add(path)
        result.append(dict(id=str(item.get('model_id', sha))[:100], name=str(item.get('name', path))[:300],
            language=str(item.get('language', 'Unspecified'))[:100], duration_seconds=duration,
            path=f'{PREFIX}/{path}', sha256=sha, repo=REPO, revision=revision))
    if not result: raise ValueError('No approved voice previews were found in the catalogue.')
    return result


class VoiceLibrary:
    def __init__(self, root, token_path=None):
        self.root = Path(root)
        self.token_path = Path(token_path) if token_path is not None else credential_path()

    def token(self):
        if self.token_path.is_file(): return self.token_path.read_text().strip()
        from huggingface_hub import get_token
        return get_token()

    def index(self):
        try: return json.loads((self.root/'index.json').read_text())
        except (OSError, ValueError): return {}

    def status(self):
        data = self.index()
        try: auth = 'saved' if self.token_path.is_file() else 'existing' if self.token() else 'missing'
        except (ImportError, OSError): auth = 'missing'
        voices = [dict(key=voice_key(voice), **{key:voice[key] for key in ('id','name','language','duration_seconds')})
                  for voice in data.get('voices', [])]
        return dict(repo=REPO, count=len(voices), revision=data.get('revision'), auth=auth, voices=voices)

    def selected(self, key):
        if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{32}', key):
            raise ValueError('Choose a voice from the catalogue.')
        voice = next((voice for voice in self.index().get('voices', []) if voice_key(voice) == key), None)
        if voice is None: raise ValueError('The selected voice is unavailable. Refresh the catalogue and choose a voice.')
        return dict(voice)

    def save_token(self, value):
        # Dedicated credential: never replace HF's global login or put it in jobs.
        if not isinstance(value, str) or len(value) > 1000 or not re.fullmatch(r'hf_[A-Za-z0-9]+', value.strip()):
            raise ValueError('Enter a Hugging Face access token with read access to the voice library.')
        with LOCK:
            self.token_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, temporary = tempfile.mkstemp(prefix='.voice-token-', dir=self.token_path.parent)
            try:
                with os.fdopen(fd, 'w') as handle:
                    handle.write(value.strip()); handle.flush(); os.fsync(handle.fileno())
                os.replace(temporary, self.token_path)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return self.status()

    def forget_token(self):
        with LOCK: self.token_path.unlink(missing_ok=True)
        return self.status()

    def _download(self, filename, revision):
        from huggingface_hub import hf_hub_download
        token = self.token()
        if not token: raise ValueError('Save an HF read token in Voice library to access the private catalogue.')
        try:
            return Path(hf_hub_download(REPO, filename, repo_type='dataset', revision=revision,
                token=token, endpoint=ENDPOINT, cache_dir=str(self.root/'hf-cache')))
        except Exception:
            # SDK exceptions may contain request headers/URLs. Never return them.
            raise ValueError('Could not download the private voice library file. Check the HF read token and connection, then retry.') from None

    def refresh(self):
        from huggingface_hub import HfApi
        with LOCK:
            token = self.token()
            if not token: raise ValueError('Save an HF read token in Voice library to access the private catalogue.')
            try: revision = HfApi(endpoint=ENDPOINT, token=token).repo_info(REPO, repo_type='dataset', timeout=20).sha
            except Exception:
                raise ValueError('Could not open the private voice library. Check the HF read token and connection, then retry.') from None
            if not re.fullmatch(r'[a-f0-9]{40}', revision or ''): raise ValueError('Invalid voice library revision.')
            path = self._download(f'{PREFIX}/catalog.json', revision)
            if path.stat().st_size > 20_000_000: raise ValueError('The voice catalogue is too large.')
            try: voices = catalog_entries(json.loads(path.read_text()), revision)
            except (KeyError, TypeError, AttributeError, json.JSONDecodeError):
                raise ValueError('The voice catalogue format is invalid.') from None
            self.root.mkdir(parents=True, exist_ok=True)
            atomic_json(self.root/'index.json', dict(revision=revision, voices=voices))
            return self.status()

    def choose(self, request_id):
        with LOCK:
            data = self.index()
            if not data.get('voices'): self.refresh(); data = self.index()
            # UUIDs give independent choices. Persist the result on the job before
            # downloading so a retry keeps it even if the catalogue later changes.
            number = int(hashlib.sha256(request_id.encode()).hexdigest(), 16)
            return dict(data['voices'][number % len(data['voices'])])

    def audio(self, voice, check=lambda: None):
        if voice.get('repo') != REPO or not re.fullmatch(r'[a-f0-9]{40}', voice.get('revision', '')):
            raise ValueError('Invalid saved voice reference.')
        path = voice.get('path', '')
        if not path.startswith(PREFIX+'/') or PREFIX+'/'+audio_path(path[len(PREFIX)+1:]) != path:
            raise ValueError('Invalid saved voice preview path.')
        sha = voice.get('sha256', '')
        if not re.fullmatch(r'[a-f0-9]{64}', sha): raise ValueError('Invalid saved voice checksum.')
        check()
        with LOCK:
            target = self.root/'audio'/(sha+PurePosixPath(path).suffix)
            if target.is_file() and digest(target) == sha: return target
            downloaded = self._download(path, voice['revision']); check()
            if downloaded.stat().st_size > 25_000_000 or digest(downloaded) != sha:
                raise ValueError('Voice preview checksum does not match the approved catalogue sample.')
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix='.voice-', dir=target.parent)
            try:
                with os.fdopen(fd, 'wb') as output: output.write(downloaded.read_bytes())
                check(); os.replace(temporary, target)
            finally: Path(temporary).unlink(missing_ok=True)
            return target
