"""Transactional batch worker with durable before-images and explicit offline recovery."""
import base64
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from threading import RLock, Timer

from admin.batch import canonical,sha,root_for,source_state,filename,MAX_DOC
from admin.sync import preview
from admin.state import digest

MAX_JOURNAL=128_000_000
MAX_ROWS=20000
TTL=900
MAX_PREVIEWS=4
PENDING="status IN ('queued','running') OR phase IN ('recovery_required','restore_required','restore_sources','index')"


def init_table(db):
    db.execute("CREATE TABLE IF NOT EXISTS batch_groups(id TEXT PRIMARY KEY, phase TEXT NOT NULL, members TEXT NOT NULL, updated REAL NOT NULL, error TEXT)")


def pending(db):
    return bool(db.execute("SELECT 1 FROM jobs WHERE "+PENDING).fetchone())


def group_path(root,gid):
    if not re.fullmatch("[0-9a-f]{32}",gid):
        raise ValueError("Invalid group ID")
    directory=Path(root)/"batch-journals"/gid
    if directory.parent.is_symlink() or directory.is_symlink():
        raise ValueError("Linked batch directory")
    return directory


def atomic(path,data):
    if path.is_symlink() or getattr(path,"is_junction",lambda:False)():
        raise ValueError("Linked path")
    fd,temp=tempfile.mkstemp(dir=path.parent,prefix=".batch-")
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp,path)
        if os.name!="nt":
            d=os.open(path.parent,os.O_RDONLY)
            try: os.fsync(d)
            finally: os.close(d)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def vector_rows(store,name):
    result=[]
    size=0
    while True:
        rows=store.collection.get(where={"source":name},include=["documents","metadatas","embeddings"],limit=128,offset=len(result))
        ids=rows["ids"]
        if not ids:
            break
        if len(result)+len(ids)>MAX_ROWS:
            raise ValueError("Too many existing chunks to journal")
        for cid,doc,metadata,embedding in zip(ids,rows["documents"],rows["metadatas"],rows["embeddings"],strict=True):
            if not isinstance(doc,str) or not isinstance(metadata,dict) or metadata.get("source")!=name:
                raise ValueError("Unidentified indexed source")
            embedding=[float(x) for x in embedding]
            if not embedding or not all(math.isfinite(x) for x in embedding):
                raise ValueError("Invalid stored embedding")
            row=[cid,doc,metadata,embedding]
            size+=len(canonical(row))
            if size>MAX_JOURNAL:
                raise ValueError("Rollback journal exceeds limit")
            result.append(row)
        if len(ids)<128:
            break
    if len({r[0] for r in result})!=len(result):
        raise ValueError("Unexpected duplicate index row")
    return sorted(result,key=lambda r:r[0])


def delete_rows(store,rows):
    for i in range(0,len(rows),128):
        store.collection.delete(ids=[x[0] for x in rows[i:i+128]])


def write_rows(store,name,rows):
    current=vector_rows(store,name)
    if current==rows:
        return
    if current:
        delete_rows(store,current)
    if rows:
        # Keep individual requests bounded even for a large preexisting index.
        for n in range(0,len(rows),128):
            batch=rows[n:n+128]
            store.collection.add(ids=[x[0] for x in batch],documents=[x[1] for x in batch],
                                 metadatas=[x[2] for x in batch],embeddings=[x[3] for x in batch])
    if vector_rows(store,name)!=rows:
        raise RuntimeError("Index rollback verification failed")


def file_bytes(path):
    if path.is_symlink() or getattr(path,"is_junction",lambda:False)():
        raise ValueError("Linked source")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size>MAX_DOC:
        raise ValueError("Invalid source file")
    return path.read_bytes()


def file_digest(data):
    return None if data is None else sha(data)


def verify_plan(p,plan):
    for mode,group in plan["groups"].items():
        if mode not in p.admin_modes or p.knowledge_bases[mode]["collection"]!=group["collection"]:
            raise ValueError("Collection changed")
        if source_state(p,mode)[2]!=group["version"]:
            raise ValueError("Preview is stale; repeat preview")


