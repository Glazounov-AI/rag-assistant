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
            if row['mode'] == 'default' or row['mode'] not in managed or row['mode'] not in settings:
                raise ValueError('Unknown migrated mode')
            settings[row['mode']].update(json.loads(row['payload']))


def verify_index(store, directory, *, probe=False):
    from admin.sync import preview
    import math
    statuses = preview(store, directory)
    if not statuses or any(v != 'current' for v in statuses.values()):
        raise RuntimeError('Index source verification failed')
    expected = {p.name: store._chunk_text(p.read_text(encoding='utf-8')) for p in store._list_data_files(Path(directory))}
    count = sum(map(len, expected.values()))
    if not count or store.collection.count() != count:
        raise RuntimeError('Index chunk count mismatch')
    seen = set()
    dimension = None
    for offset in range(0, count, 128):
        rows = store.collection.get(limit=128, offset=offset, include=['documents','metadatas','embeddings'])
        for cid, doc, meta, vector in zip(rows['ids'], rows['documents'], rows['metadatas'], rows['embeddings'], strict=True):
            source = meta['source']
            i = int(cid.rsplit('_', 1)[1])
            if (source,i) in seen or i < 0 or doc != expected[source][i]:
                raise RuntimeError('Index chunk content mismatch')
            seen.add((source,i))
            dimension = len(vector) if dimension is None else dimension
            if not dimension or len(vector) != dimension or not all(math.isfinite(float(x)) for x in vector) or not any(vector):
                raise RuntimeError('Invalid embedding')
    if len(seen) != count:
        raise RuntimeError('Index coverage mismatch')
    if probe:
        # Bounded smoke test, not a semantic relevance benchmark.
        for source in sorted(expected)[:3]:
            hits = store.search(expected[source][0][:500], top_k=1, sources=[source])
            if not hits or hits[0]['source'] != source or not math.isfinite(float(hits[0]['distance'])):
                raise RuntimeError('Retrieval smoke test failed')
    return count


def switch_mapping(state, mode, previous, payload):
    with state.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS embedding_migration_history(mode TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        db.execute('INSERT OR REPLACE INTO embedding_migration_history VALUES (?,?)',(mode,json.dumps(previous)))
        db.execute('INSERT OR REPLACE INTO embedding_migrations VALUES (?,?)',(mode,json.dumps(payload)))
        db.execute('INSERT INTO audit VALUES (?,?,?)',(__import__('time').time(),'embedding_migration',mode))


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
    if mode == 'default':
        raise ValueError('System collection cannot be remapped')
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
        from providers.registry import registry
        # Fail before creating a collection if the target entitlement is absent.
        registry.embedding(provider).embed(text='Embedding availability check', model=model, timeout=10)
        store = VectorStore.create(collection_name=name, embedding_provider=provider, embedding_model=model)
        try:
            store.sync_data_directory(entry['data_dir'])
            verify_index(store, entry['data_dir'], probe=True)
        except Exception:
            # Only the fresh, unreferenced collection belongs to this attempt.
            try:
                store.client.delete_collection(name)
            except Exception:
                print('Migration cleanup failed:', name)
            raise
        payload = dict(collection=name, embedding_provider=provider, embedding_model=model)
        previous = dict(collection=entry['collection'], embedding_provider=entry.get('embedding_provider','openai'), embedding_model=entry.get('embedding_model',config.EMBEDDING_MODEL))
        switch_mapping(state, mode, previous, payload)
        print('MIGRATION VERIFIED:', name, 'previous:', entry['collection'])
    finally:
        lock.close()


def rollback(mode, backup_path):
    import config
    from paths import DB_DIR
    from admin.state import State
    from admin.backup import transfer, inventory
    from admin.process_lock import ProcessLock
    from vector_store import VectorStore
    if os.getenv('RAG_ADMIN_ENABLED') != '1' or mode not in config.ADMIN_MODES:
        raise ValueError('Managed mode required')
    root = DB_DIR.parent.resolve()
    if DB_DIR.resolve() != root/'db' or Path(config.ADMIN_ROOT).resolve() != root/'rag':
        raise ValueError('Standard isolated db/rag layout required')
    transfer(root, backup_path)
    lock = ProcessLock(DB_DIR/'admin'/'owner.lock')
    lock.acquire()
    try:
        if inventory(root) != json.loads((Path(backup_path)/'manifest.json').read_text()):
            raise RuntimeError('Data changed after backup; abort')
        state = State(DB_DIR/'admin'/'admin.db')
        if state.rows("SELECT 1 FROM jobs WHERE status IN ('queued','running') OR phase IN ('recovery_required','restore_required')"):
            raise RuntimeError('Pending synchronization or recovery')
        rows = state.rows('SELECT payload FROM embedding_migration_history WHERE mode=?',(mode,))
        if not rows:
            raise RuntimeError('No previous mapping')
        previous = json.loads(rows[0]['payload'])
        from copy import deepcopy
        settings = deepcopy(config.KNOWLEDGE_BASES)
        apply_migrations(state, settings, config.ADMIN_MODES)
        current = settings[mode]
        store = VectorStore(collection_name=previous['collection'], embedding_provider=previous['embedding_provider'], embedding_model=previous['embedding_model'])
        verify_index(store, current['data_dir'])
        switch_mapping(state, mode, {k:current[k] for k in previous}, previous)
        print('ROLLBACK VERIFIED:', previous['collection'])
    finally:
        lock.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode', required=True)
    p.add_argument('--rollback', action='store_true')
    p.add_argument('--provider', choices=['openai','gigachat'])
    p.add_argument('--model')
    p.add_argument('--backup', required=True)
    p.add_argument('--offline-confirmed', action='store_true', required=True)
    p.add_argument('--paid-api-confirmed', action='store_true')
    a = p.parse_args()
    if a.rollback:
        if a.provider or a.model:
            p.error('Rollback does not accept provider/model')
        rollback(a.mode,a.backup)
    else:
        if not (a.provider and a.model and a.paid_api_confirmed):
            p.error('Migration requires provider, model and paid API confirmation')
        migrate(a.mode,a.provider,a.model,a.backup)

if __name__ == '__main__':
    main()
