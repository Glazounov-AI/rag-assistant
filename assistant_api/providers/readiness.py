"""Bounded, cached non-generating connectivity probe; not a paid entitlement test."""
import os
import hashlib
import time
from threading import Lock
from .model_catalog import list_models

_lock=Lock()
_cache={}

def provider_ready(settings):
    providers={settings.get("generation_provider","openai"),settings.get("embedding_provider","openai")}
    for provider in providers:
        key=os.getenv("OPENAI_API_KEY" if provider=="openai" else "GIGACHAT_AUTH_KEY")
        if not key:
            return False
        with _lock:
            now=time.monotonic()
            identity=(provider,hashlib.sha256(key.encode()).digest())
            cached=_cache.get(identity)
            if cached and cached[0]>now:
                ok=cached[1]
            else:
                try:
                    models=list_models(provider)
                    ok=bool(models)
                except Exception:
                    ok=False
                _cache[identity]=(time.monotonic()+30,ok)
        if not ok:
            return False
    return True
