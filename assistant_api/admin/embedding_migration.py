"""Offline, explicitly confirmed embedding rebuild; original collection retained."""
import argparse
import json
import os
import uuid
from pathlib import Path


def apply_migrations(state, settings, managed):
    with state.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS embedding_migrations(mode TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        for row in db.execute('SELECT * FROM embedding_migrations'):
            if row['mode'] not in managed or row['mode'] not in settings:
                raise ValueError('Unknown migrated mode')
            settings[row['mode']].update(json.loads(row['payload']))


def migrate(mode, provider, model, backup_path):
    import config
    from paths import DB_DIR
    from admin.state import State
    from admin.backup import transfer
    from admin.process_lock import ProcessLock
    from admin.sync import preview
    from vector_store import VectorStore
    from copy import deepcopy
    if os.getenv('RAG_ADMIN_ENABLED') != '1' or mode not in config.ADMIN_MODES:
        raise ValueError('Managed mode required')
    if provider not in ('openai','gigachat') or not model or len(model)>128:
        raise ValueError('Invalid provider/model')
    root = DB_DIR.parent.resolve()
    if DB_DIR.resolve() != root/'db' or Path(config.ADMIN_ROOT).resolve() != root/'rag':
        raise ValueError('Migration requires standard isolated db/rag layout')
    # backup.transfer owns the lock during copying; migration takes it again
    # and verifies the data did not change in between.
    transfer(root, backup_path)
    lock = ProcessLock(DB_DIR/'admin'/'owner.lock')
    lock.acquire()
    try:
        from admin.backup import inventory
        manifest = json.loads((Path(backup_path)/'manifest.json').read_text())
        if inventory(root) != manifest:
            raise RuntimeError('Data changed after backup; abort')
        state = State(DB_DIR/'admin'/'admin.db')
        if state.rows("SELECT 1 FROM jobs WHERE status IN ('queued','running') OR phase IN ('recovery_required','restore_required')"):
            raise RuntimeError('Pending synchronization or recovery')
        settings = deepcopy(config.KNOWLEDGE_BASES)
        apply_migrations(state, settings, config.ADMIN_MODES)
        entry = settings[mode]
        name = 'migration_' + uuid.uuid4().hex
        store = VectorStore(collection_name=name, embedding_provider=provider, embedding_model=model)
        store.sync_data_directory(entry['data_dir'])
        statuses = preview(store, entry['data_dir'])
        if not statuses or any(v != 'current' for v in statuses.values()) or not store.collection.count():
            raise RuntimeError('New index verification failed')
        payload = dict(collection=name, embedding_provider=provider, embedding_model=model)
        with state.db() as db:
            db.execute('INSERT OR REPLACE INTO embedding_migrations VALUES (?,?)',(mode,json.dumps(payload)))
            db.execute('INSERT INTO audit VALUES (?,?,?)',(__import__('time').time(),'embedding_migration',mode))
        print('MIGRATION VERIFIED:', name, 'previous:', entry['collection'])
    finally:
        lock.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode', required=True)
    p.add_argument('--provider', required=True, choices=['openai','gigachat'])
    p.add_argument('--model', required=True)
    p.add_argument('--backup', required=True)
    p.add_argument('--offline-confirmed', action='store_true', required=True)
    p.add_argument('--paid-api-confirmed', action='store_true', required=True)
    a = p.parse_args()
    migrate(a.mode,a.provider,a.model,a.backup)

if __name__ == '__main__':
    main()
