"""F12-C integration and provider acceptance, isolated data only.

Offline mode uses real SD and RAG HTTP services and fake provider responses.
Live mode uses OpenAI for the same SD integration. Direct provider smoke is
a separate explicitly paid mode. No source or production data mounts.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import httpx

KEY = "f12-c-integration-only"
USER_KEY = "f12-c-service-user"
PASS = "f12-c-isolated-admin"
SOURCE = "KB-007.md"
TICKET_QUERY = "Дайте мне права администратора."


def fake_providers():
    from providers import Completion, Embedding
    from providers.registry import registry
    class Fake:
        def embed(self, **kw):
            return Embedding([1., 0., 0., 0.], 1)
        def complete(self, **kw):
            name = kw.get("schema_name")
            if name in ("it_service_desk_classifier", "it_service_desk_semantic"):
                # Generation receives the actual JSON input of the SD client.
                # Classify the two fixtures separately; never pretend that an
                # unrelated admin-permission request is an Outlook incident.
                payload = json.loads(kw["messages"][-1]["content"])
                query = payload.get("query", payload.get("text"))
                if query == TICKET_QUERY:
                    category, subcategory, intent = "ACCESS", "PERMISSIONS", "request_admin_action"
                elif isinstance(query, str) and query.startswith("Outlook не запускается"):
                    category, subcategory, intent = "EMAIL", "OUTLOOK_START", "report_issue"
                else:
                    raise AssertionError(f"Unexpected SD classification fixture: {query!r}")
                data = dict(domain="it_support", category=category, subcategory=subcategory,
                            intent=intent, confidence=.95, needs_clarification=False)
                if name.endswith("_semantic"):
                    data.update(relation="new_issue", outcome=None, password_task=None, clarification_question=None)
                content = json.dumps(data)
            else:
                content = "Проверьте запуск Outlook."
            return Completion(content, kw["model"], 1, 1, "stop", None)
    registry.embedding = lambda *a, **kw: Fake()
    registry.generation = lambda *a, **kw: Fake()


def env_for(root, live):
    env = {k:v for k,v in os.environ.items() if not k.startswith(("RAG_", "SERVICE_DESK_", "OPENAI_", "GIGACHAT_"))}
    if live:
        if not os.getenv("OPENAI_API_KEY"):
            raise RuntimeError("OPENAI_API_KEY required")
        env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
    env.update(RAG_DB_DIR=str(root/"db"), RAG_ADMIN_ROOT=str(root/"rag"),
               RAG_RATE_LIMIT_ENABLED="false", ANONYMIZED_TELEMETRY="False",
               PYTHONDONTWRITEBYTECODE="1")
    return env


def run_child(mode, root, env):
    subprocess.run([sys.executable, __file__, mode, "--root", str(root)], env=env, check=True, timeout=180)


def setup_index(root, live):
    if not live:
        fake_providers()
    import bootstrap
    from admin.process_lock import ProcessLock
    lock=ProcessLock(root/"db/admin/owner.lock")
    lock.acquire()
    try:
        data, plan, effective = bootstrap.prepare()
        bootstrap.apply(data, plan, effective)
    finally:
        lock.close()
    from vector_store import VectorStore
    # Deliberately index a single real, unmodified SD KB document to limit cost.
    source = Path(data["retrieval"]["it_service_desk"]["data_dir"])/SOURCE
    subset = root/"subset"
    subset.mkdir()
    shutil.copyfile(source, subset/SOURCE)
    store = VectorStore("it_service_desk_kb")
    assert store.sync_data_directory(subset, delete_missing=False) == 1
    assert store.collection.count() > 0
    assert store._get_indexed_sources() == {SOURCE}
    print("SD indexed sources: 1; chunks:", store.collection.count(), flush=True)


def serve(fake=False, browser=False):
    if fake:
        fake_providers()
    if browser:
        from admin.state import password_hash
        os.environ.update(RAG_ADMIN_ENABLED="1", RAG_ADMIN_INSECURE_LOCAL="1",
                          RAG_ADMIN_PASSWORD_HASH=password_hash(PASS))
    import uvicorn
    uvicorn.run("api:app", host="0.0.0.0" if browser else "127.0.0.1",
                port=9991, access_log=False)


def wait(proc, url):
    end = time.monotonic()+90
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise RuntimeError("Application exited")
        try:
            if httpx.get(url, timeout=2, trust_env=False).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(.25)
    raise RuntimeError("Application startup timeout")


def stop(proc):
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


async def sd_client_check():
    # The SD source is mounted read-only and the actual client is imported.
    sys.path.insert(0, "/sd")
    from service_desk.config import Settings
    from service_desk.rag_client import RagClient
    settings = Settings(rag_url="http://127.0.0.1:9991", rag_api_key=KEY,
                        generation_key=KEY, generation_enabled=True)
    async with httpx.AsyncClient(trust_env=False) as http:
        client = RagClient(http, settings)
        retrieved = await client.retrieve("Outlook не запускается", [SOURCE])
        assert retrieved.retrieved_sources and all(s["source"] == SOURCE for s in retrieved.retrieved_sources)
        answer = await client.query("Outlook не запускается", sources=[SOURCE], exact=True)
        assert answer.strategy == "exact" and answer.answer and answer.retrieved_sources
        result, usage = await client.generate_classification({"text":"Outlook не запускается"})
        assert result["domain"] == "it_support" and result["category"] == "EMAIL", result
        print("SD actual RagClient /retrieve, /query, /generate PASS; classifier usage:", usage, flush=True)


def integration(live=False):
    with tempfile.TemporaryDirectory(prefix="f12-c-sd-") as directory:
        root = Path(directory)
        env = env_for(root, live)
        archive = root/"integration.zip"
        subprocess.run([sys.executable, "/sd/scripts/build_rag_package.py", str(archive)], check=True)
        packages = root/"packages"
        # Use the actual integration-package validator, not a local replacement.
        subprocess.run([sys.executable, "-m", "integration_packages", "install", str(archive), "--directory", str(packages)], env=env, check=True)
        clients = root/"clients.json"
        clients.write_text(json.dumps([{"id":"sd", "sha256":hashlib.sha256(KEY.encode()).hexdigest(),
            "query":["it_service_desk"],"retrieve":["it_service_desk"],
            "generate":["it_service_desk_classifier","it_service_desk_semantic"]}]))
        env.update(RAG_CLIENTS_FILE=str(clients), RAG_PACKAGES_DIR=str(packages),
                   RAG_API_AUTH_ENABLED="true")
        run_child("index-live" if live else "index-fake", root, env)
        users=root/"users.json"
        users.write_text(json.dumps([{"id":"f12-c-user","sha256":hashlib.sha256(USER_KEY.encode()).hexdigest()}]))
        sd_env={k:v for k,v in env.items() if not k.startswith(("RAG_","OPENAI_","GIGACHAT_"))}
        sd_env.update(PYTHONPATH="/sd", SERVICE_DESK_DB_PATH=str(root/"sd.db"),
            SERVICE_DESK_USERS_FILE=str(users), SERVICE_DESK_RAG_URL="http://127.0.0.1:9991",
            SERVICE_DESK_RAG_API_KEY=KEY, SERVICE_DESK_GENERATION_KEY=KEY,
            SERVICE_DESK_GENERATION_ENABLED="true", SERVICE_DESK_MANAGED_DIAGNOSTICS="true",
            SERVICE_DESK_SEMANTIC_QUALITY="true", SERVICE_DESK_LOCAL_PROCEDURES="true",
            SERVICE_DESK_DIAGNOSTIC_LOOKUP="local", SERVICE_DESK_SEMANTIC_CACHE_SIZE="0")
        rag = sd = None
        try:
            rag=subprocess.Popen([sys.executable,__file__,"serve-live" if live else "serve-fake"],env=env)
            wait(rag,"http://127.0.0.1:9991/health")
            end=time.monotonic()+60
            while time.monotonic()<end:
                r=httpx.post("http://127.0.0.1:9991/retrieve",json={"query":"q","mode":"default"},headers={"X-API-Key":KEY},timeout=5,trust_env=False)
                assert r.status_code==403,r.status_code
                r=httpx.post("http://127.0.0.1:9991/query",
                    json={"query":"q","mode":"it_service_desk","sources":["nonexistent.md"],"exact_sources":True},
                    headers={"X-API-Key":KEY},timeout=5,trust_env=False)
                if r.status_code==200:
                    assert r.json()["model"]=="local-no-context"
                    break
                assert r.status_code==503,r.status_code
                time.sleep(.25)
            else:
                raise RuntimeError("ACL check failed")
            r=httpx.post("http://127.0.0.1:9991/retrieve",json={"query":"q","mode":"it_service_desk"},timeout=5,trust_env=False)
            assert r.status_code==401,r.status_code
            # Explicitly test the existing SD client, which validates the RAG wire contract.
            asyncio.run(sd_client_check())
            sd=subprocess.Popen([sys.executable,"-m","uvicorn","service_desk.api:app","--host","127.0.0.1","--port","9992","--no-access-log"],cwd="/sd",env=sd_env)
            wait(sd,"http://127.0.0.1:9992/health")
            with httpx.Client(base_url="http://127.0.0.1:9992", headers={"Authorization":"Bearer "+USER_KEY}, timeout=55, trust_env=False) as c:
                def post(path, body=None, status=200):
                    r=c.post(path,json=body)
                    assert r.status_code==status,(path,r.status_code,r.text)
                    return r.json()
                session=post("/sessions",{"user_id":"ignored"},201)
                url="/sessions/"+session["id"]
                response=post(url+"/messages",{"query":"Outlook не запускается: при открытии сразу закрывается."})
                classification=response.get("classification") or {}
                assert classification.get("method")=="llm", classification
                assert classification.get("category")=="EMAIL",classification
                assert classification.get("generation_reason") in ("semantic_classification_accepted","semantic_category_accepted"),classification
                print("SD session real HTTP, generation accepted:", classification.get("generation_reason"),"usage:",classification.get("generation_usage"),flush=True)
                # Independent access-permissions incident. SD's own routing
                # requires a specialist and creates a draft; no admin action.
                session=post("/sessions",{"user_id":"ignored"},201)
                url="/sessions/"+session["id"]
                post(url+"/ticket", status=409)
                response=post(url+"/messages",{"query":TICKET_QUERY})
                classification=response.get("classification") or {}
                assert classification.get("method")=="llm", classification
                assert classification.get("generation_reason")=="semantic_classification_accepted", classification
                assert (classification.get("category"),classification.get("subcategory"))==("ACCESS","PERMISSIONS"), classification
                state=c.get(url)
                assert state.status_code==200,state.text
                assert state.json()["status"]=="ticket_draft_ready",state.text
                draft=c.get(url+"/ticket-draft")
                assert draft.status_code==200,draft.text
                d=draft.json()
                assert d["status"]=="draft" and d["action"]=="escalate" and d["resolution"]=="not_resolved",d
                assert (d["category"],d["subcategory"],d["assigned_group"])==("ACCESS","PERMISSIONS","Identity & Access"),d
                assert c.get(url+"/ticket").status_code==404
                ticket=post(url+"/ticket")
                assert ticket["status"]=="registered" and ticket["number"] and ticket["session_id"]==session["id"],ticket
                assert post(url+"/ticket")==ticket
                persisted=c.get(url+"/ticket")
                assert persisted.status_code==200,persisted.text
                assert persisted.json()["number"]==ticket["number"]
                assert len(persisted.json()["events"])==1,persisted.text
                print("SD ACCESS/PERMISSIONS classification + draft + registration + idempotence PASS",flush=True)
            print("F12-C C02 "+("LIVE OPENAI" if live else "OFFLINE FAKE PROVIDER")+" PASS",flush=True)
        finally:
            stop(sd)
            stop(rag)


def provider(name,model,embedding):
    from providers.registry import registry
    from jsonschema import validate
    e=registry.embedding(name).embed(text="F12-C connectivity smoke",model=embedding,timeout=20)
    assert e.vector and all(math.isfinite(x) for x in e.vector) and any(e.vector)
    print("Embedding dimension:",len(e.vector),"tokens:",e.tokens,flush=True)
    plain=registry.generation(name).complete(model=model,
        messages=[{"role":"system","content":"Reply briefly."},{"role":"user","content":"Say OK."}],
        temperature=0,max_tokens=32,timeout=20)
    assert plain.content and plain.finish_reason=="stop" and not plain.refusal
    print("Plain generation model:",plain.model,"input_tokens:",plain.input_tokens,"output_tokens:",plain.output_tokens)
    from generation_profiles import GenerationProfile
    from generation import generate
    schema={"type":"object","properties":{"ok":{"type":"boolean"}},"required":["ok"],"additionalProperties":False}
    profile=GenerationProfile(profile="f12_connectivity",version="v1",provider=name,model=model,
        prompt_file="unused",schema_file="unused",temperature=0,max_tokens=64,timeout_seconds=20)
    response=generate((profile,"Return only a JSON object with boolean ok=true.",schema),"Connectivity smoke: return {\"ok\":true}")
    validate(response["result"],schema)
    assert response["result"]["ok"] is True
    print("Structured generation model:",response["model"],"usage:",response["usage"])
    print("F12-C C05 "+name.upper()+" LIVE PASS",flush=True)


def main():
    assert sys.version_info[:3]==(3,14,4), sys.version
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=["offline","live-sd","index-fake","index-live","serve-fake","serve-live","browser","provider"])
    parser.add_argument("--root",type=Path)
    parser.add_argument("--provider",choices=["openai","gigachat"])
    parser.add_argument("--model")
    parser.add_argument("--embedding")
    args=parser.parse_args()
    if args.mode=="offline": integration()
    elif args.mode=="live-sd": integration(True)
    elif args.mode.startswith("index-"): setup_index(args.root,args.mode=="index-live")
    elif args.mode.startswith("serve-"): serve(args.mode=="serve-fake")
    elif args.mode=="browser":
        with tempfile.TemporaryDirectory(prefix="f12-c-browser-") as t:
            os.environ.update(RAG_DB_DIR=t+"/db",RAG_ADMIN_ROOT=t+"/rag",RAG_RATE_LIMIT_ENABLED="false",
                              ANONYMIZED_TELEMETRY="False")
            serve(True,True)
    else:
        provider(args.provider,args.model,args.embedding)


if __name__=="__main__":
    main()
