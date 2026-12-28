"""Portable configuration and explicit offline collection lifecycle.

The API's mode validators and authorization map are immutable for its lifetime.
Online endpoints only preview/export; applying a plan requires exclusive offline
ownership, an exact revision and a verified complete backup.
"""
import argparse
import copy
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import universal as u
from access_control import load_credentials
from admin.batch import canonical,sha,unique_pairs
from admin.batch_jobs import atomic, PENDING
from admin.backup import transfer,inventory,distinct
from admin.process_lock import ProcessLock
from paths import DB_DIR,DEFAULT_CHROMADB_PATH

MAX_CONFIG=2_000_000
MAX_PROFILES=128
PROVIDERS={"openai","gigachat"}
CATALOG_FIELDS={"strategies","noun","plural","object_type","filter_fields","page_size","query_aliases"}
RETRIEVAL_FIELDS={"collection","version","system_prompt","max_query_length","rate_limit_per_minute",
                  "model","top_k","max_tokens","temperature","cache_enabled","log_content",
                  "generation_provider","embedding_provider","embedding_model","catalog"}
OVERLAY_TABLES={"profile_settings","embedding_migrations","embedding_migration_history"}


class PlanError(ValueError):
    pass

def fail(message):
    raise PlanError(message)


def strict_json(data):
    if len(data)>MAX_CONFIG:
        fail("Configuration exceeds 2 MB")
    try:
        return json.loads(data,object_pairs_hook=unique_pairs,parse_constant=lambda _:fail("Non-finite JSON value"))
    except (UnicodeError,RecursionError,json.JSONDecodeError):
        fail("Invalid configuration JSON")


def read_file(path):
    path=Path(path)
    if not path.is_file() or path.is_symlink() or path.stat().st_size>MAX_CONFIG:
        fail("Invalid configuration file")
    return strict_json(path.read_bytes())


def rows():
    """Read persisted overlays without touching SQLite at preview."""
    result={name:{} for name in OVERLAY_TABLES}
    path=DB_DIR/"admin"/"admin.db"
    if not path.exists():
        return result
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "jobs" in names and db.execute("SELECT 1 FROM jobs WHERE "+PENDING).fetchone():
            fail("Synchronization or recovery pending")
        if "batch_groups" in names and db.execute("SELECT 1 FROM batch_groups WHERE phase IN ('queued','batch_writing','recovery_required')").fetchone():
            fail("Batch recovery pending")
        for table in sorted(OVERLAY_TABLES & names):
            result[table]={mode:json.loads(payload) for mode,payload in db.execute("SELECT mode,payload FROM "+table)}
    return result


def embedding(entry):
    return (entry.get("embedding_provider","openai"),entry.get("embedding_model","text-embedding-3-small"))


def effective(base,overlays):
    from admin.profile_settings import Settings
    data=copy.deepcopy(base)
    for mode,payload in overlays["profile_settings"].items():
        if mode not in data["managed"]:
            fail("Unknown saved profile")
        data["retrieval"][mode].update(Settings.model_validate(payload).model_dump(exclude_none=True))
    for mode,payload in overlays["embedding_migrations"].items():
        if mode=="default" or mode not in data["managed"] or set(payload)!={"collection","embedding_provider","embedding_model"}:
            fail("Invalid embedding migration")
        data["retrieval"][mode].update(payload)
    return u.validate(data)


def acl(data):
    creds=load_credentials(os.getenv("RAG_CLIENTS_FILE",""),rag=True,modes=data["retrieval"],profiles=data["generation"])
    if data["generation"] and not (os.getenv("RAG_GENERATION_ACCESS_KEY") or creds):
        fail("Generation authorization must be configured")
    if os.getenv("RAG_API_AUTH_ENABLED","false").lower() in {"1","true","yes","on"} and not (os.getenv("RAG_API_ACCESS_KEY") or creds):
        fail("API authorization must be configured")
    # Only profile references are used for planning. No client IDs, tokens or hashes exported.
    return sorted({(endpoint,mode) for _,grants in (creds or {}).values() for endpoint,modes in grants.items() for mode in modes})


def client_open():
    import chromadb
    if not (DEFAULT_CHROMADB_PATH/"chroma.sqlite3").is_file():
        fail("Existing initialized index required")
    return chromadb.PersistentClient(path=str(DEFAULT_CHROMADB_PATH))


