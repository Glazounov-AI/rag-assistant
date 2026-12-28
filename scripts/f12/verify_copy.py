"""Upgrade/backup/restore verification on a read-only offline copy of legacy data.

The copy is duplicated into a disposable container filesystem. The mounted input
is never opened by Chroma or SQLite. No provider keys, HTTP or network.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def snapshot():
    import chromadb
    from paths import DEFAULT_CHROMADB_PATH
    from bootstrap import existing_admin_rows
    client=chromadb.PersistentClient(path=str(DEFAULT_CHROMADB_PATH))
    items={}
    for info in client.list_collections():
        name=getattr(info,"name",info)
        c=client.get_collection(name,embedding_function=None)
        count=c.count()
        hashes={}
        for start in range(0,count,200):
            rows=c.get(offset=start,limit=200,include=["documents","metadatas","embeddings"])
            for i,key in enumerate(rows["ids"]):
                record=[rows["documents"][i],rows["metadatas"][i],list(map(float,rows["embeddings"][i]))]
                assert key not in hashes
                hashes[key]=hashlib.sha256(json.dumps(record,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest()
        assert len(hashes)==count
        items[name]={"count":count,"sha256":hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest(),"metadata":c.metadata}
    return {"collections":items,"settings":existing_admin_rows("profile_settings"),"migrations":existing_admin_rows("embedding_migrations")}

def main():
    assert sys.version_info[:3]==(3,14,4)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot",type=Path)
    parser.add_argument("--managed",action="store_true")
    parser.add_argument("--credential-relative")
    args=parser.parse_args()
    if args.snapshot:
        args.snapshot.write_text(json.dumps(snapshot(),sort_keys=True,ensure_ascii=False),encoding="utf-8")
        return
    from admin.backup import inventory, transfer
    source=Path("/clone/data")
    legacy=Path("/clone/legacy")
    assert (source/"db/chromadb").is_dir() and (source/"rag").is_dir()
    assert (legacy/"profiles.json").is_file()
    assert not (source/"rag/configuration-v1.json").exists(), "Expected pre-F12 offline source"
    assert not list(Path("/data").iterdir()), "Container /data must be empty"
    prior=inventory(source)
    clone_inventory=inventory(Path("/clone"))
    shutil.copytree(source,"/data",dirs_exist_ok=True)
    assert inventory(Path("/data"))==prior
    os.environ.update(RAG_DB_DIR="/data/db",RAG_ADMIN_ROOT="/data/rag",ANONYMIZED_TELEMETRY="False")
    if args.managed:
        os.environ["RAG_ADMIN_ENABLED"]="1"
    for folder,var in (("packages","RAG_PACKAGES_DIR"),("profiles","RAG_PROFILES_DIR"),("generation","RAG_GENERATION_PROFILES_DIR")):
        path=Path("/clone")/folder
        if path.is_dir(): os.environ[var]=str(path)
    acl=Path("/clone/config/clients.json")
    if acl.is_file(): os.environ["RAG_CLIENTS_FILE"]=str(acl)
    credential=None
    if args.credential_relative:
        credential=(Path("/data")/args.credential_relative).resolve()
        assert credential.is_relative_to(Path("/data")) and credential.is_file()
        os.environ["RAG_ADMIN_CREDENTIAL_DB"]=str(credential)
    with tempfile.TemporaryDirectory(prefix="f12-c-copy-") as directory:
        root=Path(directory)
        before=root/"before.json"; after=root/"after.json"
        def collect(path):
            subprocess.run([sys.executable,__file__,"--snapshot",str(path)],check=True,timeout=300)
            return json.loads(path.read_text(encoding="utf-8"))
        old=collect(before)
        assert old["collections"] and "default" not in old["collections"]
        backup=root/"backup"
        subprocess.run([sys.executable,"-m","bootstrap","--offline-confirmed","--upgrade","--legacy-dir",str(legacy),
                        "--backup",str(backup)],check=True,timeout=300)
        new=collect(after)
        assert set(new["collections"])==set(old["collections"])|{"default"}
        assert new["collections"]["default"]["count"]==0
        for name,value in old["collections"].items():
            # Legacy identity labelling may legitimately add metadata; old
            # metadata and every vector/document/ID must be preserved.
            item=new["collections"][name]
            assert item["count"]==value["count"] and item["sha256"]==value["sha256"],name
            for k,v in (value["metadata"] or {}).items():
                assert (item["metadata"] or {}).get(k)==v,(name,k)
        assert new["settings"]==old["settings"] and new["migrations"]==old["migrations"]
        data=Path("/data")
        for rel,digest in prior.items():
            if not rel.startswith(("db/chromadb/","db/admin/")):
                assert (data/rel).is_file() and sha(data/rel)==digest,rel
        from universal import load
        configuration=load()
        assert configuration["default_mode"]=="support" and configuration["retrieval"]["default"]["collection"]=="default"
        assert not list((data/"rag/documents/default").iterdir())
        if acl.is_file():
            from access_control import load_credentials
            load_credentials(str(acl),rag=True,modes=configuration["retrieval"],profiles=configuration["generation"])
        if credential:
            from admin.credentials import Credentials
            Credentials(credential).current()
            assert sha(credential)==prior[credential.relative_to(data).as_posix()]
        restored=root/"restored"
        transfer(backup,restored,restore=True)
        expected=json.loads((backup/"manifest.json").read_text())
        actual=inventory(restored)
        mutable={"db/admin/admin.db","db/admin/admin.db-wal","db/admin/admin.db-shm"}
        assert {k:v for k,v in actual.items() if k not in mutable}=={k:v for k,v in expected.items() if k not in mutable}
        if (restored/"db/admin/admin.db").is_file():
            import sqlite3
            with sqlite3.connect(restored/"db/admin/admin.db") as db:
                assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone():
                    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()==(0,)
        assert inventory(source)==prior and inventory(Path("/clone"))==clone_inventory
        print("Legacy collections:",len(old["collections"]),"records:",sum(v["count"] for v in old["collections"].values()))
        print("F12-C C03 OFFLINE COPY DATA/CONFIG/RESTORE PASS; original mount unchanged; ACL/credential structures checked when supplied.")

if __name__=="__main__":
    main()
