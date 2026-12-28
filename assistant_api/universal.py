"""Versioned retrieval/generation configuration. No write on import."""
import json
import os
import re
import tempfile
from pathlib import Path

from paths import DB_DIR

ROOT = Path(os.getenv("RAG_ADMIN_ROOT", str(DB_DIR.parent / "rag"))).resolve()
FILE = ROOT / "configuration-v1.json"
MAINTENANCE = ROOT / "catalog-maintenance.json"
PROMPT = ("Ты — универсальный ассистент по базе знаний. Используй только сведения "
          "из предоставленных источников. Если сведений недостаточно, прямо сообщи об этом. "
          "Не придумывай факты. Отвечай на языке пользователя.")


def default_config():
    return {
        "schema_version": 1, "default_mode": "default", "managed": ["default"],
        "retrieval": {"default": {
            "collection": "default", "data_dir": str(ROOT / "documents" / "default"),
            "version": "v1", "system_prompt": PROMPT, "max_query_length": 2000,
            "rate_limit_per_minute": 10, "model": "gpt-4o-mini", "top_k": 3,
            "max_tokens": 500, "temperature": 0.3, "cache_enabled": True,
            "log_content": False, "generation_provider": "openai",
            "embedding_provider": "openai", "embedding_model": "text-embedding-3-small",
        }}, "generation": {},
    }


def valid_id(name, *, collection=False):
    if not isinstance(name, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,61}[a-zA-Z0-9]" if collection
        else r"[a-z][a-z0-9_]{1,63}", name
    ):
        raise ValueError("Invalid collection or profile identifier")
    if name.casefold() in {"con", "aux", "prn", "nul", *("com"+str(i) for i in range(1,10)), *("lpt"+str(i) for i in range(1,10))}:
        raise ValueError("Reserved identifier")
    return name


def validate(data):
    from object_registry import validate_catalog
    from generation_profiles import GenerationProfile
    if not isinstance(data, dict) or set(data) != {"schema_version","default_mode","managed","retrieval","generation"} or type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("Invalid configuration schema")
    profiles = data["retrieval"]
    if not isinstance(profiles, dict) or profiles.get("default", {}).get("collection") != "default" or data["default_mode"] not in profiles:
        raise ValueError("Missing or invalid default profile")
    managed = data["managed"]
    if not isinstance(managed,list) or "default" not in managed or len(set(managed)) != len(managed) or not set(managed) <= profiles.keys():
        raise ValueError("Invalid managed profiles")
    collections = set()
    for mode, p in profiles.items():
        valid_id(mode)
        allowed={"collection","data_dir","version","system_prompt","max_query_length","rate_limit_per_minute",
                 "model","top_k","max_tokens","temperature","cache_enabled","log_content","generation_provider",
                 "embedding_provider","embedding_model","catalog"}
        if not isinstance(p,dict) or set(p)-allowed:
            raise ValueError("Unknown profile field")
        name = valid_id(p["collection"], collection=True)
        if name.casefold() in collections:
            raise ValueError("Duplicate collection")
        collections.add(name.casefold())
        if not isinstance(p["data_dir"],str) or not Path(p["data_dir"]).is_absolute():
            raise ValueError("Expected resolved document directory")
        if mode in managed and Path(p["data_dir"]).resolve() != (ROOT/"documents"/mode).resolve():
            raise ValueError("Managed source outside configured root")
        if not isinstance(p.get("system_prompt"),str) or not p["system_prompt"].strip():
            raise ValueError("Missing prompt")
        for key in ("generation_provider","embedding_provider"):
            if p.get(key,"openai") not in ("openai","gigachat"):
                raise ValueError("Invalid provider")
        for key,lo,hi,default in (("top_k",1,20,3),("max_tokens",1,4096,500),("max_query_length",1,16000,2000),("rate_limit_per_minute",1,120,10)):
            v=p.get(key,default)
            if type(v) is not int or not lo<=v<=hi:
                raise ValueError("Invalid "+key)
        if type(p.get("temperature",0.3)) not in (int,float) or not 0<=p.get("temperature",0.3)<=2:
            raise ValueError("Invalid temperature")
        for key in ("cache_enabled","log_content"):
            if key in p and type(p[key]) is not bool:
                raise ValueError("Invalid "+key)
        for key in ("model","embedding_model"):
            if key in p and (not isinstance(p[key],str) or not p[key].strip() or len(p[key])>128):
                raise ValueError("Invalid "+key)
        if p.get("embedding_provider")=="gigachat" and not p.get("embedding_model"):
            raise ValueError("Embedding model required")
        validate_catalog(p)
    if not isinstance(data["generation"],dict):
        raise ValueError("Invalid generation configuration")
    for mode, entry in data["generation"].items():
        profile, prompt, schema = entry
        if GenerationProfile.model_validate(profile).profile != mode or not isinstance(prompt,str) or not prompt.strip() or schema.get("type")!="object":
            raise ValueError("Invalid generation profile")
    return data


def load():
    if MAINTENANCE.exists() or MAINTENANCE.is_symlink():
        raise RuntimeError("Incomplete catalogue operation; restore verified offline backup")
    if FILE.exists():
        return validate(json.loads(FILE.read_text(encoding="utf-8")))
    return default_config()


def generation_entries(data):
    from generation_profiles import GenerationProfile
    return {k:(GenerationProfile.model_validate(v[0]),v[1],v[2]) for k,v in data["generation"].items()}


def commit(data):
    validate(data)
    if FILE.exists():
        raise RuntimeError("Configuration already initialized")
    ROOT.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=ROOT,prefix=".configuration-")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
