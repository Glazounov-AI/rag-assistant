"""Offline initial configuration, demo and upgrade. No automatic application imports."""
import argparse
import copy
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import universal as u
from paths import DB_DIR, DEFAULT_CHROMADB_PATH
from admin.process_lock import ProcessLock


def legacy_index():
    return (DEFAULT_CHROMADB_PATH / "chroma.sqlite3").exists() or (
        DEFAULT_CHROMADB_PATH.exists() and any(DEFAULT_CHROMADB_PATH.iterdir()))


def existing_source_tree():
    return any(path.exists() and any(path.iterdir()) for path in (u.ROOT/"documents",u.ROOT/"profiles"))


def requested_configuration():
    return any(os.getenv(k) for k in ("RAG_PROFILES_DIR","RAG_GENERATION_PROFILES_DIR","RAG_PACKAGES_DIR"))


def existing_admin_rows(table):
    path=DB_DIR/"admin"/"admin.db"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
            return {}
        # Internal constant table names only.
        if table not in ("embedding_migrations","profile_settings"):
            raise ValueError("Invalid table")
        return {mode:json.loads(payload) for mode,payload in db.execute("SELECT mode,payload FROM "+table)}


def prepare(*, upgrade=False, legacy_dir=None):
    """Build and validate the full configuration and source plan without mutation."""
    from profiles import load_profiles
    from generation_profiles import load_generation_profiles
    from integration_packages import retrieval, generation
    from access_control import load_credentials
    from admin.storage import validate_profile_tree
    from admin.profile_settings import Settings
    data=u.default_config()
    entries=data["retrieval"]
    source_plan={"default":None}
    managed=["default"]
    admin=os.getenv("RAG_ADMIN_ENABLED")=="1"
    if upgrade:
        if not legacy_dir:
            raise ValueError("Upgrade requires the external legacy configuration directory")
        legacy_dir=Path(legacy_dir).resolve()
        legacy=json.loads((legacy_dir/"profiles.json").read_text(encoding="utf-8"))
        if not isinstance(legacy,dict) or not legacy or "default" in legacy:
            raise ValueError("Invalid legacy profile set")
        for mode,entry in legacy.items():
            u.valid_id(mode)
            source=(legacy_dir/entry["data_dir"]).resolve()
            if not source.is_relative_to(legacy_dir):
                raise ValueError("Legacy source escapes package")
            entry["data_dir"]=str(source)
        entries.update(legacy)
        # Preserve the old omitted-mode API contract.
        if "support" not in legacy:
            raise ValueError("Legacy default profile is missing")
        data["default_mode"]="support"
    profile_dir=os.getenv("RAG_PROFILES_DIR","")
    gen_dir=os.getenv("RAG_GENERATION_PROFILES_DIR","")
    if admin and upgrade:
        # Existing persistent trees take precedence over their original seed.
        for kind in ("retrieval","generation"):
            path=u.ROOT/"profiles"/kind
            if path.exists():
                if kind=="retrieval":
                    profile_dir=str(path)
                else:
                    gen_dir=str(path)
    if profile_dir:
        if admin:
            validate_profile_tree(profile_dir)
        entries.update(load_profiles(profile_dir,entries))
    for mode,entry in entries.items():
        if mode=="default":
            continue
        if admin:
            target=u.ROOT/"documents"/mode
            source=target if upgrade and target.is_dir() else Path(entry["data_dir"])
            if upgrade and not target.is_dir():
                raise ValueError("Missing existing managed source: "+mode)
            source_plan[mode]=source
            entry["data_dir"]=str(target)
            managed.append(mode)
        else:
            entry["data_dir"]=str(Path(entry["data_dir"]).resolve())
    packages_dir=os.getenv("RAG_PACKAGES_DIR","")
    data["retrieval"]=retrieval(packages_dir,entries)
    data["managed"]=managed
    for entry in data["retrieval"].values():
        entry["data_dir"]=str(Path(entry["data_dir"]).resolve())
    gen=generation(packages_dir,load_generation_profiles(gen_dir))
    data["generation"]={k:[p.model_dump(mode="json"),prompt,schema] for k,(p,prompt,schema) in gen.items()}
    u.validate(data)
    for mode,source in source_plan.items():
        if source is not None and (not source.is_dir() or source.is_symlink() or any(p.is_symlink() or getattr(p,"is_junction",lambda:False)() for p in source.rglob("*"))):
            raise ValueError("Unsafe source: "+mode)
    for mode,entry in data["retrieval"].items():
        if mode not in managed and not Path(entry["data_dir"]).is_dir():
            raise ValueError("Missing source: "+mode)
    load_credentials(os.getenv("RAG_CLIENTS_FILE",""),rag=True,modes=data["retrieval"],profiles=gen)
    if gen and not (os.getenv("RAG_GENERATION_ACCESS_KEY") or os.getenv("RAG_CLIENTS_FILE")):
        raise ValueError("Generation credentials required")
    if os.getenv("RAG_API_AUTH_ENABLED","false").lower() in {"1","true","yes","on"} and not (os.getenv("RAG_API_ACCESS_KEY") or os.getenv("RAG_CLIENTS_FILE")):
        raise ValueError("API credentials required")
    effective=copy.deepcopy(data["retrieval"])
    if upgrade:
        for mode,payload in existing_admin_rows("profile_settings").items():
            if mode not in managed:
                raise ValueError("Missing saved profile: "+mode)
            effective[mode].update(Settings.model_validate(payload).model_dump(exclude_none=True))
        for mode,payload in existing_admin_rows("embedding_migrations").items():
            if mode not in managed or mode=="default" or set(payload)!={"collection","embedding_provider","embedding_model"}:
                raise ValueError("Invalid embedding migration")
            effective[mode].update(payload)
        u.validate({**data,"retrieval":effective})
    return data,source_plan,effective


