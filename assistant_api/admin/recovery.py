"""Durable replay selection. Never silently substitute live files for a committed snapshot."""
from pathlib import Path


def pending_snapshots(state, root, managed, mode=None):
    rows = state.rows("SELECT id,mode,phase FROM jobs WHERE phase IN ('index','recovery_required','restore_sources','restore_required') AND status IN ('running','failed') ORDER BY updated")
    result = {}
    for row in rows:
        if mode is not None and row['mode'] != mode:
            continue
        job, row_mode = row['id'], row['mode']
        if row_mode not in managed or len(job) != 32 or any(c not in '0123456789abcdef' for c in job):
            raise RuntimeError('Invalid recovery record')
        path = Path(root) / 'snapshots' / job
        if not path.is_dir() or path.is_symlink():
            raise RuntimeError('Recovery snapshot missing')
        if row_mode in result:
            raise RuntimeError("Multiple pending snapshots for mode")
        result[row_mode] = (job, path)
    return result


def replay_pending_sources(state, root, settings, managed, mode=None):
    from admin.restore import replay
    pending=pending_snapshots(state,root,managed,mode=mode)
    for row in state.rows("SELECT id,mode FROM jobs WHERE phase IN ('restore_sources','restore_required') AND status IN ('running','failed')"):
        if mode is not None and row['mode'] != mode:
            continue
        replay(pending[row['mode']][1],settings[row['mode']]['data_dir'])
