"""Provider-neutral synchronization over existing vector and registry interfaces."""
import hashlib
from pathlib import Path
from object_registry import read_objects


def preview(store, directory):
    files = {p.name: hashlib.sha256(p.read_text(encoding='utf-8').encode()).hexdigest()
             for p in store._list_data_files(Path(directory))}
    indexed = store.collection.get(include=['metadatas'])
    sources = {}
    for cid, meta in zip(indexed['ids'], indexed['metadatas'] or []):
        if not meta or not meta.get('source'):
            raise RuntimeError('Unidentified indexed source')
        sources.setdefault(meta['source'], []).append((cid, meta))
    result = {}
    for name, digest in files.items():
        rows = sources.get(name, [])
        current = False
        if rows:
            m = rows[0][1]
            count, rev = m.get('chunk_count'), m.get('revision')
            current = (type(count) is int and count > 0 and bool(rev)
                       and len(rows) == count and {cid for cid, _ in rows} == {f'{name}_{rev}_{i}' for i in range(count)}
                       and all(x.get('content_hash') == digest and x.get('config_hash') == store._index_config_hash() and x.get('revision') == rev and x.get('chunk_count') == count for _, x in rows))
        result[name] = 'current' if current else 'changed' if rows else 'new'
    result.update({name: 'deleted' for name in sources.keys() - files.keys() if name})
    return result


def synchronize(store, registry, mode, settings, directory=None, *, allow_empty=False):
    directory = directory or settings['data_dir']
    catalog = settings.get('catalog')
    if catalog:
        read_objects(directory, catalog)
    updated = store.sync_data_directory(directory, allow_empty=True) if allow_empty else store.sync_data_directory(directory)
    if catalog:
        registry.sync(mode, directory, catalog)
    if any(v != 'current' for v in preview(store, directory).values()):
        raise RuntimeError('Index verification failed')
    return updated
