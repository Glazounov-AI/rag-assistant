"""F12-B1 API acceptance; real local Chroma/SQLite, fake provider, no network."""
import base64
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
from threading import Event
import zipfile

REPO=Path(__file__).resolve().parents[2]

def invoke(root,step,expected=0):
    assert sys.version_info[:3]==(3,14,4)
    env={k:v for k,v in os.environ.items() if not k.startswith(("RAG_","OPENAI_","GIGACHAT_"))}
    env.update(PYTHONPATH=str(REPO/"assistant_api"),RAG_DB_DIR=str(root/"db"),RAG_ADMIN_ROOT=str(root/"rag"),RAG_ADMIN_ENABLED="1",RAG_RATE_LIMIT_ENABLED="false",ANONYMIZED_TELEMETRY="False")
    result=subprocess.run([sys.executable,str(Path(__file__).resolve()),step,str(root)],env=env,cwd=root,timeout=150)
    assert result.returncode==expected,(step,result.returncode)

def setup(root):
    profiles=root/"profiles"
    profiles.mkdir()
    (profiles/"docs").mkdir()
    (profiles/"prompt.md").write_text("Use sources.",encoding="utf-8")
    (profiles/"other.json").write_text(json.dumps(dict(mode="other",collection="other_kb",data_dir="docs",prompt_file="prompt.md",model="gpt-4o-mini",temperature=.2,max_tokens=100,top_k=3,max_query_length=1000,rate_limit_per_minute=5,cache_enabled=False,log_content=False)))
    invoke(root,"bootstrap")

def test_B01_B02_group_and_assignment(tmp_path):
    setup(tmp_path)
    invoke(tmp_path,"groups")

def test_B03_zip_security(tmp_path):
    setup(tmp_path)
    invoke(tmp_path,"security")

def test_B04_stale_concurrency_and_rollback(tmp_path):
    setup(tmp_path)
    invoke(tmp_path,"rollback")

def test_B04_interrupted_group_offline_recovery(tmp_path):
    setup(tmp_path)
    invoke(tmp_path,"crash",73)
    invoke(tmp_path,"recover")
    invoke(tmp_path,"recovered")

def test_B07_managed_directory_and_mirror(tmp_path):
    setup(tmp_path)
    invoke(tmp_path,"mirror")


