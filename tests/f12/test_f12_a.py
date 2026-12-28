"""F12-A isolated acceptance. Real SQLite/Chroma/FastAPI; deterministic fake providers.
Every stage runs in a fresh process with a disposable DB root and no network.
Requires Python 3.14.4 and the pinned dependencies.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

REPO=Path(__file__).resolve().parents[2]
LEGACY=REPO/"deployment"/"legacy"
TEST_KEY="f12-test-key"
ADMIN_PASS="f12-local-test-password"


def invoke(root,step,**extra):
    assert sys.version_info[:3]==(3,14,4), "F12 requires Python 3.14.4"
    env={k:v for k,v in os.environ.items() if not k.startswith(("RAG_","OPENAI_","GIGACHAT_"))}
    env.update(PYTHONPATH=str(REPO/"assistant_api"),RAG_DB_DIR=str(root/"db"),RAG_ADMIN_ROOT=str(root/"rag"),
               RAG_ADMIN_ENABLED="1",RAG_RATE_LIMIT_ENABLED="false",ANONYMIZED_TELEMETRY="False",PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    subprocess.run([sys.executable,str(Path(__file__).resolve()),step,str(root)],env=env,cwd=root,check=True,timeout=120)


def test_A01_clean(tmp_path):
    invoke(tmp_path,"clean")
    invoke(tmp_path,"restart_empty")


def test_A02_demo(tmp_path):
    invoke(tmp_path,"demo")
    invoke(tmp_path,"demo_restart")


def test_A03_restart_and_ui(tmp_path):
    invoke(tmp_path,"demo")
    invoke(tmp_path,"drift")
    invoke(tmp_path,"demo_restart")
    invoke(tmp_path,"edit_delete")
    invoke(tmp_path,"restart_empty")


def test_A04_missing_and_unavailable_provider(tmp_path):
    invoke(tmp_path,"clean")
    invoke(tmp_path,"unavailable",OPENAI_API_KEY="fake-key")


def test_A05_empty_unknown(tmp_path):
    invoke(tmp_path,"empty_unknown")


def test_A06_bootstrap(tmp_path):
    profiles=tmp_path/"profiles"
    profiles.mkdir()
    (profiles/"docs").mkdir()
    (profiles/"prompt.md").write_text("Use sources only.",encoding="utf-8")
    manifest=dict(mode="custom",collection="custom_kb",data_dir="docs",prompt_file="prompt.md",
                  model="gpt-4o-mini",temperature=0.2,max_tokens=100,top_k=3,
                  max_query_length=1000,rate_limit_per_minute=5,cache_enabled=False,log_content=False)
    (profiles/"custom.json").write_text(json.dumps({**manifest,"collection":"default"}),encoding="utf-8")
    invoke(tmp_path,"invalid",RAG_PROFILES_DIR=str(profiles))
    (profiles/"custom.json").write_text(json.dumps(manifest),encoding="utf-8")
    invoke(tmp_path,"custom",RAG_PROFILES_DIR=str(profiles))
    (profiles/"custom.json").write_text("invalid json",encoding="utf-8")
    invoke(tmp_path,"custom_restart",RAG_PROFILES_DIR=str(profiles))


def test_A07_upgrade_synthetic_SD(tmp_path):
    # Local F12-C acceptance always supplies the exact SD Git archive. The
    # stand-alone RAG CI has no SD checkout and exercises the same migration
    # assertions with a clearly labelled, synthetic package contract.
    package_dir=tmp_path/"packages"
    package_dir.mkdir()
    archive=tmp_path/"sd-package.zip"
    import zipfile
    if os.getenv("F12_SD_SOURCE"):
        sd=Path(os.environ["F12_SD_SOURCE"])
        subprocess.run([sys.executable,str(sd/"scripts"/"build_rag_package.py"),str(archive)],check=True)
    else:
        if os.getenv("F12_REQUIRE_SD_SOURCE")=="1":
            raise RuntimeError("Exact SD source is required for F12-C acceptance")
        print("A07 fixture: synthetic stand-alone CI package (not SD integration)")
        fields={"domain":"it_support","category":"VPN","subcategory":None,"intent":"report_issue",
                "confidence":0.9,"needs_clarification":False}
        schema={"type":"object","properties":{k:{"type":("null" if v is None else "boolean" if isinstance(v,bool) else "number" if isinstance(v,float) else "string")} for k,v in fields.items()},
                "required":list(fields),"additionalProperties":False}
        def js(x): return json.dumps(x).encode()
        files={"docs/synthetic.md":b"Fixture document for migration.", "prompt.md":b"Use only sources.",
               "profiles/sd.json":js(dict(mode="it_service_desk",collection="it_service_desk_kb",data_dir="../docs",prompt_file="../prompt.md",
                model="gpt-4o-mini",top_k=3,max_tokens=100,max_query_length=1000,rate_limit_per_minute=5,
                temperature=0,cache_enabled=False,log_content=False)),"schema.json":js(schema)}
        for name in ("it_service_desk_classifier","it_service_desk_semantic"):
            files["generation/"+name+".json"]=js(dict(profile=name,version="v1",model="gpt-4o-mini",prompt_file="../prompt.md",schema_file="../schema.json"))
        manifest=dict(format_version=1,package_id="it-service-desk",package_version="1.0.0",retrieval_profiles="profiles",
                      generation_profiles="generation",files={k:hashlib.sha256(v).hexdigest() for k,v in files.items()})
        with zipfile.ZipFile(archive,"w") as z:
            for name,content in files.items(): z.writestr(name,content)
            z.writestr("manifest.json",js(manifest))
    with zipfile.ZipFile(archive) as z:
        z.extractall(package_dir/"it-service-desk")
    creds=tmp_path/"clients.json"
    creds.write_text(json.dumps([{"id":"sd","sha256":hashlib.sha256(TEST_KEY.encode()).hexdigest(),
       "query":["it_service_desk"],"retrieve":["it_service_desk"],
       "generate":["it_service_desk_classifier","it_service_desk_semantic"]}]),encoding="utf-8")
    kwargs=dict(RAG_PACKAGES_DIR=str(package_dir),RAG_CLIENTS_FILE=str(creds),
                RAG_ADMIN_CREDENTIAL_DB=str(tmp_path/"credentials.db"),RAG_API_AUTH_ENABLED="true")
    invoke(tmp_path,"legacy_setup",**kwargs)
    invoke(tmp_path,"legacy_upgrade",**kwargs)
    invoke(tmp_path,"legacy_check",**kwargs)
    invoke(tmp_path,"legacy_restore",**kwargs)


def worker(step,root):
    from admin.state import password_hash,State
    os.environ["RAG_ADMIN_PASSWORD_HASH"]=password_hash(ADMIN_PASS)
    from providers import Completion,Embedding,ProviderUnavailable
    from providers.registry import registry
    calls={"embedding":0,"completion":0}
    class Fake:
        def embed(self,**kw):
            calls["embedding"]+=1
            return Embedding([1.,0.,0.,0.],1)
        def complete(self,**kw):
            calls["completion"]+=1
            content="Synthetic response"
            if kw.get("schema_name")=="it_service_desk_classifier":
                content=json.dumps(dict(domain="it_support",category="VPN",subcategory=None,intent="report_issue",confidence=0.9,needs_clarification=False))
            return Completion(content,kw["model"],1,1,"stop",None)
    registry.embedding=lambda *a,**kw:Fake()
    registry.generation=lambda *a,**kw:Fake()
    import bootstrap,universal as u
    from vector_store import VectorStore
    from admin.process_lock import ProcessLock
    import chromadb
    from paths import DEFAULT_CHROMADB_PATH
    from fastapi.testclient import TestClient

    def names():
        return {getattr(c,"name",c) for c in chromadb.PersistentClient(path=str(DEFAULT_CHROMADB_PATH)).list_collections()}

    def apply(**kwargs):
        lock=ProcessLock(root/"db"/"admin"/"owner.lock")
        lock.acquire()
        try:
            data,plan,effective=bootstrap.prepare(upgrade=kwargs.get("upgrade",False),legacy_dir=kwargs.get("legacy_dir"))
            bootstrap.apply(data,plan,effective,upgrade=kwargs.get("upgrade",False),demo=kwargs.get("demo",False))
        finally:
            lock.close()

    def wait(c):
        from api import app
        end=time.monotonic()+15
        while time.monotonic()<end:
            if app.state.pipeline is not None:
                assert not app.state.pipeline.profile_errors,app.state.pipeline.profile_errors
                return app.state.pipeline
            time.sleep(.05)
        raise AssertionError("Pipeline initialization timeout: "+str(app.state.index_error))

    def login(c):
        r=c.post("/admin/api/auth/login",json={"password":ADMIN_PASS})
        assert r.status_code==200,r.text
        return {"X-CSRF-Token":r.json()["csrf"]}

    if step=="demo":
        apply(demo=True)
        assert names()=={"default"}
        assert calls["embedding"]>0
        (root/"demo-index.txt").write_text(VectorStore("default").get_index_version(),encoding="utf-8")
        assert list((root/"rag"/"documents"/"default").iterdir())==[root/"rag"/"documents"/"default"/"default.md"]
        return
    if step=="drift":
        path=root/"rag"/"documents"/"default"/"default.md"
        path.write_text("Changed source not synchronized",encoding="utf-8")
        return
    if step=="invalid":
        try:
            apply()
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid bootstrap accepted")
        assert not u.FILE.exists() and not bootstrap.legacy_index()
        return
    if step=="custom":
        apply()
        assert names()=={"default","custom_kb"} and calls["embedding"]==0
        return
    if step=="legacy_setup":
        from admin.credentials import Credentials
        Credentials.initialize(root/"credentials.db",ADMIN_PASS)
        from integration_packages import retrieval
        old=json.loads((LEGACY/"profiles.json").read_text(encoding="utf-8"))
        # Simulate the old persistent sources and existing Chroma records.
        for mode,entry in old.items():
            src=root/"rag"/"documents"/mode
            src.mkdir(parents=True)
            (src/"existing.md").write_text("Existing source "+mode,encoding="utf-8")
            entry["data_dir"]=str(src)
        entries=retrieval(os.environ["RAG_PACKAGES_DIR"],old)
        for mode,p in entries.items():
            store=VectorStore.create(p["collection"])
            first=next(iter(store._list_data_files(Path(p["data_dir"]))))
            store.collection.add(ids=["old_"+mode],documents=["Existing source"],embeddings=[[1.,0.,0.,0.]],metadatas=[{"source":first.name}])
        from admin.profile_settings import table
        state=State(root/"db"/"admin"/"admin.db")
        with state.db() as db:
            table(db)
            db.execute("INSERT INTO profile_settings VALUES (?,?)",("support",json.dumps(dict(top_k=7,max_tokens=200,temperature=0.5))))
        def records(c):
            rows=chromadb.PersistentClient(path=str(DEFAULT_CHROMADB_PATH)).get_collection(c,embedding_function=None).get(include=["documents","metadatas","embeddings"])
            return {"ids":rows["ids"],"documents":rows["documents"],"metadatas":rows["metadatas"],"embeddings":[list(map(float,x)) for x in rows["embeddings"]]}
        (root/"prior.json").write_text(json.dumps({c:records(c) for c in names()}))
        (root/"secrets-sha.json").write_text(json.dumps({name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in ("credentials.db","clients.json")}))
        return
    if step=="legacy_upgrade":
        from admin.backup import transfer
        # The backup must not overlap the source. Store it beside the test root.
        # Test fixture data lives under root, but backup.transfer expects only db/rag
        # and supports ancillary files in the root. Use a distinct sibling.
        backup=root.parent/(root.name+"-backup")
        sys.argv=["bootstrap","--offline-confirmed","--upgrade","--legacy-dir",str(LEGACY),"--backup",str(backup)]
        bootstrap.main()
        assert backup.joinpath("manifest.json").is_file()
        assert calls=={"embedding":0,"completion":0}
        return

    if step=="legacy_restore":
        from admin.backup import transfer,inventory
        backup=root.parent/(root.name+"-backup")
        target=root.parent/(root.name+"-restored")
        transfer(backup,target,restore=True)
        expected=json.loads((backup/"manifest.json").read_text())
        actual=inventory(target)
        # Restore deliberately revokes administrative sessions. All other
        # files, including Chroma and credentials, must be byte-identical.
        mutable={"db/admin/admin.db","db/admin/admin.db-wal","db/admin/admin.db-shm"}
        assert {k:v for k,v in actual.items() if k not in mutable}=={k:v for k,v in expected.items() if k not in mutable}
        import sqlite3
        with sqlite3.connect(target/"db/admin/admin.db") as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()==(0,)
            assert json.loads(db.execute("SELECT payload FROM profile_settings WHERE mode='support'").fetchone()[0])["top_k"]==7
        assert not (target/"rag"/"configuration-v1.json").exists()
        assert calls=={"embedding":0,"completion":0}
        return

    from api import app
    with TestClient(app,base_url="https://testserver") as c:
        p=wait(c)
        assert calls=={"embedding":0,"completion":0},calls
        assert c.get("/health").status_code==200
        assert c.get("/admin/").status_code==200
        if step in ("clean","restart_empty","unavailable","empty_unknown"):
            assert names()=={"default"}
            assert set(p.knowledge_bases)=={"default"}
            assert p.vector_store.collection.count()==0
            if step!="unavailable":
                assert c.get("/health/ready").status_code==503
            r=c.post("/query",json={"query":"anything"})
            assert r.status_code==200 and r.json()["model"]=="local-no-context",r.text
            assert r.json()["usage"]=={"input_tokens":0,"output_tokens":0,"embedding_tokens":0}
            if step=="restart_empty" and (root/"edited").exists():
                assert p.knowledge_bases["default"]["top_k"]==7
                assert not (root/"rag"/"documents"/"default"/"default.md").exists()
            if step=="empty_unknown":
                assert c.post("/query",json={"query":"q","mode":"unknown"}).status_code==422
                try:
                    VectorStore("unknown")
                except Exception:
                    pass
                else:
                    raise AssertionError("Unknown collection opened")
                assert names()=={"default"}
            if step=="unavailable":
                import providers.readiness as probe
                def unavailable(*a,**kw): raise ProviderUnavailable("test")
                probe.list_models=unavailable
                assert c.get("/health/ready").status_code==503
                # A nonempty collection must not misreport an unavailable provider as empty.
                p.vector_store.collection.add(ids=["test"],documents=["test"],embeddings=[[1.,0.,0.,0.]],metadatas=[{"source":"test.md"}])
                registry.embedding=unavailable
                assert c.post("/query",json={"query":"q"}).status_code==503
            assert calls["completion"]==0
        elif step=="demo_restart":
            assert names()=={"default"} and p.vector_store.collection.count()>0
            assert p.vector_store.get_index_version()==(root/"demo-index.txt").read_text()
            r=c.post("/query",json={"query":"Янтарный маяк 4729"})
            assert r.status_code==200 and r.json()["retrieved_sources"],r.text
            assert {x["source"] for x in r.json()["retrieved_sources"]}=={"default.md"}
        elif step=="edit_delete":
            h=login(c)
            r=c.get("/admin/api/ui/profile",params={"mode":"default"}).json()
            saved={**r["saved"],"mode":"default","revision":r["revision"],"top_k":7}
            assert c.put("/admin/api/ui/profile",json=saved,headers=h).status_code==200
            doc=c.get("/admin/api/source",params={"mode":"default","name":"default.md"}).json()
            assert c.post("/admin/api/source/delete",json={"mode":"default","name":"default.md","revision":doc["revision"]},headers=h).status_code==200
            assert c.post("/admin/api/sync/jobs",json={"mode":"default"},headers=h).status_code==409
            r=c.post("/admin/api/sync/jobs",json={"mode":"default","confirm_mirror":True},headers=h)
            assert r.status_code==202,r.text
            job=r.json()["id"]
            end=time.monotonic()+15
            while time.monotonic()<end:
                row=c.get("/admin/api/jobs/"+job).json()
                if row["status"] in ("failed","succeeded"):
                    assert row["status"]=="succeeded",row
                    break
                time.sleep(.05)
            else:
                raise AssertionError("Job timeout")
            assert p.vector_store.collection.count()==0
            (root/"edited").touch()
        elif step=="custom_restart":
            before=u.FILE.read_bytes()
            # main's existing config fast path must not parse changed source manifests.
            sys.argv=["bootstrap","--offline-confirmed"]
            bootstrap.main()
            assert u.FILE.read_bytes()==before
            assert names()=={"default","custom_kb"}
            assert set(p.knowledge_bases)=={"default","custom"}
        elif step=="legacy_check":
            prior=json.loads((root/"prior.json").read_text())
            assert names()==set(prior)|{"default"}
            client=chromadb.PersistentClient(path=str(DEFAULT_CHROMADB_PATH))
            for name,rows in prior.items():
                current=client.get_collection(name,embedding_function=None).get(include=["documents","metadatas","embeddings"])
                assert {"ids":current["ids"],"documents":current["documents"],"metadatas":current["metadatas"],"embeddings":[list(map(float,x)) for x in current["embeddings"]]}==rows
            for name,digest in json.loads((root/"secrets-sha.json").read_text()).items():
                assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
            assert client.get_collection("default",embedding_function=None).count()==0
            assert p.default_mode=="support" and p.knowledge_bases["support"]["top_k"]==7
            assert (root/"rag"/"documents"/"support"/"existing.md").read_text()=="Existing source support"
            assert set(app.state.generation_profiles)=={"it_service_desk_classifier","it_service_desk_semantic"}
            login(c) # Existing credential database must be usable.
            assert c.post("/query",json={"mode":"it_service_desk","query":"q"}).status_code==401
            h={"X-API-Key":TEST_KEY}
            assert c.post("/query",json={"mode":"support","query":"q"},headers=h).status_code==403
            r=c.post("/query",json={"mode":"it_service_desk","query":"q"},headers=h)
            assert r.status_code==200 and r.json()["strategy"]=="semantic",r.text
            assert c.post("/retrieve",json={"mode":"it_service_desk","query":"q"},headers=h).status_code==200
            r=c.post("/generate",json={"profile":"it_service_desk_classifier","input":{"text":"VPN"}},headers=h)
            assert r.status_code==200 and r.json()["result"]["category"]=="VPN",r.text
        else:
            raise AssertionError(step)


if __name__=="__main__":
    assert sys.version_info[:3]==(3,14,4)
    worker(sys.argv[1],Path(sys.argv[2]))
