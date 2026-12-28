"""F12-B2 acceptance: isolated, actual Chroma/SQLite, no paid calls."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

REPO=Path(__file__).resolve().parents[2]
PASS="local-b2-test-password"


def invoke(root,step,*args,expected=0,**extra):
    assert sys.version_info[:3]==(3,14,4)
    env={k:v for k,v in os.environ.items() if not k.startswith(("RAG_","OPENAI_","GIGACHAT_"))}
    env.update(PYTHONPATH=str(REPO/"assistant_api"),RAG_DB_DIR=str(root/"db"),RAG_ADMIN_ROOT=str(root/"rag"),
               RAG_ADMIN_ENABLED="1",RAG_RATE_LIMIT_ENABLED="false",ANONYMIZED_TELEMETRY="False")
    env.update(extra)
    result=subprocess.run([sys.executable,str(Path(__file__).resolve()),step,str(root),*map(str,args)],
                          env=env,cwd=root,timeout=150)
    assert result.returncode==expected,(step,result.returncode)


def plan_file(root,name):
    return root.parent/(root.name+"-"+name+".json")


def backup_path(root,name):
    return root.parent/(root.name+"-"+name+"-backup")


def test_B05_clear_create_detach_delete_and_acl(tmp_path):
    invoke(tmp_path,"prepare_create")
    invoke(tmp_path,"apply",plan_file(tmp_path,"create"),backup_path(tmp_path,"create"))
    # ACL must be configured by the operator, never by configuration import.
    creds=plan_file(tmp_path,"clients")
    creds.write_text(json.dumps([{"id":"test-client","sha256":hashlib.sha256(b"test-b2-client").hexdigest(),
                                   "query":["other"],"retrieve":["other"],"generate":[]}]))
    invoke(tmp_path,"check_create_acl",RAG_CLIENTS_FILE=str(creds),RAG_API_AUTH_ENABLED="true")
    invoke(tmp_path,"exercise_clear_detach")
    # The previously valid plan cannot be used once a declared ACL references its profile.
    invoke(tmp_path,"apply",plan_file(tmp_path,"detach"),backup_path(tmp_path,"acl-refused"),expected=1,
           RAG_CLIENTS_FILE=str(creds),RAG_API_AUTH_ENABLED="true")
    invoke(tmp_path,"apply",plan_file(tmp_path,"detach"),backup_path(tmp_path,"detach"))
    invoke(tmp_path,"prepare_delete")
    invoke(tmp_path,"apply",plan_file(tmp_path,"delete"),backup_path(tmp_path,"delete"))
    invoke(tmp_path,"check_deleted")


def test_B06_portability_validation_idempotence(tmp_path):
    source=tmp_path/"source"
    target=tmp_path/"target"
    source.mkdir();target.mkdir()
    invoke(source,"prepare_create")
    invoke(source,"apply",plan_file(source,"create"),backup_path(source,"create"))
    invoke(source,"export_settings")
    bundle=plan_file(source,"export")
    invoke(target,"prepare_import",bundle)
    invoke(target,"apply",plan_file(target,"import"),backup_path(target,"import"))
    invoke(target,"check_import",bundle)
    invoke(target,"apply",plan_file(target,"noop"),backup_path(target,"noop"))
    invoke(target,"check_import",bundle)


def test_B06_generation_transfer_and_external_refs(tmp_path):
    invoke(tmp_path,"prepare_generation",RAG_GENERATION_ACCESS_KEY="synthetic-b2-generation-key")
    invoke(tmp_path,"apply",plan_file(tmp_path,"generation"),backup_path(tmp_path,"generation"),RAG_GENERATION_ACCESS_KEY="synthetic-b2-generation-key")
    invoke(tmp_path,"check_generation",RAG_GENERATION_ACCESS_KEY="synthetic-b2-generation-key")

def test_B06_stale_plan_and_recovery(tmp_path):
    invoke(tmp_path,"prepare_create")
    invoke(tmp_path,"modify_and_prepare_failure")
    invoke(tmp_path,"apply",plan_file(tmp_path,"create"),backup_path(tmp_path,"stale"),expected=1)
    invoke(tmp_path,"inject_failure",plan_file(tmp_path,"failed"),backup_path(tmp_path,"failed"))
    invoke(tmp_path,"check_maintenance")
    # Restore verified full backup to the original path, on a disposable test root.
    moved=tmp_path.with_name(tmp_path.name+"-failed")
    tmp_path.rename(moved)
    invoke(moved,"restore",backup_path(tmp_path,"failed"),tmp_path)
    invoke(tmp_path,"check_restored")


def worker(step,root,args):
    from admin.state import password_hash
    os.environ["RAG_ADMIN_PASSWORD_HASH"]=password_hash(PASS)
    if step=="restore":
        from admin.backup import transfer
        transfer(args[0],args[1],restore=True)
        return
    if step=="check_maintenance":
        import universal
        assert universal.MAINTENANCE.exists()
        try:universal.load()
        except RuntimeError:return
        raise AssertionError("Startup should fail closed")
    if step in ("apply","inject_failure"):
        from admin.catalog_admin import apply,read_file
        plan=read_file(args[0])
        if step=="apply":
            apply(plan,args[1])
            return
        from admin import catalog_admin
        original=catalog_admin.client_open
        class Fault:
            def __init__(self):self.client=original()
            def __getattr__(self,name):return getattr(self.client,name)
            def create_collection(self,*args,**kwargs):raise RuntimeError("Injected offline creation failure")
        catalog_admin.client_open=Fault
        try:apply(plan,args[1])
        except RuntimeError as exc:
            assert "Injected offline creation failure" in str(exc),str(exc)
            from universal import MAINTENANCE
            assert MAINTENANCE.is_file()
            return
        raise AssertionError("Expected injected failure")
    from providers import Embedding
    from providers.registry import registry
    calls=[]
    class Fake:
        def embed(self,**kw):
            calls.append(kw["text"])
            return Embedding([1.,0.,0.,0.],1)
    registry.embedding=lambda *a,**kw:Fake()
    from fastapi.testclient import TestClient
    from api import app
    with TestClient(app,base_url="https://testserver") as c:
        end=time.monotonic()+15
        while app.state.pipeline is None and time.monotonic()<end:time.sleep(.05)
        p=app.state.pipeline
        assert p is not None and not p.profile_errors
        assert c.get("/admin/api/catalog/export").status_code==401
        r=c.post("/admin/api/auth/login",json={"password":PASS})
        assert r.status_code==200,r.text
        headers={"X-CSRF-Token":r.json()["csrf"]}
        def preview(request,expected=200):
            n=len(calls)
            response=c.post("/admin/api/catalog/preview",headers=headers,json=request)
            assert response.status_code==expected,response.text
            assert len(calls)==n
            return response.json()
        create={"operation":"create","mode":"other","collection":"other_kb"}
        if step=="prepare_create":
            assert c.post("/admin/api/catalog/preview",json=create).status_code==403
            assert c.get("/admin/api/catalog/collections").json()[0]["collection"]=="default"
            for bad in ({"operation":"delete","collection":"default"},{"operation":"detach","mode":"default"},
                        {**create,"collection":"Default"},{**create,"mode":"../escape"},{**create,"collection":"aa"}):
                preview(bad,422)
            data=preview(create)
            assert data["offline_required"] and data["changes"]==[{"action":"create","mode":"other","collection":"other_kb"}]
            plan_file(root,"create").write_text(json.dumps(data["plan"]))
            assert set(p.knowledge_bases)=={"default"} and not (root/"rag"/"documents"/"other").exists()
        elif step=="check_create_acl":
            assert set(p.knowledge_bases)=={"default","other"}
            assert p.vector_stores["other"].collection.count()==0
            preview({"operation":"delete","collection":"other_kb"},422)
            preview({"operation":"detach","mode":"other"},422)
        elif step=="exercise_clear_detach":
            def batch(body):
                r=c.post("/admin/api/batch/preview",headers=headers,json=body)
                assert r.status_code==200,r.text
                return r.json()
            def commit(plan,confirmed=True,expected=202):
                r=c.post("/admin/api/batch/commit",headers=headers,json={"token":plan["token"],"confirmed":confirmed})
                assert r.status_code==expected,r.text
                return r.json()
            def wait(result):
                end=time.monotonic()+15
                while time.monotonic()<end:
                    jobs=[c.get("/admin/api/jobs/"+x).json() for x in result["jobs"].values()]
                    if all(j["status"] in ("failed","succeeded","interrupted") for j in jobs) and not p.admin_gate.writers:
                        assert all(j["status"]=="succeeded" for j in jobs),jobs
                        return
                    time.sleep(.05)
                raise AssertionError("Job timeout")
            for name in ("default","other_kb"):
                wait(commit(batch({"kind":"files","collection":name,"files":[{"name":"a.md","content":base64.b64encode(b"Test content").decode()}]})))
            current=root/"rag"/"documents"/"default"
            (current/"not-indexed.md").write_text("PENDING",encoding="utf-8")
            n=len(calls)
            clear=batch({"kind":"clear","collection":"default"})
            assert len(clear["rows"])==2 and all(r["action"]=="delete" for r in clear["rows"])
            commit(clear,False,422)
            assert p.vector_stores["default"].collection.count()==1 and len(list(current.iterdir()))==2
            wait(commit(clear))
            assert not list(current.iterdir()) and p.vector_stores["default"].collection.count()==0
            assert p.vector_stores["other"].collection.count()==1 and len(calls)==n
            preview({"operation":"delete","collection":"other_kb"},422)
            data=preview({"operation":"detach","mode":"other"})
            plan_file(root,"detach").write_text(json.dumps(data["plan"]))
            assert "other" in p.knowledge_bases
        elif step=="prepare_delete":
            assert set(p.knowledge_bases)=={"default"}
            physical=c.get("/admin/api/catalog/collections").json()
            orphan=next(x for x in physical if x["collection"]=="other_kb")
            assert orphan["chunks"]==1 and not orphan["protected"] and orphan["profiles"]==[]
            assert (root/"rag"/"documents"/"other"/"a.md").is_file()
            preview(create,422)
            data=preview({"operation":"delete","collection":"other_kb"})
            plan_file(root,"delete").write_text(json.dumps(data["plan"]))
        elif step=="check_deleted":
            names={getattr(x,"name",x) for x in p.vector_stores["default"].client.list_collections()}
            assert names=={"default"} and p.vector_stores["default"].collection.count()==0
            assert (root/"rag"/"documents"/"other"/"a.md").is_file()
            assert not calls
        elif step in ("export_settings","modify_and_prepare_failure"):
            view=c.get("/admin/api/ui/profile?mode=default").json()
            r=c.put("/admin/api/ui/profile",headers=headers,
                    json={"mode":"default","revision":view["revision"],"top_k":7,"max_tokens":500,"temperature":0.3})
            assert r.status_code==200,r.text
            if step=="modify_and_prepare_failure":
                data=preview(create)
                plan_file(root,"failed").write_text(json.dumps(data["plan"]))
            else:
                bundle=c.get("/admin/api/catalog/export").json()
                assert bundle["retrieval"]["default"]["top_k"]==7
                assert set(bundle)=={"schema_version","default_mode","retrieval","generation"}
                assert all("data_dir" not in profile for profile in bundle["retrieval"].values())
                assert PASS not in json.dumps(bundle) and "sha256" not in json.dumps(bundle)
                plan_file(root,"export").write_text(json.dumps(bundle))
        elif step=="prepare_import":
            bundle=json.loads(Path(args[0]).read_text())
            req={"operation":"import","configuration":bundle,"replace_existing":True}
            # Unknown fields, invalid profile references, external paths, case collisions,
            # and attempted remapping are rejected before creating anything.
            for field,value in (("data_dir","/etc"),("api_key","secret-key"),("collection","other_kb")):
                bad=copy.deepcopy(req);bad["configuration"]["retrieval"]["default"][field]=value
                preview(bad,422)
            bad=copy.deepcopy(req);bad["configuration"]["default_mode"]="missing";preview(bad,422)
            bad=copy.deepcopy(req);bad["configuration"]["retrieval"]["other"]["collection"]="DEFAULT";preview(bad,422)
            preview({**req,"replace_existing":False},422)
            data=preview(req)
            assert {r["action"] for r in data["changes"]}=={"update_profile","create"}
            plan_file(root,"import").write_text(json.dumps(data["plan"]))
            assert set(p.knowledge_bases)=={"default"} and not calls
        elif step=="prepare_generation":
            bundle=c.get("/admin/api/catalog/export").json()
            bundle["generation"]["sample"]={"profile":{"profile":"sample","model":"gpt-4o-mini","version":"v1"},"prompt":"Use supplied input.","schema":{"type":"object","properties":{"answer":{"type":"string"}},"required":["answer"]}}
            req={"operation":"import","configuration":bundle}
            bad=copy.deepcopy(req);bad["configuration"]["generation"]["sample"]["schema"]["properties"]["answer"]={"$ref":"https://invalid.example/schema"};preview(bad,422)
            bad=copy.deepcopy(req);bad["configuration"]["generation"]["sample"]["profile"]["prompt_file"]="/etc/passwd";preview(bad,422)
            data=preview(req)
            assert data["changes"]==[{"action":"create_generation","mode":"sample"}]
            plan_file(root,"generation").write_text(json.dumps(data["plan"]))
        elif step=="check_generation":
            bundle=c.get("/admin/api/catalog/export").json()
            generation=bundle["generation"]["sample"]
            assert "sample" in app.state.generation_profiles and generation["prompt"]=="Use supplied input."
            assert not {"prompt_file","schema_file"}&set(generation["profile"])
            assert "synthetic-b2-generation-key" not in json.dumps(bundle)
            assert not preview({"operation":"import","configuration":bundle})["changes"] and not calls
        elif step=="check_import":
            bundle=json.loads(Path(args[0]).read_text())
            assert c.get("/admin/api/catalog/export").json()==bundle
            assert set(p.knowledge_bases)=={"default","other"}
            assert p.knowledge_bases["default"]["top_k"]==7
            assert all(s.collection.count()==0 for s in p.vector_stores.values())
            assert not calls
            data=preview({"operation":"import","configuration":bundle})
            assert not data["changes"]
            plan_file(root,"noop").write_text(json.dumps(data["plan"]))
        elif step=="check_restored":
            assert set(p.knowledge_bases)=={"default"} and p.knowledge_bases["default"]["top_k"]==7
            assert p.vector_stores["default"].collection.count()==0 and not calls
        else:raise AssertionError(step)

if __name__=="__main__":
    assert sys.version_info[:3]==(3,14,4)
    worker(sys.argv[1],Path(sys.argv[2]),sys.argv[3:])