def physical(client):
    result={}
    for col in client.list_collections():
        name=getattr(col,"name",col)
        item=client.get_collection(name,embedding_function=None)
        result[name]={"id":str(item.id),"chunks":item.count()}
    return result


def snapshot(client):
    if not u.FILE.is_file() or (u.MAINTENANCE.exists() or u.MAINTENANCE.is_symlink()):
        fail("Initialized configuration without pending maintenance required")
    base=u.load()
    overlays=rows()
    data=effective(base,overlays)
    grants=acl(data)
    current=physical(client)
    if any(entry["collection"] not in current for entry in data["retrieval"].values()):
        fail("Configured collection is missing")
    if len({x.casefold() for x in current})!=len(current):
        fail("Existing collection names collide")
    revision=sha(canonical([base,overlays,current,grants]))
    return {"base":base,"data":data,"overlays":overlays,"grants":grants,"physical":current,"revision":revision}


def retrieval_entry(entry):
    if not isinstance(entry,dict) or set(entry)-RETRIEVAL_FIELDS:
        fail("Unknown retrieval configuration field")
    entry=copy.deepcopy(entry)
    if "catalog" in entry and entry["catalog"] is not None:
        if not isinstance(entry["catalog"],dict) or set(entry["catalog"])-CATALOG_FIELDS:
            fail("Unknown catalog configuration field")
        if "plural" in entry["catalog"] and (not isinstance(entry["catalog"]["plural"],str) or not entry["catalog"]["plural"].strip()):
            fail("Invalid catalog plural")
    if "version" in entry and (not isinstance(entry["version"],str) or not entry["version"] or len(entry["version"])>128):
        fail("Invalid retrieval version")
    if not isinstance(entry.get("system_prompt"),str) or len(entry["system_prompt"])>100_000:
        fail("Invalid retrieval prompt")
    return entry


def generation_entry(mode,entry):
    from generation_profiles import GenerationProfile
    from jsonschema import Draft202012Validator
    if not isinstance(entry,dict) or set(entry)!={"profile","prompt","schema"}:
        fail("Invalid portable generation entry")
    profile=entry["profile"]
    if not isinstance(profile,dict) or set(profile)&{"prompt_file","schema_file"}:
        fail("Generation paths forbidden in portable configuration")
    if not isinstance(entry["prompt"],str) or not entry["prompt"].strip() or len(entry["prompt"])>100_000:
        fail("Invalid generation prompt")
    model=GenerationProfile.model_validate({**profile,"prompt_file":"inline.prompt.md","schema_file":"inline.schema.json"})
    if model.profile!=mode:
        fail("Generation identifier mismatch")
    schema=entry["schema"]
    if not isinstance(schema,dict) or schema.get("type")!="object":
        fail("Generation schema must be an object")
    def check_refs(node):
        if isinstance(node,dict):
            for key,value in node.items():
                if key in ("$ref","$dynamicRef","$recursiveRef") and (not isinstance(value,str) or not value.startswith("#")):
                    fail("External generation schema references forbidden")
                check_refs(value)
        elif isinstance(node,list):
            for value in node:check_refs(value)
    check_refs(schema)
    Draft202012Validator.check_schema(schema)
    return [model.model_dump(mode="json"),entry["prompt"],copy.deepcopy(schema)]


def portable_generation(entry):
    profile,prompt,schema=entry
    return {"profile":{k:v for k,v in profile.items() if k not in ("prompt_file","schema_file")},
            "prompt":prompt,"schema":schema}


def portable(data):
    result={"schema_version":1,"default_mode":data["default_mode"],
            "retrieval":{m:retrieval_entry({k:v for k,v in e.items() if k!="data_dir"}) for m,e in data["retrieval"].items()},
            "generation":{m:portable_generation(e) for m,e in data["generation"].items()}}
    for mode,entry in result["generation"].items():
        generation_entry(mode,entry)
    if len(canonical(result))>MAX_CONFIG:
        fail("Export exceeds configuration limits")
    return result


