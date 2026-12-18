"""Durable replay selection. Never silently substitute live files for a committed snapshot."""
from pathlib import Path


def pending_snapshots(state, root, managed):
    rows = state.rows("SELECT id,mode FROM jobs WHERE phase IN ('index','recovery_required') AND status IN ('running','failed') ORDER BY updated")
    result = {}
    for row in rows:
        job, mode = row['id'], row['mode']
        if mode not in managed or len(job) != 32 or any(c not in '0123456789abcdef' for c in job):
            raise RuntimeError('Invalid recovery record')
        path = Path(root) / 'snapshots' / job
        if not path.is_dir() or path.is_symlink():
            raise RuntimeError('Recovery snapshot missing')
        if mode in result:
            raise RuntimeError("Multiple pending snapshots for mode")
        result[mode] = (job, path)
    return result
