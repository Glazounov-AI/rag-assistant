"""Offline recovery of one interrupted batch from its verified before-image."""
import argparse
import copy
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from admin.backup import transfer,inventory
from admin.process_lock import ProcessLock
from admin.state import State
from admin.batch_jobs import group_path,restore_before,finish,sha,MAX_JOURNAL,init_table
from paths import DB_DIR


def run(gid,backup):
    import config
    import universal
    from admin.profile_settings import apply_saved
    from admin.embedding_migration import apply_migrations
    from vector_store import VectorStore
    from object_registry import ObjectRegistry
    import os
    root=DB_DIR.parent.resolve()
    if DB_DIR.resolve()!=root/"db" or universal.ROOT!=root/"rag" or not universal.FILE.is_file():
        raise ValueError("Initialized standard layout required")
    directory=group_path(universal.ROOT,gid)
    transfer(root,backup)
    lock=ProcessLock(DB_DIR/"admin"/"owner.lock")
    lock.acquire()
    try:
        if inventory(root)!=json.loads((Path(backup)/"manifest.json").read_text()) or universal.load()!=config.CATALOG:
            raise RuntimeError("State changed after backup")
        state=State(DB_DIR/"admin"/"admin.db")
        admin=SimpleNamespace(state=state,root=universal.ROOT)
        with state.db() as db:
            init_table(db)
            rows=[dict(x) for x in db.execute("SELECT * FROM batch_groups WHERE phase IN ('queued','batch_writing','recovery_required')")]
        if len(rows)!=1 or rows[0]["id"]!=gid:
            raise RuntimeError("Expected exactly one pending batch")
        row=rows[0]
        members=json.loads(row["members"])
        if not isinstance(members,dict) or not members or not set(members)<=set(config.ADMIN_MODES):
            raise ValueError("Unknown group targets")
        active=state.rows("SELECT id,mode FROM jobs WHERE status IN ('queued','running') OR phase IN ('recovery_required','restore_required','restore_sources','index')")
        if {r["mode"]:r["id"] for r in active}!=members or len(active)!=len(members):
            raise RuntimeError("Pending job mismatch")
        if row["phase"]=="queued":
            finish(admin,gid,members,"batch_cancelled","interrupted")
            return
        path=directory/"before.json"
        if path.is_symlink() or path.stat().st_size>MAX_JOURNAL:
            raise ValueError("Invalid journal")
        raw=path.read_bytes()
        if sha(raw)!=(directory/"sha256.txt").read_text():
            raise ValueError("Journal checksum mismatch")
        before=json.loads(raw)
        if set(before)!=set(members):
            raise ValueError("Journal targets mismatch")
        settings=copy.deepcopy(config.KNOWLEDGE_BASES)
        if os.getenv("RAG_ADMIN_ENABLED")=="1":
            apply_saved(state,settings,config.ADMIN_MODES)
            apply_migrations(state,settings,config.ADMIN_MODES)
        stores={m:VectorStore(settings[m]["collection"],embedding_provider=settings[m].get("embedding_provider","openai"),embedding_model=settings[m].get("embedding_model","text-embedding-3-small")) for m in members}
        registry=ObjectRegistry(DB_DIR/"objects"/"registry.db") if any(settings[m].get("catalog") for m in members) else None
        p=SimpleNamespace(knowledge_bases=settings,admin_modes=config.ADMIN_MODES,vector_stores=stores,object_registry=registry)
        restore_before(p,before)
        finish(admin,gid,members,"batch_rolled_back","interrupted")
        incoming=directory/"incoming"
        if incoming.is_dir() and not incoming.is_symlink():
            shutil.rmtree(incoming,ignore_errors=True)
    finally:
        lock.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group",required=True)
    parser.add_argument("--backup",required=True)
    parser.add_argument("--offline-confirmed",action="store_true",required=True)
    a=parser.parse_args()
    run(a.group,a.backup)
    print("BATCH RECOVERY COMPLETE")

if __name__=="__main__":
    main()