def import_data(bundle):
    if not isinstance(bundle,dict) or set(bundle)!={"schema_version","default_mode","retrieval","generation"} or type(bundle["schema_version"]) is not int or bundle["schema_version"]!=1:
        fail("Invalid portable configuration schema")
    if not isinstance(bundle["retrieval"],dict) or not isinstance(bundle["generation"],dict) or not 1<=len(bundle["retrieval"])<=MAX_PROFILES or len(bundle["generation"])>MAX_PROFILES:
        fail("Invalid profile count")
    result={"schema_version":1,"default_mode":bundle["default_mode"],"managed":sorted(bundle["retrieval"]),
            "retrieval":{},"generation":{}}
    for mode,entry in bundle["retrieval"].items():
        u.valid_id(mode)
        result["retrieval"][mode]={**retrieval_entry(entry),"data_dir":str(u.ROOT/"documents"/mode)}
    for mode,entry in bundle["generation"].items():
        result["generation"][mode]=generation_entry(mode,entry)
    return u.validate(result)


def protected(snap):
    names={entry["collection"] for data in (snap["base"],snap["data"]) for entry in data["retrieval"].values()}
    for table in ("embedding_migrations","embedding_migration_history"):
        for entry in snap["overlays"][table].values():
            name=entry.get("collection")
            u.valid_id(name,collection=True)
            names.add(name)
    return names|{"default"}


def listing(snap):
    refs={}
    for mode,entry in snap["data"]["retrieval"].items():
        refs.setdefault(entry["collection"],[]).append(mode)
    guard=protected(snap)
    return [{"collection":name,"chunks":info["chunks"],"profiles":refs.get(name,[]),
             "protected":name in guard,"system":name=="default"}
            for name,info in sorted(snap["physical"].items())]


def path_safe(path):
    if path.resolve()!=path.absolute() or path.is_symlink() or getattr(path,"is_junction",lambda:False)():
        fail("Unsafe managed document directory")


