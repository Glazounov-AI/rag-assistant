"""Explicit offline synchronization/recovery, including read-only integration packages."""
import argparse
import copy
import json
import os
import secrets
import shutil
import time
from pathlib import Path

from admin.backup import transfer,inventory
from admin.process_lock import ProcessLock
from admin.state import State
from admin.sync import preview,synchronize
from admin.recovery import pending_snapshots
from admin.restore import replay
from admin.profile_settings import apply_saved
from admin.embedding_migration import apply_migrations
from paths import DB_DIR


def run(mode,backup,*,mirror=False,recover=False):
    import config
    import universal
    from object_registry import ObjectRegistry
    from vector_store import VectorStore

    root=DB_DIR.parent.resolve()
    if DB_DIR.resolve()!=root/"db" or universal.ROOT!=root/"rag" or not universal.FILE.is_file():
        raise ValueError("Initialized standard isolated db/rag layout required")
    if mode not in config.KNOWLEDGE_BASES:
        raise ValueError("Unknown profile")
    transfer(root,backup)
    lock=ProcessLock(DB_DIR/"admin"/"owner.lock")
    lock.acquire()
    try:
        if inventory(root)!=json.loads((Path(backup)/"manifest.json").read_text()):
            raise RuntimeError("State changed after backup")
        if universal.load()!=config.CATALOG:
            raise RuntimeError("Configuration changed")
        state=State(DB_DIR/"admin"/"admin.db")
        settings=copy.deepcopy(config.KNOWLEDGE_BASES)
        if os.getenv("RAG_ADMIN_ENABLED")=="1":
            apply_saved(state,settings,config.ADMIN_MODES)
            apply_migrations(state,settings,config.ADMIN_MODES)
        entry=settings[mode]
        store=VectorStore(entry["collection"],embedding_provider=entry.get("embedding_provider","openai"),embedding_model=entry.get("embedding_model","text-embedding-3-small"))
        registry=ObjectRegistry(DB_DIR/"objects"/"registry.db") if entry.get("catalog") else None
        jobs=state.rows("SELECT * FROM jobs WHERE status IN ('queued','running') OR phase IN ('recovery_required','restore_required','restore_sources','index')")
        with state.db() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_groups'").fetchone() and db.execute("SELECT 1 FROM batch_groups WHERE phase IN ('queued','batch_writing','recovery_required')").fetchone():
                raise RuntimeError("Pending batch: use admin.batch_recovery")
        if recover:
            if not jobs or any(j["mode"]!=mode for j in jobs) or len(jobs)!=1:
                raise RuntimeError("Expected exactly one pending job for the selected mode")
            row=jobs[0]
            job=row["id"]
            if row["phase"] in ("queued","snapshot"):
                state.update(job,"interrupted","cancelled_before_index")
                return
            pending=pending_snapshots(state,universal.ROOT,set(settings),mode=mode)
            if mode not in pending:
                raise RuntimeError("No recoverable snapshot")
            _,snapshot=pending[mode]
            if row["phase"] in ("restore_sources","restore_required"):
                if mode not in config.ADMIN_MODES:
                    raise RuntimeError("Cannot restore read-only source")
                # Keep failure phase until the restore replay succeeds.
                replay(snapshot,entry["data_dir"])
        else:
            if jobs:
                raise RuntimeError("Pending recovery")
            statuses=preview(store,entry["data_dir"])
            print("PREVIEW COUNTS", {x:list(statuses.values()).count(x) for x in set(statuses.values())})
            if "deleted" in statuses.values() and not mirror:
                raise RuntimeError("Deletion requires --confirm-mirror")
            job=secrets.token_hex(16)
            snapshot=universal.ROOT/"snapshots"/job
            with state.db() as db:
                db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",(job,mode,"running","snapshot",time.time(),None,None))
            try:
                source=Path(entry["data_dir"])
                if source.is_symlink() or any(x.is_symlink() or getattr(x,"is_junction",lambda:False)() for x in source.rglob("*")):
                    raise ValueError("Linked source")
                shutil.copytree(source,snapshot)
            except Exception:
                state.update(job,"failed","snapshot_failed")
                raise
            if not mirror and "deleted" in preview(store,snapshot).values():
                state.update(job,"failed","snapshot_failed")
                raise RuntimeError("Sources changed after preview")
        state.update(job,"running","index")
        try:
            count=synchronize(store,registry,mode,entry,snapshot,allow_empty=mirror or recover)
            state.update(job,"succeeded","verified",count)
        except Exception as exc:
            state.update(job,"failed","recovery_required",error=type(exc).__name__)
            raise
    finally:
        lock.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",required=True)
    p.add_argument("--backup",required=True)
    p.add_argument("--offline-confirmed",action="store_true",required=True)
    p.add_argument("--paid-api-confirmed",action="store_true",required=True)
    p.add_argument("--confirm-mirror",action="store_true")
    p.add_argument("--recover",action="store_true")
    a=p.parse_args()
    run(a.mode,a.backup,mirror=a.confirm_mirror,recover=a.recover)
    print("OFFLINE SYNC COMPLETE")

if __name__=="__main__":
    main()