def make_before(p,plan):
    result={}
    vector_count=0
    bytes_count=0
    for mode,group in plan["groups"].items():
        target=root_for(p,mode)
        store=p.vector_stores[mode]
        docs={}
        for item in group["items"]:
            if item["action"] not in ("index","delete"):
                continue
            name=filename(item["name"])
            source=file_bytes(target/name)
            if file_digest(source)!=group["files"].get(name):
                raise ValueError("Source changed during backup")
            old=vector_rows(store,name)
            if plan["kind"]=="sync" and item["action"]=="index" and source!=item["data"]:
                raise ValueError("Source changed during synchronization")
            vector_count+=len(old)
            entry={"source":None if source is None else base64.b64encode(source).decode("ascii"),
                   "expected_after":file_digest(item["data"]) if plan["kind"]!="sync" else file_digest(source),
                   "vectors":old}
            bytes_count+=len(canonical(entry))
            if vector_count>MAX_ROWS or bytes_count>MAX_JOURNAL:
                raise ValueError("Rollback journal exceeds limit; split batch")
            docs[name]=entry
        result[mode]={"collection":group["collection"],"index_config":store._index_config_hash(),
                      "source_dir":str(target.resolve()),"documents":docs,
                      "objects":p.object_registry.objects(mode) if p.knowledge_bases[mode].get("catalog") else None}
    return result


def restore_before(p,before):
    # Validate all mappings and source digests before recovering any mode.
    for mode,group in before.items():
        store=p.vector_stores[mode]
        root=root_for(p,mode)
        if mode not in p.admin_modes or p.knowledge_bases[mode]["collection"]!=group["collection"] or store._index_config_hash()!=group["index_config"] or str(root.resolve())!=group["source_dir"]:
            raise ValueError("Recovery configuration mismatch")
        for name,doc in group["documents"].items():
            old=None if doc["source"] is None else base64.b64decode(doc["source"],validate=True)
            actual=file_digest(file_bytes(root/filename(name)))
            if actual not in (file_digest(old),doc["expected_after"]):
                raise ValueError("Source changed outside failed operation")
    for mode,group in before.items():
        store=p.vector_stores[mode]
        root=root_for(p,mode)
        for name,doc in group["documents"].items():
            old=None if doc["source"] is None else base64.b64decode(doc["source"],validate=True)
            target=root/filename(name)
            if old is None:
                if target.exists():
                    target.unlink()
            elif file_bytes(target)!=old:
                atomic(target,old)
            write_rows(store,name,doc["vectors"])
            if file_bytes(target)!=old:
                raise RuntimeError("Source rollback verification failed")
        if group["objects"] is not None:
            p.object_registry.replace(mode,group["objects"])
            if canonical(p.object_registry.objects(mode))!=canonical(sorted(group["objects"],key=lambda x:x[0]["object_id"])):
                raise RuntimeError("Catalog rollback verification failed")


def finish(admin,gid,members,phase,status,error=None,counts=None):
    with admin.state.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE batch_groups SET phase=?,updated=?,error=? WHERE id=?",(phase,time.time(),error,gid))
        for mode,job in members.items():
            db.execute("UPDATE jobs SET status=?,phase=?,updated=?,result=?,error=? WHERE id=?",
                       (status,phase,time.time(),None if counts is None else counts.get(mode,0),error,job))
        db.execute("INSERT INTO audit VALUES (?,?,?)",(time.time(),"batch_"+phase,gid))


