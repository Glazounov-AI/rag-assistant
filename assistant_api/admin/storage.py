"""Opt-in persistent sources; never modify packaged sources."""
import shutil
import tempfile
from pathlib import Path


def seed(source, target):
    source, target = Path(source), Path(target)
    if target.exists():
        if not target.is_dir():
            raise ValueError('Invalid persistent source')
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        payload = Path(tmp) / 'payload'
        shutil.copytree(source, payload)
        payload.rename(target)
    return target


def configure(settings, root):
    root = Path(root)
    for mode, entry in settings.items():
        entry['data_dir'] = seed(entry['data_dir'], root / 'documents' / mode)

def persistent_profiles(source, root, kind):
    if not source:
        return source
    target = Path(root) / 'profiles' / kind
    validate_profile_tree(target if target.exists() else source)
    return str(seed(source, target))


def validate_profile_tree(source):
    """Reject references escaping the copied profile tree."""
    import json
    root = Path(source).resolve()
    for manifest in root.glob('*.json'):
        data = json.loads(manifest.read_text(encoding='utf-8-sig'))
        for key in ('data_dir', 'prompt_file', 'schema_file'):
            if key in data:
                value = Path(data[key])
                if value.is_absolute() or not (root / value).resolve().is_relative_to(root):
                    raise ValueError('Profile reference outside persistent tree')
    if any(p.is_symlink() for p in root.rglob('*')):
        raise ValueError('Symlink in profile tree')
