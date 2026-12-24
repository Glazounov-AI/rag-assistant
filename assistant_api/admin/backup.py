"""Offline local backup/restore. All writers must be stopped before use."""
import argparse
import hashlib
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
from admin.process_lock import ProcessLock


def inventory(root):
    result = {}
    for p in sorted(root.rglob('*')):
        if p.is_symlink() or getattr(p, 'is_junction', lambda: False)():
            raise ValueError('Linked paths are not supported')
        if p.is_dir():
            continue
        if not p.is_file():
            raise ValueError('Unsupported file type')
        with p.open('rb') as f:
            result[p.relative_to(root).as_posix()] = hashlib.file_digest(f, 'sha256').hexdigest()
    return result


def distinct(a, b):
    if a == b or a.is_relative_to(b) or b.is_relative_to(a):
        raise ValueError('Source and destination overlap')


def transfer(source, destination, restore=False):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    distinct(source, destination)
    if not source.is_dir() or destination.exists():
        raise ValueError('Source must exist and destination must be new')
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = None
    if not restore:
        if not (source/'db').is_dir() or not (source/'rag').is_dir():
            raise ValueError('Expected isolated data root containing db and rag')
        lock = ProcessLock(source/'db/admin/owner.lock')
        lock.acquire()
    try:
        payload = source/'payload' if restore else source
        expected = json.loads((source/'manifest.json').read_text()) if restore else inventory(payload)
        if inventory(payload) != expected:
            raise ValueError('Source checksum mismatch')
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            stage = Path(tmp)/'stage'
            target = stage if restore else stage/'payload'
            shutil.copytree(payload, target)
            if inventory(target) != expected or inventory(payload) != expected:
                raise ValueError('Copy verification failed')
            if restore:
                admin_db = target / 'db' / 'admin' / 'admin.db'
                if admin_db.is_file():
                    with sqlite3.connect(admin_db) as db:
                        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone():
                            db.execute('DELETE FROM sessions')
            if not restore:
                (stage/'manifest.json').write_text(json.dumps(expected, indent=2), encoding='utf-8')
            if destination.exists():
                raise FileExistsError(destination)
            stage.rename(destination)
    finally:
        if lock:
            lock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['backup','restore'])
    parser.add_argument('source')
    parser.add_argument('destination')
    parser.add_argument('--offline-confirmed', action='store_true', required=True)
    args = parser.parse_args()
    transfer(args.source, args.destination, args.operation == 'restore')
    print('OFFLINE COPY VERIFIED')


if __name__ == '__main__':
    main()