def apply_plan(admin,p,gid,members,plan):
    directory=group_path(admin.root,gid)
    with ExitStack() as stack:
        try:
            for mode in sorted(members):
                stack.enter_context(p.admin_gate.write(mode))
            verify_plan(p,plan)
            before=make_before(p,plan)
            verify_plan(p,plan)
            raw=canonical(before)
            if len(raw)>MAX_JOURNAL:
                raise ValueError("Rollback journal exceeds limit")
            directory.mkdir(parents=True,exist_ok=False)
            atomic(directory/"before.json",raw)
            atomic(directory/"sha256.txt",sha(raw).encode("ascii"))
            # Only after the verified before-image is durable can any write begin.
            finish(admin,gid,members,"batch_writing","running")
        except Exception as exc:
            finish(admin,gid,members,"batch_rejected","failed",type(exc).__name__)
            return
        try:
            counts={}
            for mode,group in plan["groups"].items():
                store=p.vector_stores[mode]
                root=root_for(p,mode)
                work=directory/"incoming"/mode
                work.mkdir(parents=True)
                for item in group["items"]:
                    name=filename(item["name"])
                    if item["action"] in ("index","delete") and file_digest(file_bytes(root/name))!=group["files"].get(name):
                        raise ValueError("Source changed before write")
                    if item["action"]=="index":
                        if plan["kind"]=="sync" and file_bytes(root/name)!=item["data"]:
                            raise ValueError("Source changed after preview")
                        atomic(work/name,item["data"])
                        if plan["kind"]!="sync":
                            atomic(root/name,item["data"])
                    elif item["action"]=="delete":
                        if plan["kind"]=="clear":
                            if (root/name).exists():
                                (root/name).unlink()
                        elif (root/name).exists():
                            raise ValueError("Source appeared after preview")
                        rows=vector_rows(store,name)
                        if rows:
                            delete_rows(store,rows)
                updated=store.sync_data_directory(work,delete_missing=False)
                statuses=preview(store,work)
                for item in group["items"]:
                    if item["action"]=="index" and (statuses.get(item["name"])!="current" or file_digest(file_bytes(root/item["name"]))!=sha(item["data"])):
                        raise RuntimeError("Imported document verification failed")
                    if item["action"]=="delete" and (vector_rows(store,item["name"]) or (root/item["name"]).exists()):
                        raise RuntimeError("Mirror deletion verification failed")
                if "objects" in group:
                    p.object_registry.replace(mode,group["objects"])
                if plan["kind"]=="clear" and (store.collection.count()!=0 or store._list_data_files(root)):
                    raise RuntimeError("Clear verification failed")
                counts[mode]=updated+sum(i["action"]=="delete" for i in group["items"])
            finish(admin,gid,members,"batch_verified","succeeded",counts=counts)
        except Exception as exc:
            try:
                restore_before(p,before)
                finish(admin,gid,members,"batch_rolled_back","failed",type(exc).__name__)
            except Exception:
                finish(admin,gid,members,"recovery_required","failed",type(exc).__name__)
                raise
        finally:
            # Keep durable before-images for audit and offline recovery.
            if (directory/"incoming").is_dir():
                shutil.rmtree(directory/"incoming",ignore_errors=True)


class Manager:
    def __init__(self):
        self.lock=RLock()
        self.staged={}

    def cleanup(self):
        for key in list(self.staged):
            if self.staged[key][0]<time.monotonic():
                self.staged.pop(key)[3].cancel()

    def expire(self,token):
        with self.lock:
            self.staged.pop(token,None)

    def stage(self,plan,session):
        with self.lock:
            self.cleanup()
            if len(self.staged)>=MAX_PREVIEWS:
                raise ValueError("Too many pending previews; cancel or wait")
            token=secrets.token_hex(24)
            timer=Timer(TTL,self.expire,args=(token,))
            self.staged[token]=(time.monotonic()+TTL,session,plan,timer)
            timer.daemon=True
            timer.start()
            return token

    def cancel(self,token,session):
        with self.lock:
            self.cleanup()
            entry=self.staged.get(token)
            if entry is None or entry[1]!=session:
                raise ValueError("Preview missing or expired")
            self.staged.pop(token)[3].cancel()

    def queue(self,token,session,admin,p):
        with p.admin_gate.condition,self.lock,admin.state.db() as db:
            self.cleanup()
            entry=self.staged.get(token)
            if entry is None or entry[1]!=session:
                raise ValueError("Preview missing or expired")
            plan=entry[2]
            if plan["rejected"]:
                raise ValueError("Preview has rejected documents")
            db.execute("BEGIN IMMEDIATE")
            if pending(db) or any(m in p.admin_gate.blocked for m in plan["groups"]):
                raise ValueError("Another synchronization or recovery pending")
            verify_plan(p,plan)
            if not any(i["action"] in ("index","delete") for g in plan["groups"].values() for i in g["items"]):
                self.staged.pop(token)[3].cancel()
                return {"group":None,"jobs":{},"unchanged":True}
            gid=secrets.token_hex(16)
            members={mode:secrets.token_hex(16) for mode in plan["groups"]}
            init_table(db)
            db.execute("INSERT INTO batch_groups VALUES (?,?,?,?,?)",(gid,"queued",json.dumps(members),time.time(),None))
            for mode,job in members.items():
                db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",(job,mode,"queued","batch_queued",time.time(),None,None))
            db.execute("INSERT INTO audit VALUES (?,?,?)",(time.time(),"batch_queued",gid))
            db.commit()
            self.staged.pop(token)[3].cancel()
            try:
                admin.executor.submit(apply_plan,admin,p,gid,members,plan)
            except Exception:
                finish(admin,gid,members,"batch_rejected","failed","ExecutorUnavailable")
                raise
            return {"group":gid,"jobs":members,"unchanged":False}