def plan(snap,request):
    if not isinstance(request,dict) or not isinstance(request.get("operation"),str):
        fail("Invalid operation")
    operation=request["operation"]
    base=copy.deepcopy(snap["base"])
    current=snap["data"]
    overlays=copy.deepcopy(snap["overlays"])
    created={}
    removed=[]
    reset=[]
    changes=[]
    names={name.casefold() for name in snap["physical"]}
    names.update(x.casefold() for x in protected(snap))
    reserved=set(snap["base"]["retrieval"])
    def add(mode,entry):
        u.valid_id(mode)
        name=u.valid_id(entry["collection"],collection=True)
        if mode in reserved or name.casefold() in names:
            fail("Existing profile or collection identifier")
        target=u.ROOT/"documents"/mode
        path_safe(target.parent)
        if target.exists() or target.is_symlink() or (target.parent.is_dir() and any(p.name.casefold()==mode.casefold() for p in target.parent.iterdir())):
            fail("Existing or retained source directory; refusing reuse")
        reserved.add(mode);names.add(name.casefold())
        entry={**entry,"data_dir":str(target)}
        base["retrieval"][mode]=entry
        base["managed"].append(mode)
        created[mode]=entry
        changes.append({"action":"create","mode":mode,"collection":name})
    if operation=="create":
        if set(request)-{"operation","mode","collection","embedding_provider","embedding_model"} or not {"mode","collection"}<=set(request):
            fail("Invalid create request")
        entry=copy.deepcopy(u.default_config()["retrieval"]["default"])
        provider=request.get("embedding_provider","openai")
        model=request.get("embedding_model","text-embedding-3-small" if provider=="openai" else None)
        if provider not in PROVIDERS or not isinstance(model,str) or not model.strip() or len(model)>128:
            fail("Invalid embedding provider/model")
        entry.update(collection=request["collection"],embedding_provider=provider,embedding_model=model)
        add(request["mode"],entry)
    elif operation=="detach":
        if set(request)!={"operation","mode"}:
            fail("Invalid detach request")
        mode=request["mode"]
        if mode=="default" or mode==current["default_mode"] or mode not in current["managed"]:
            fail("System, default API or read-only profile cannot be detached")
        if any(m==mode and e in ("query","retrieve") for e,m in snap["grants"]):
            fail("Profile referenced by ACL")
        if mode in overlays["embedding_migrations"] or mode in overlays["embedding_migration_history"]:
            fail("Profile has embedding migration history; resolve separately")
        base["managed"].remove(mode)
        base["retrieval"].pop(mode)
        overlays["profile_settings"].pop(mode,None)
        reset.append(mode)
        changes.append({"action":"detach","mode":mode,"collection":current["retrieval"][mode]["collection"]})
    elif operation=="delete":
        if set(request)!={"operation","collection"}:
            fail("Invalid delete request")
        name=u.valid_id(request["collection"],collection=True)
        if name.casefold()=="default" or name in protected(snap):
            fail("Collection is referenced by system, profile or migration")
        if name not in snap["physical"]:
            fail("Unknown collection")
        removed.append(name)
        changes.append({"action":"delete","collection":name,"chunks":snap["physical"][name]["chunks"]})
    elif operation=="import":
        if set(request)-{"operation","configuration","replace_existing","adopt_default_mode"} or "configuration" not in request:
            fail("Invalid import request")
        replace=request.get("replace_existing",False)
        adopt=request.get("adopt_default_mode",False)
        if type(replace) is not bool or type(adopt) is not bool:
            fail("Explicit boolean policy required")
        incoming=import_data(request["configuration"])
        for mode,entry in incoming["retrieval"].items():
            if mode not in current["retrieval"]:
                add(mode,entry)
                continue
            existing=current["retrieval"][mode]
            new={**entry,"data_dir":existing["data_dir"]}
            if new==existing:
                continue
            if not replace or mode not in current["managed"]:
                fail("Existing profile differs; replacement not permitted")
            if new["collection"]!=existing["collection"] or embedding(new)!=embedding(existing):
                fail("Collection and embedding mapping are immutable; use explicit migration")
            # Preserve the original migration base mapping and its history.
            if mode in overlays["embedding_migrations"]:
                for key in ("collection","embedding_provider","embedding_model"):
                    if key in base["retrieval"][mode]:new[key]=base["retrieval"][mode][key]
                    else:new.pop(key,None)
            base["retrieval"][mode]=new
            overlays["profile_settings"].pop(mode,None)
            reset.append(mode)
            changes.append({"action":"update_profile","mode":mode,"collection":existing["collection"]})
        for mode,entry in incoming["generation"].items():
            old=base["generation"].get(mode)
            if old is not None and portable_generation(old)==portable_generation(entry):
                continue
            if old is not None and not replace:
                fail("Existing generation profile differs")
            base["generation"][mode]=entry
            changes.append({"action":"update_generation" if old else "create_generation","mode":mode})
        if adopt and base["default_mode"]!=incoming["default_mode"]:
            base["default_mode"]=incoming["default_mode"]
            changes.append({"action":"default_mode","mode":base["default_mode"]})
    else:
        fail("Unknown operation")
    u.validate(base)
    proposed=effective(base,overlays)
    acl(proposed)
    if len(proposed["retrieval"])>MAX_PROFILES or len(proposed["generation"])>MAX_PROFILES:
        fail("Profile count exceeds limit")
    if len(canonical(base))>MAX_CONFIG:
        fail("Resulting configuration exceeds limit")
    envelope={"schema_version":1,"revision":snap["revision"],"request":request,
              "sha256":sha(canonical([snap["revision"],request]))}
    if len(canonical(envelope))>MAX_CONFIG:
        fail("Resulting plan exceeds 2 MB")
    return {"changes":changes,"base":base,"data":proposed,"created":created,"deleted":removed,"reset":reset,"plan":envelope}


def preview(client,request):
    result=plan(snapshot(client),request)
    return {"changes":result["changes"],"plan":result["plan"],"offline_required":True}


def standard_root():
    root=DB_DIR.parent.resolve()
    if DB_DIR.resolve()!=root/"db" or u.ROOT!=root/"rag" or not u.FILE.is_file():
        fail("Initialized standard db/rag data root required")
    if (u.MAINTENANCE.exists() or u.MAINTENANCE.is_symlink()):
        fail("Incomplete lifecycle operation; restore verified backup offline")
    return root


