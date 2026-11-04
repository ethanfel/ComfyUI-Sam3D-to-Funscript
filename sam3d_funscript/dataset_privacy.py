"""Persistent local category privacy, independent of the last upload mode."""
import json
from pathlib import Path
import re

from .reference import atomic_json

SIDECAR = '.s3f-export-privacy.json'


def policy_path(root, folder):
    if not isinstance(folder, str) or not re.fullmatch(r'[a-f0-9]{16,64}', folder):
        raise ValueError('Invalid folder identity.')
    return Path(root) / 'dataset_privacy' / (folder + '.json')


def protected_categories(root, folder):
    path = policy_path(root, folder)
    data = json.loads(path.read_text()) if path.exists() else {}
    names = data.get('categories', [])
    if not isinstance(names, list) or any(not isinstance(n, str) or not n.strip() for n in names):
        raise ValueError('Invalid dataset privacy settings. Public export stopped.')
    names = set(names)
    # Recover older saved encrypted selections where they are still available.
    old = Path(root) / 'dataset_uploads' / (folder + '.json')
    if old.exists():
        state = json.loads(old.read_text())
        if state.get('metadata_encrypted') and state.get('metadata_category'):
            names.add(state['metadata_category'])
        for item in (state.get('job') or {}, state.get('last_upload') or {}):
            if item.get('encrypted') and item.get('category') and not item.get('simulate'):
                names.add(item['category'])
    return sorted(names, key=str.casefold)


def protect_category(root, folder, category):
    from .public_dataset import validate_category
    validate_category(category)
    names = set(protected_categories(root, folder)) | {category}
    path = policy_path(root, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, {'categories': sorted(names, key=str.casefold)})


def private_category(path, categories):
    if not isinstance(path, str): return False
    value = path.strip('/').casefold()
    return any(value == c.strip('/').casefold() or value.startswith(c.strip('/').casefold() + '/') for c in categories)


def private_metadata(value, categories):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('category_paths', 'original_category_paths', 'label_category_paths'):
                if any(private_category(p, categories) for p in item or []): return True
            if private_metadata(item, categories): return True
    elif isinstance(value, list):
        return any(private_metadata(item, categories) for item in value)
    return False


def read_export_policy(directory):
    path = Path(directory) / SIDECAR
    if not path.exists(): return {'categories': [], 'video_keys': []}
    value = json.loads(path.read_text())
    if (not isinstance(value, dict) or not isinstance(value.get('categories'), list)
            or any(not isinstance(c, str) or not c.strip() for c in value['categories'])
            or not isinstance(value.get('video_keys'), list)
            or any(not isinstance(k, str) or not re.fullmatch('[a-f0-9]{64}', k) for k in value['video_keys'])):
        raise ValueError('Invalid local export privacy policy. Public upload stopped.')
    return value