def apply(data,source_plan,effective, *, upgrade=False,demo=False):
    """Caller owns the process lock. Roll back only resources created by this call."""
    import chromadb
    from vector_store import VectorStore
    from admin.storage import seed
    u.validate(data)
    if u.FILE.exists():
        raise RuntimeError("Configuration already initialized")
    if (legacy_index() or existing_source_tree()) and not upgrade:
        raise RuntimeError("Existing index requires explicit upgrade; refusing clean bootstrap")
    if upgrade and not legacy_index():
        raise RuntimeError("No previous index found")
    # Validate selected mappings before adding default; never create missing old collections.
    client=chromadb.PersistentClient(path=str(DEFAULT_CHROMADB_PATH))
    before={getattr(c,"name",c) for c in client.list_collections()}
    if upgrade:
        if "default" in {x.casefold() for x in before}:
            raise RuntimeError("Existing default collision; manual review required")
        for mode,entry in effective.items():
            if mode!="default":
                VectorStore(entry["collection"],embedding_provider=entry.get("embedding_provider","openai"),embedding_model=entry.get("embedding_model","text-embedding-3-small"))
    elif before:
        raise RuntimeError("Nonempty collection catalogue")
    created=[]
    directories=[]
    try:
        for mode,source in source_plan.items():
            target=Path(data["retrieval"][mode]["data_dir"])
            if target.exists():
                if not upgrade or mode=="default" or not target.is_dir() or target.is_symlink():
                    raise RuntimeError("Unexpected existing source directory: "+mode)
                continue
            if upgrade and mode!="default":
                raise RuntimeError("Missing previous source directory")
            if source is None:
                target.mkdir(parents=True,exist_ok=False)
            else:
                seed(source,target)
            directories.append(target)
        for mode,entry in effective.items():
            if upgrade and mode!="default":
                continue
            name=entry["collection"]
            # Record first, allowing cleanup even if opening the newly created collection fails.
            created.append(name)
            store=VectorStore.create(name,embedding_provider=entry.get("embedding_provider","openai"),embedding_model=entry.get("embedding_model","text-embedding-3-small"))
            if demo and mode=="default":
                target=Path(entry["data_dir"])
                shutil.copyfile(Path(__file__).with_name("default.md"),target/"default.md")
                from admin.sync import synchronize
                synchronize(store,None,mode,entry)
                if store.collection.count()==0:
                    raise RuntimeError("Demo index is empty")
        u.commit(data)
    except BaseException:
        for name in reversed(created):
            if name in {getattr(c,"name",c) for c in client.list_collections()}:
                client.delete_collection(name)
        for path in reversed(directories):
            shutil.rmtree(path)
        # Failed clean bootstrap can be retried only after the isolated root is reset.
        raise


def ensure_clean():
    """Called under lifetime owner lock; default is the only implicit creation."""
    if u.MAINTENANCE.exists() or u.MAINTENANCE.is_symlink():
        raise RuntimeError("Incomplete catalogue operation; restore verified offline backup")
    if u.FILE.exists():
        return
    if requested_configuration() or legacy_index() or existing_source_tree():
        raise RuntimeError("Run explicit bootstrap/upgrade offline before starting")
    data,plan,effective=prepare()
    apply(data,plan,effective)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-confirmed",action="store_true",required=True)
    parser.add_argument("--upgrade",action="store_true")
    parser.add_argument("--legacy-dir")
    parser.add_argument("--backup")
    parser.add_argument("--demo",action="store_true")
    parser.add_argument("--paid-api-confirmed",action="store_true")
    args=parser.parse_args()
    if u.MAINTENANCE.exists() or u.MAINTENANCE.is_symlink():
        raise RuntimeError("Incomplete catalogue operation; restore verified offline backup")
    if args.demo and (args.upgrade or not args.paid_api_confirmed):
        parser.error("Demo requires new installation and paid API confirmation")
    if args.upgrade and not args.backup:
        parser.error("Upgrade requires a new offline backup destination")
    if not args.upgrade and (args.backup or args.legacy_dir):
        parser.error("Backup and legacy directory are upgrade options")
    if u.FILE.exists():
        if args.demo or args.upgrade:
            raise SystemExit("Already initialized; refusing demo/upgrade")
        print("ALREADY INITIALIZED; no changes")
        return
    if args.upgrade:
        from admin.backup import transfer,inventory
        root=DB_DIR.parent.resolve()
        if DB_DIR.resolve()!=root/"db" or u.ROOT!=root/"rag":
            raise RuntimeError("Upgrade requires standard isolated db/rag layout")
        transfer(root,args.backup)
    lock=ProcessLock(DB_DIR/"admin"/"owner.lock")
    lock.acquire()
    try:
        if args.upgrade and inventory(root)!=json.loads((Path(args.backup)/"manifest.json").read_text()):
            raise RuntimeError("Data changed after backup")
        data,plan,effective=prepare(upgrade=args.upgrade,legacy_dir=args.legacy_dir)
        apply(data,plan,effective,upgrade=args.upgrade,demo=args.demo)
        print("BOOTSTRAP COMPLETE",sorted(data["retrieval"]))
    finally:
        lock.close()


if __name__=="__main__":
    main()