def apply(envelope,backup):
    from admin.state import State
    root=standard_root()
    if not isinstance(envelope,dict) or set(envelope)!={"schema_version","revision","request","sha256"} or type(envelope["schema_version"]) is not int or envelope["schema_version"]!=1:
        fail("Invalid plan schema")
    if envelope["sha256"]!=sha(canonical([envelope["revision"],envelope["request"]])):
        fail("Plan checksum mismatch")
    # A backup outside the data root is mandatory even for deletion.
    backup=Path(backup).resolve()
    transfer(root,backup)
    lock=ProcessLock(DB_DIR/"admin"/"owner.lock")
    lock.acquire()
    try:
        if inventory(root)!=json.loads((backup/"manifest.json").read_text()):
            fail("Data changed after backup")
        client=client_open()
        snap=snapshot(client)
        if envelope["revision"]!=snap["revision"]:
            fail("Plan is stale; repeat preview")
        result=plan(snap,envelope["request"])
        if not result["changes"]:
            print("NO CONFIGURATION CHANGES")
            return
        state=State(DB_DIR/"admin"/"admin.db")
        # From this point an interrupted process must not allow ordinary startup.
        # Full verified backup exists; a failed/partial operation stays in maintenance.
        atomic(u.MAINTENANCE,canonical({"schema_version":1,"backup":str(backup),"revision":snap["revision"]}))
        for mode,entry in result["created"].items():
            target=Path(entry["data_dir"])
            path_safe(target.parent)
            target.mkdir(parents=True,exist_ok=False)
            provider,model=embedding(entry)
            item=client.create_collection(entry["collection"],embedding_function=None,
                metadata={"hnsw:space":"cosine","rag_embedding_identity":provider+":"+model})
            if item.count()!=0:
                raise RuntimeError("New collection is not empty")
        for name in result["deleted"]:
            client.delete_collection(name)
        with state.db() as db:
            db.execute("BEGIN IMMEDIATE")
            from admin.profile_settings import table
            table(db)
            for mode in result["reset"]:
                db.execute("DELETE FROM profile_settings WHERE mode=?",(mode,))
            db.execute("INSERT INTO audit VALUES (?,?,?)",(time.time(),"catalog_"+envelope["request"]["operation"],snap["revision"][:16]))
            atomic(u.FILE,canonical(result["base"]))
        retained=set(snap["physical"])-set(result["deleted"])
        added={e["collection"] for e in result["created"].values()}
        actual=physical(client)
        if (set(actual)!=retained|added or any(actual[n]!=snap["physical"][n] for n in retained)
                or any(actual[n]["chunks"]!=0 for n in added)
                or u.validate(json.loads(u.FILE.read_text(encoding="utf-8")))!=result["base"]
                or effective(result["base"],rows())!=result["data"]):
            raise RuntimeError("Configuration verification failed")
        acl(result["data"])
        u.MAINTENANCE.unlink()
        if os.name!="nt":
            fd=os.open(u.ROOT,os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)
        print("CATALOG PLAN VERIFIED")
    finally:
        lock.close()


def write_new(path,value):
    path=Path(path).resolve()
    distinct(DB_DIR.parent.resolve(),path)
    if path.exists():
        fail("Output already exists")
    raw=canonical(value)
    if len(raw)>MAX_CONFIG:
        fail("Output exceeds 2 MB")
    with path.open("xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    for name in ("export","preview","apply","list"):
        p=sub.add_parser(name)
        p.add_argument("--offline-confirmed",required=True,action="store_true")
        if name in ("export","preview"):p.add_argument("--output",required=True)
        if name=="preview":p.add_argument("--request",required=True)
        if name=="apply":
            p.add_argument("--plan",required=True)
            p.add_argument("--backup",required=True)
            p.add_argument("--confirm",required=True,action="store_true")
    args=parser.parse_args()
    standard_root()
    if args.command=="apply":
        apply(read_file(args.plan),args.backup)
        return
    lock=ProcessLock(DB_DIR/"admin"/"owner.lock")
    lock.acquire()
    try:
        client=client_open()
        if args.command=="preview":
            result=preview(client,read_file(args.request))
            write_new(args.output,result["plan"])
            print(json.dumps(result["changes"],ensure_ascii=False))
        else:
            snap=snapshot(client)
            if args.command=="export":write_new(args.output,portable(snap["data"]))
            else:print(json.dumps(listing(snap),ensure_ascii=False))
    finally:
        lock.close()

if __name__=="__main__":
    main()
