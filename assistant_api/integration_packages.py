"""Trusted local integration packages; installation is offline and explicit."""
import argparse
import hashlib
import json
import os
import subprocess
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def safe_name(name):
    p = PurePosixPath(name)
    if not name or '\\' in name or ':' in name or p.is_absolute() or any(x in ('', '.', '..') for x in name.split('/')):
        raise ValueError('Unsafe package path')
    return p


def validate(root):
    root = Path(root)
    if root.is_symlink() or any(p.is_symlink() for p in root.rglob('*')):
        raise ValueError('Symlinks forbidden')
    m = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    if set(m) != {'format_version','package_id','package_version','retrieval_profiles','generation_profiles','files'} or type(m['format_version']) is not int or m['format_version'] != 1:
        raise ValueError('Invalid manifest')
    if not re.fullmatch(r'[a-z][a-z0-9-]{1,63}', m['package_id']) or not re.fullmatch(r'\d+\.\d+\.\d+', m['package_version']):
        raise ValueError('Invalid package identity')
    files = {p.relative_to(root).as_posix(): digest(p) for p in root.rglob('*') if p.is_file() and p != root / 'manifest.json'}
    if files != m['files']:
        raise ValueError('Package checksum or file inventory mismatch')
    for key, fields in [('retrieval_profiles', ('data_dir','prompt_file')), ('generation_profiles', ('prompt_file','schema_file'))]:
        directory = m[key]
        if directory is None:
            continue
        folder = root / safe_name(directory)
        if not folder.is_dir():
            raise ValueError('Missing profile directory')
        for path in folder.glob('*.json'):
            profile = json.loads(path.read_text(encoding='utf-8-sig'))
            for field in fields:
                value = profile[field]
                if Path(value).is_absolute() or '\\' in value or ':' in value or not (folder / value).resolve().is_relative_to(root.resolve()):
                    raise ValueError('Profile path outside package')
    return m


def packages(directory):
    if not directory:
        return []
    root = Path(directory)
    if not root.is_dir():
        raise ValueError('Package directory missing')
    result = []
    for path in sorted(root.iterdir()):
        if path.name.startswith('.'):
            continue
        if not path.is_dir():
            raise ValueError('Unexpected package entry')
        m = validate(path)
        if path.name != m['package_id']:
            raise ValueError('Package directory identity mismatch')
        result.append((path, m))
    return result


def retrieval(directory, existing):
    from profiles import load_profiles
    result = dict(existing)
    for root, m in packages(directory):
        if m['retrieval_profiles'] is not None:
            result.update(load_profiles(root / m['retrieval_profiles'], result))
    return result


def generation(directory, existing):
    from generation_profiles import load_generation_profiles
    result = dict(existing)
    for root, m in packages(directory):
        if m['generation_profiles'] is not None:
            new = load_generation_profiles(root / m['generation_profiles'])
            if result.keys() & new.keys():
                raise ValueError('Duplicate generation profile across packages')
            result.update(new)
    return result


def install(archive, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.install-', dir=directory) as tmp:
        root = Path(tmp) / 'payload'
        root.mkdir()
        with zipfile.ZipFile(archive) as z:
            seen = set()
            infos = z.infolist()
            if len(infos) > 10000 or sum(i.file_size for i in infos) > 256 * 1024**2:
                raise ValueError('Package too large')
            for info in infos:
                name = safe_name(info.filename)
                if str(name).casefold() in seen or info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError('Invalid ZIP entry')
                seen.add(str(name).casefold())
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, target.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
        m = validate(root)
        target = directory / m['package_id']
        if target.exists() or target.is_symlink():
            raise ValueError('Package already installed; explicit removal required')
        # Validate against installed profiles and reserved built-in modes/collections.
        from profiles import load_profiles
        from generation_profiles import load_generation_profiles
        current = retrieval(directory, {'default': {'collection':'default'}})
        gen = generation(directory, {})
        if m['retrieval_profiles'] is not None:
            load_profiles(root / m['retrieval_profiles'], current)
        if m['generation_profiles'] is not None and gen.keys() & load_generation_profiles(root / m['generation_profiles']).keys():
            raise ValueError('Duplicate generation profile')
        # TemporaryDirectory uses a private ACL on Windows (Python 3.13+).
        # Reset the payload to inherit the destination parent ACL after moving.
        # On POSIX normalize permissions independently of the caller's umask.
        if os.name != 'nt':
            for path in [root, *root.rglob('*')]:
                path.chmod(0o755 if path.is_dir() else 0o644)
        root.rename(target)
        if os.name == 'nt':
            try:
                subprocess.run(['icacls', str(target), '/reset', '/T', '/Q'],
                               check=True, capture_output=True)
            except (OSError, subprocess.CalledProcessError):
                shutil.rmtree(target)
                raise RuntimeError('Cannot inherit package directory permissions') from None
        return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install','verify'])
    parser.add_argument('path')
    parser.add_argument('--directory', default='packages')
    args = parser.parse_args()
    if args.action == 'install':
        print(install(args.path, args.directory))
    else:
        print(validate(Path(args.path))['package_id'])
