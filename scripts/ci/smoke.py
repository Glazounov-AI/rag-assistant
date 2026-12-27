"""Clean runtime smoke, no paid calls; authenticates empty retrieval."""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError

def call(path,body=None,key=None,expected=200):
    req=Request("http://127.0.0.1:9991"+path,
                data=None if body is None else json.dumps(body).encode(),
                headers={"Content-Type":"application/json",**({"X-API-Key":key} if key else {})})
    try:
        with urlopen(req,timeout=4) as r:
            status=r.status
            data=json.load(r)
    except HTTPError as r:
        status=r.code
        data=json.load(r)
    assert status==expected,(path,status,data)
    return data

def main():
    assert sys.version_info[:3]==(3,14,4) and os.getuid()==10001
    assert not Path("/app/assistant_api/data").exists()
    key="ci-key"
    creds=Path("/tmp/ci-clients.json")
    creds.write_text(json.dumps([{"id":"ci","sha256":hashlib.sha256(key.encode()).hexdigest(),"query":["default"],"retrieve":["default"],"generate":[]}]))
    os.environ.pop("OPENAI_API_KEY",None)
    os.environ.pop("GIGACHAT_AUTH_KEY",None)
    os.environ.update(RAG_DB_DIR="/data/db",RAG_CLIENTS_FILE=str(creds),RAG_API_AUTH_ENABLED="true",RAG_RATE_LIMIT_ENABLED="false")
    p=subprocess.Popen([sys.executable,"-m","uvicorn","api:app","--app-dir","assistant_api","--host","127.0.0.1","--port","9991"])
    try:
        end=time.monotonic()+60
        while time.monotonic()<end:
            if p.poll() is not None:
                raise RuntimeError("API exited")
            try:
                result=call("/query",{"query":"q"},key)
                break
            except (OSError,AssertionError):
                time.sleep(.25)
        else:
            raise RuntimeError("Startup timeout")
        assert result["model"]=="local-no-context" and result["usage"]["embedding_tokens"]==0
        call("/health")
        call("/health/ready",expected=503)
        call("/query",{"query":"q"},expected=401)
        call("/query",{"query":"q","mode":"unknown"},key,expected=422)
        assert call("/retrieve",{"query":"q"},key)["chunks"]==[]
        print("F12 CLEAN SMOKE PASS")
    finally:
        p.terminate()
        p.wait(timeout=20)

if __name__=="__main__":
    main()
