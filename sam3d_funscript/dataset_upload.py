"""User-triggered uploads, independent of the ComfyUI processing queue."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from datetime import datetime, timezone

from .folder_store import FolderStore
from .processing_store import PlanConflict
from .public_dataset import build_dataset, publish_dataset, validate_category
from .encrypted_dataset import crypto_available, validate_key, encrypt_snapshot, decrypt_snapshot, publish_encrypted_dataset
from .encrypted_sync import sync_snapshot
from .reference import atomic_json
from .dataset_privacy import protected_categories, protect_category


LOCK = threading.RLock()
RUNNING = set()
ACTIVE = ('building', 'scanning', 'encrypting', 'verifying', 'uploading')


def credentials():
    try:
        from huggingface_hub import get_token
        return dict(available=True, authenticated=bool(get_token()))
    except ImportError:
        return dict(available=False, authenticated=False)


class DatasetUpload:
    def __init__(self, root):
        self.store = FolderStore(root)
        self.directory = self.store.root / 'dataset_uploads'

    def path(self, folder):
        self.store.path(folder)  # Validate the workspace ID before using it as a filename.
        return self.directory / (folder + '.json')

    def _read(self, folder):
        path = self.path(folder)
        state = json.loads(path.read_text()) if path.is_file() else dict(
            repo='', job=dict(stage='idle'), last_upload=None)
        # Older saved settings must not force approved results back to drafts.
        state['use_folder_approval'] = True
        return state

    def read(self, folder):
        workspace = self.store.read(folder)
        root = Path(workspace['root'])
        categories = set()
        if root.is_dir():
            for path in root.iterdir():
                if path.is_dir() and not path.is_symlink():
                    try:
                        categories.add(validate_category(path.name))
                    except ValueError:
                        pass
        for record in workspace.get('civitai', {}).values():
            category = record.get('category')
            if isinstance(category, str) and record.get('state') != 'rejected':
                try:
                    categories.add(validate_category(category.split('/')[0]))
                except ValueError:
                    pass
        for record in workspace.get('foley', {}).get('clips', {}).values():
            for take in record.get('takes', []):
                for path in take.get('category_paths', []):
                    try:
                        categories.add(validate_category(path.split('/')[0]))
                    except (ValueError, AttributeError):
                        pass
        for decision in workspace.get('decisions', {}).values():
            for path in decision.get('category_paths', []):
                categories.add(validate_category(path.split('/')[0]))
        with LOCK:
            state = self._read(folder)
            if state['job']['stage'] in ACTIVE and (str(self.store.root), folder) not in RUNNING:
                error = ('ComfyUI restarted during the simulation. Enter your key to simulate again.'
                         if state['job'].get('simulate') else
                         'ComfyUI restarted during the upload. Check the dataset before retrying.')
                state['job'] = {**state['job'], 'stage': 'interrupted', 'error': error}
            return {**state, **credentials(), 'video_metadata': True,
                    'encryption_supported': True, 'encryption_available': crypto_available(),
                    'encrypted_video_uploads': workspace.get('kind') != 'h3',
                    'combined_uploads': workspace.get('kind') != 'h3', 'incremental_scripts': True,
                    'dataset_cleanup': workspace.get('kind') != 'h3',
                    'protected_categories': protected_categories(self.store.root, folder),
                    'categories': sorted(categories),
                    'busy': any(root == str(self.store.root) for root, _ in RUNNING)}

    def start(self, folder, repo, *, encrypted=False, category=None, encryption_key=None, simulate=False, videos=False, include_videos=False, cleanup=None, cleanup_token=None):
        if cleanup is not None:
            if cleanup not in ('preview', 'apply') or any((encrypted, category is not None, simulate, videos, include_videos)):
                raise ValueError('Cleanup is a separate action for the whole library.')
            if cleanup == 'apply' and (not isinstance(cleanup_token, str) or len(cleanup_token) != 64):
                raise ValueError('Preview cleanup before applying it.')
        elif cleanup_token is not None:
            raise ValueError('A cleanup preview token requires the cleanup action.')
        if any(type(value) is not bool for value in (encrypted, simulate, videos, include_videos)):
            raise ValueError('Encryption and simulation options must be true or false.')
        if include_videos and (videos or simulate):
            raise ValueError('Choose combined sync or a separate local check.')
        if videos and (not encrypted or category is not None):
            raise ValueError('Video uploads are always encrypted and include all categories.')
        if encrypted:
            if not videos: validate_category(category)
        elif category is not None or simulate:
            raise ValueError('Choose encrypted mode to select a category or simulate encryption.')
        if encrypted or include_videos or cleanup:
            validate_key(encryption_key)
        elif encryption_key is not None:
            raise ValueError('Choose encrypted mode to select a category or simulate encryption.')
        auth = credentials()
        if not simulate and not auth['available']:
            raise ValueError('Install huggingface_hub in the ComfyUI Python environment, then retry.')
        if not simulate:
            from huggingface_hub.utils import validate_repo_id
            if not isinstance(repo, str):
                raise ValueError('Enter a Hugging Face repository as account/dataset.')
            repo = repo.strip()
            validate_repo_id(repo)
            if repo.count('/') != 1:
                raise ValueError('Use account/dataset, for example your-account/your-dataset.')
            if not auth['authenticated']:
                raise ValueError('Sign in on the ComfyUI server with hf auth login, or set HF_TOKEN, then retry.')
        workspace = self.store.read(folder)
        if (videos or include_videos or cleanup) and workspace.get('kind') == 'h3':
            raise ValueError('Video backup is available in Folder workspaces.')
        if encrypted and not videos and category not in self.read(folder)['categories']:
            raise ValueError('The selected main category is unavailable. Refresh categories and choose again.')
        with LOCK:
            if any(root == str(self.store.root) for root, _ in RUNNING):
                raise PlanConflict('A dataset upload is already running. Wait for it to finish.')
            state = self._read(folder)
            if not simulate:
                state['repo'] = repo
            if not videos and not cleanup:
                if encrypted and not simulate:
                    protect_category(self.store.root, folder, category)
                state['metadata_encrypted'] = encrypted
                state['metadata_category'] = category
            state.update(job=dict(stage='building', repo=None if simulate else repo,
                                  encrypted=encrypted, category=category, simulate=simulate,
                                  videos=videos, combined=include_videos, phase='scripts' if include_videos else None,
                                  cleanup=cleanup,
                                  started_at=datetime.now(timezone.utc).isoformat()))
            self.directory.mkdir(parents=True, exist_ok=True)
            atomic_json(self.path(folder), state)
            key = (str(self.store.root), folder)
            RUNNING.add(key)
            try:
                threading.Thread(target=self.run, args=(folder, repo),
                                 kwargs=dict(encrypted=encrypted, category=category, encryption_key=encryption_key, simulate=simulate,
                                             **({'videos': True} if videos else {}), **({'include_videos':True} if include_videos else {}),
                                             **({'cleanup':cleanup, 'cleanup_token':cleanup_token} if cleanup else {})),
                                 daemon=True, name='s3f-dataset-upload').start()
            except Exception:
                RUNNING.discard(key)
                state['job'] = dict(stage='error', error='Could not start the upload worker.')
                atomic_json(self.path(folder), state)
                raise
            return self.read(folder)

    def run(self, folder, repo, *, encrypted=False, category=None, encryption_key=None, simulate=False, videos=False, include_videos=False, cleanup=None, cleanup_token=None):
        def update(**fields):
            with LOCK:
                state = self._read(folder)
                state['job'].update(fields)
                if fields.get('stage') == 'complete':
                    state['last_upload'] = copy.deepcopy(state['job'])
                atomic_json(self.path(folder), state)

        try:
            with tempfile.TemporaryDirectory(prefix='snapshot-', dir=self.directory) as temporary:
                if cleanup:
                    from .dataset_cleanup import cleanup_dataset
                    receipts = self.directory / (folder+'-videos-'+hashlib.sha256(repo.encode()).hexdigest()[:20]+'.json')
                    result = cleanup_dataset(self.store, folder, repo, encryption_key, temporary, receipts, update,
                                             token=cleanup_token if cleanup == 'apply' else None)
                    update(stage='cleaned' if cleanup == 'apply' else 'cleanup_ready', result=result,
                           finished_at=datetime.now(timezone.utc).isoformat())
                    return
                script_result = None
                if not videos:
                    snapshot = Path(temporary) / 'dataset'
                    options = dict(category=category) if encrypted else {}
                    result = build_dataset(self.store.root, snapshot, folders=[folder], use_folder_approval=True, **options)
                    summary = {key: value for key, value in result.items() if key != 'skipped'}
                    if not result['videos'] and not snapshot.is_dir():
                        if not include_videos:
                            update(stage='empty', summary=summary, error='No eligible videos with Civitai IDs were found. Nothing was uploaded.')
                            return
                        script_result = {**summary, 'uploaded_files':0, 'unchanged_files':0}
                    elif encrypted and simulate:
                        update(stage='encrypting', summary=summary)
                        encrypted_path = Path(temporary) / 'encrypted'
                        bundle = encrypt_snapshot(snapshot, encrypted_path, encryption_key)
                        update(stage='verifying')
                        restored = Path(temporary) / 'verified'
                        decrypt_snapshot(encrypted_path / bundle['bundle'], restored, encryption_key)
                        if (restored / 'manifest.json').read_bytes() != (snapshot / 'manifest.json').read_bytes():
                            raise ValueError('Encryption verification failed.')
                        update(stage='simulated', result={**summary, **bundle}, finished_at=datetime.now(timezone.utc).isoformat())
                        return
                    elif encrypted:
                        update(summary=summary)
                        scope = hashlib.sha256(json.dumps([repo, category]).encode()).hexdigest()[:20]
                        receipts = self.directory / (folder+'-scripts-'+scope+'.json')
                        script_result = {**summary, **sync_snapshot(snapshot, repo, encryption_key, temporary, receipts, update)}
                    else:
                        update(stage='uploading', summary=summary)
                        script_result = publish_dataset(snapshot, repo)
                    if not include_videos:
                        update(stage='complete', result=script_result, finished_at=datetime.now(timezone.utc).isoformat())
                        return
                    if not encrypted:
                        # The one-button sync includes protected metadata only in encrypted bundles.
                        private_results = []
                        for number, protected in enumerate(protected_categories(self.store.root, folder)):
                            private_snapshot = Path(temporary) / ('private-'+str(number))
                            private_summary = build_dataset(self.store.root, private_snapshot, folders=[folder],
                                use_folder_approval=True, category=protected)
                            if not private_summary['videos']: continue
                            scope = hashlib.sha256(json.dumps([repo, protected]).encode()).hexdigest()[:20]
                            receipts = self.directory / (folder+'-scripts-'+scope+'.json')
                            private_work = Path(temporary) / ('private-work-'+str(number)); private_work.mkdir()
                            private_results.append(dict(category=protected, **sync_snapshot(private_snapshot, repo,
                                encryption_key, private_work, receipts, update)))
                        if private_results: script_result['encrypted_categories'] = private_results
                    update(script_result=script_result, phase='videos', summary=None)
                if videos or include_videos:
                    if videos and (not encrypted or category is not None):
                        raise ValueError('Video uploads are always encrypted and include all categories.')
                    from .encrypted_videos import upload_videos
                    receipts = self.directory / (folder+'-videos-'+hashlib.sha256((repo or '').encode()).hexdigest()[:20]+'.json')
                    result = upload_videos(self.store, folder, repo, encryption_key, temporary, receipts, update, simulate=simulate)
                    if include_videos:
                        result['script_result'] = script_result
                        if not result.get('commit') and script_result.get('commit'): result['commit'] = script_result['commit']
                    stage = 'empty' if not result['video_files'] and not (script_result or {}).get('videos') else 'simulated' if simulate else 'complete'
                    update(stage=stage, result=result, finished_at=datetime.now(timezone.utc).isoformat(),
                           **({'error':'No videos are available in this library.'} if stage == 'empty' else {}))
                    return
        except Exception as error:
            message = str(error)
            if encryption_key:
                message = message.replace(encryption_key, '[redacted]')
            update(stage='error', error=message)
        finally:
            with LOCK:
                RUNNING.discard((str(self.store.root), folder))