def worker(step,root):
    from admin.state import password_hash
    os.environ["RAG_ADMIN_PASSWORD_HASH"]=password_hash("local-test-password")
    if step=="bootstrap":
        os.environ["RAG_PROFILES_DIR"]=str(root/"profiles")
        import bootstrap
        sys.argv=["bootstrap","--offline-confirmed"]
        bootstrap.main()
        return
    if step=="recover":
        import sqlite3
        with sqlite3.connect(root/"db"/"admin"/"admin.db") as db:
            gid,=db.execute("SELECT id FROM batch_groups WHERE phase='batch_writing'").fetchone()
        from admin.batch_recovery import run
        run(gid,root.parent/(root.name+"-recovery-backup"))
        return
    from providers import Embedding,ProviderUnavailable
    from providers.registry import registry
    from fastapi.testclient import TestClient
    from api import app
    calls=[]
    fail={"enabled":False}
    entered=Event()
    release=Event()
    class Fake:
        def embed(self,**kw):
            calls.append(kw["text"])
            if step=="crash" and "CRASH NOW" in kw["text"]:
                os._exit(73)
            if "HOLD WORKER" in kw["text"]:
                entered.set()
                if not release.wait(25):
                    raise RuntimeError("Test worker barrier expired")
            if fail["enabled"] and "FAIL" in kw["text"]:
                raise ProviderUnavailable("test failure")
            return Embedding([1.,0.,0.,0.],1)
    registry.embedding=lambda *a,**kw:Fake()

    def enc(value):return base64.b64encode(value.encode() if isinstance(value,str) else value).decode()
    def files(*entries,collection=None,policy="update"):
        body={"kind":"files","policy":policy,"files":[{"name":n,"content":enc(v)} for n,v in entries]}
        if collection is not None:body["collection"]=collection
        return body
    def archive(entries):
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w",compression=zipfile.ZIP_DEFLATED) as z:
            for n,v in entries:z.writestr(n,v)
        return b.getvalue()
    def manifest(rows):return json.dumps({"schema_version":1,"documents":[{"path":n,"collection":c} for n,c in rows]})

    with TestClient(app,base_url="https://testserver") as c:
        end=time.monotonic()+15
        while app.state.pipeline is None and time.monotonic()<end:time.sleep(.05)
        p=app.state.pipeline
        assert p is not None and not p.profile_errors
        assert c.post("/admin/api/batch/preview",json=files(("a.md","abc"))).status_code==401
        r=c.post("/admin/api/auth/login",json={"password":"local-test-password"})
        assert r.status_code==200,r.text
        h={"X-CSRF-Token":r.json()["csrf"]}
        assert c.post("/admin/api/batch/preview",json=files(("a.md","abc"))).status_code==403

        def prev(body,expected=200):
            n=len(calls)
            response=c.post("/admin/api/batch/preview",headers=h,json=body)
            assert response.status_code==expected,response.text
            assert len(calls)==n,"Preview paid call"
            return response.json()
        def commit(plan,expected=202):
            r=c.post("/admin/api/batch/commit",headers=h,json={"token":plan["token"],"confirmed":True})
            assert r.status_code==expected,r.text
            return r.json()
        def wait(result,status="succeeded",phase="batch_verified"):
            if not result.get("jobs"):return
            end=time.monotonic()+15
            while time.monotonic()<end:
                rows=[c.get("/admin/api/jobs/"+j).json() for j in result["jobs"].values()]
                if all(r["status"] in ("succeeded","failed","interrupted") for r in rows) and not p.admin_gate.writers:
                    assert all(r["status"]==status and r["phase"]==phase for r in rows),rows
                    return
                time.sleep(.05)
            raise AssertionError("Batch timeout")
        def cancel(plan):
            assert c.post("/admin/api/batch/cancel",headers=h,json={"token":plan["token"]}).status_code==200
        def count(mode,name):
            return len(p.vector_stores[mode].collection.get(where={"source":name},include=[])["ids"])
        default=root/"rag"/"documents"/"default"
        other=root/"rag"/"documents"/"other"
        if step=="groups":
            plan=prev(files(("a.md","first document"),("b.txt","second document")))
            assert {r["status"] for r in plan["rows"]}=={"new"}
            assert count("default","a.md")==0 and not (default/"a.md").exists()
            wait(commit(plan))
            assert count("default","a.md")==1 and count("default","b.txt")==1
            plan=prev(files(("a.md","first document")))
            assert plan["rows"][0]["status"]=="current"
            assert commit(plan)["unchanged"]
            plan=prev(files(("a.md","changed"),policy="skip"))
            assert plan["rows"][0]["action"]=="skip"
            assert commit(plan)["unchanged"]
            plan=prev(files(("a.md","changed"),policy="reject"))
            assert plan["rejected"]
            commit(plan,409)
            cancel(plan)
            plan=prev(files(("a.md","changed")))
            wait(commit(plan))
            assert (default/"a.md").read_text()=="changed" and count("default","b.txt")==1
            # A missing source never deletes its old index during ordinary import.
            (default/"b.txt").unlink()
            data=archive([("manifest.json",manifest([("x/a.md","default"),("y/c.md","other_kb")])),("x/a.md","new revision"),("y/c.md","other document")])
            plan=prev({"kind":"zip","zip":enc(data)})
            assert {r["collection"] for r in plan["rows"]}=={"default","other_kb"}
            wait(commit(plan))
            assert count("default","b.txt")==1 and count("other","c.md")==1
            prev({"kind":"zip","zip":enc(data),"collection":"default"},422)
            prev(files(("z.md","content"),collection="missing"),422)
            prev(files(("A.md","different"),("a.md","different")),422)
            assert not (default/"z.md").exists()
        elif step=="security":
            for name in ("../escape.md","/absolute.md","C:/escape.md","x\\escape.md","nested/a.md"):
                prev({"kind":"zip","zip":enc(archive([(name,"bad")]))},422)
            link=zipfile.ZipInfo("link.md")
            link.create_system=3;link.external_attr=(stat.S_IFLNK|0o777)<<16
            prev({"kind":"zip","zip":enc(archive([(link,"../outside")]))},422)
            prev({"kind":"zip","zip":enc(archive([("big.md","A"*500000)]))},422)
            prev({"kind":"zip","zip":enc(archive([("manifest.json",manifest([("a.md","default")])),("a.md","ok"),("extra.md","not assigned")]))},422)
            prev(files(("a.md","<!-- object\n{\"collection\":\"other_kb\"}\n-->\nHello")),422)
            assert not list(default.iterdir()) and not calls
        elif step=="rollback":
            wait(commit(prev(files(("a.md","old")))))
            plan=prev(files(("a.md","new")))
            (default/"a.md").write_text("external drift")
            commit(plan,409);cancel(plan)
            assert count("default","a.md")==1
            (default/"a.md").write_text("old")
            before=p.vector_stores["default"].get_index_version()
            # Two independent previews cannot commit while the first worker holds the write gate.
            first=prev(files(("hold.md","HOLD WORKER")))
            second=prev(files(("queued.md","later")))
            try:
                running=commit(first)
                assert entered.wait(10)
                commit(second,409)
                commit(first,409)
            finally:
                release.set()
            wait(running)
            cancel(second)
            before=p.vector_stores["default"].get_index_version()
            # Same preview token is single-use; a later job is rejected while worker is pending.
            fail["enabled"]=True
            data=archive([("manifest.json",manifest([("a.md","default"),("z.md","other_kb")])),("a.md","changed"),("z.md","FAIL")])
            plan=prev({"kind":"zip","zip":enc(data)})
            result=commit(plan)
            commit(plan,409)
            wait(result,"failed","batch_rolled_back")
            assert (default/"a.md").read_text()=="old" and not (other/"z.md").exists()
            assert p.vector_stores["default"].get_index_version()==before and count("other","z.md")==0
            assert not p.admin_gate.blocked
            assert (root/"rag"/"batch-journals"/result["group"]/"before.json").is_file()
        elif step=="crash":
            wait(commit(prev(files(("a.md","old")))))
            data=archive([("manifest.json",manifest([("a.md","default"),("z.md","other_kb")])),("a.md","changed"),("z.md","CRASH NOW")])
            wait(commit(prev({"kind":"zip","zip":enc(data)})))
            raise AssertionError("Expected injected process exit")
        elif step=="recovered":
            assert (default/"a.md").read_text()=="old" and count("default","a.md")==1
            assert not (other/"z.md").exists() and count("other","z.md")==0 and not calls
            assert not p.admin_gate.blocked
        elif step=="mirror":
            wait(commit(prev(files(("a.md","keep"),("b.md","remove")))))
            (default/"b.md").unlink()
            (default/"c.md").write_text("new document")
            plan=prev({"kind":"sync","collection":"default","mirror":False})
            assert any(r["name"]=="b.md" and r["action"]=="skip" for r in plan["rows"])
            wait(commit(plan))
            assert count("default","b.md")==1 and count("default","c.md")==1
            plan=prev({"kind":"sync","collection":"default","mirror":True})
            assert any(r["name"]=="b.md" and r["action"]=="delete" for r in plan["rows"])
            assert c.post("/admin/api/batch/commit",headers=h,json={"token":plan["token"],"confirmed":False}).status_code==422
            wait(commit(plan))
            assert count("default","b.md")==0
            prev({"kind":"sync","collection":"default","path":"/etc"},422)
            prev({"kind":"sync","collection":"unknown","mirror":True},422)

if __name__=="__main__":
    assert sys.version_info[:3]==(3,14,4)
    worker(sys.argv[1],Path(sys.argv[2]))
