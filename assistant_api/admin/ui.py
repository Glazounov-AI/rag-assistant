"""Administration UI and source editing; no provider dependencies."""
import os, re, hashlib, tempfile
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from admin.router import service, authorized, pipeline_for, profile_context, source_context, source_blocked, provider_degraded

router = APIRouter()
WEB = Path(__file__).parent / 'web'
HEADERS = {'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"}
@router.get('/admin/', include_in_schema=False)
def page(request: Request):
    service(request)
    html = (WEB/'index.html').read_text(encoding='utf-8')
    for name in ('app.js', 'style.css'):
        version = hashlib.sha256((WEB/name).read_bytes()).hexdigest()[:16]
        html = html.replace('/admin/assets/'+name, '/admin/assets/'+name+'?v='+version)
    return HTMLResponse(html, headers=HEADERS)
@router.get('/admin/assets/{name}', include_in_schema=False)
def asset(name: str, request: Request):
    service(request)
    if name not in {'app.js','style.css'}: raise HTTPException(404)
    return FileResponse(WEB/name, headers=HEADERS)

def source(request, mode, name, mutate=False):
    p = source_context(request, mode)
    if mode in getattr(p,'profile_errors',{}) and not provider_degraded(p,mode):
        raise HTTPException(503,'Knowledge base not ready')
    if mutate and mode not in p.admin_modes: raise HTTPException(403,'Read-only source')
    if not re.fullmatch(r'[\w][\w .-]{0,180}\.(?:md|txt|markdown)',name,re.I) or '..' in name:
        raise HTTPException(422,'Invalid filename')
    root = Path(p.knowledge_bases[mode]['data_dir'])
    path = root/name
    if path.is_symlink() or root.is_symlink(): raise HTTPException(403,'Symlink forbidden')
    return p,path

def read(path):
    if not path.is_file(): raise HTTPException(404,'Document not found')
    if path.stat().st_size > 1000000: raise HTTPException(413,'Document too large')
    data=path.read_bytes()
    return {'name':path.name,'content':data.decode('utf-8'),'revision':hashlib.sha256(data).hexdigest()}

class Edit(BaseModel):
    mode: str
    name: str
    content: str = Field(max_length=1000000)
    revision: str | None = None
class Delete(BaseModel):
    mode: str
    name: str
    revision: str

@router.get('/admin/api/source')
def get_source(request: Request, mode: str, name: str):
    authorized(request)
    _,path=source(request,mode,name)
    return read(path)

def change(request, body, delete=False):
    admin=authorized(request,True)
    p,path=source(request,body.mode,body.name,True)
    with p.admin_gate.condition, admin.state.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if source_blocked(p,body.mode,db):
            raise HTTPException(409,'Synchronization or recovery pending')
        actual=read(path)['revision'] if path.exists() else None
        if actual != body.revision: raise HTTPException(409,'Document changed; reload')
        if delete:
            if actual is None: raise HTTPException(404)
            if not any(x != path and x.is_file() and x.suffix.lower() in {'.md','.txt','.markdown'} for x in path.parent.iterdir()): raise HTTPException(409,'Cannot delete last document')
            path.unlink()
        else:
            data=body.content.encode('utf-8')
            if not body.content.strip() or len(data)>1000000: raise HTTPException(422,'Invalid document content')
            fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.edit-')
            try:
                with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
                os.replace(tmp,path)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
        import time
        db.execute('INSERT INTO audit VALUES (?,?,?)',(time.time(),'document_delete' if delete else 'document_save',body.mode+'/'+body.name))
    return {'deleted':True} if delete else read(path)
@router.put('/admin/api/source')
def save(body: Edit,request: Request): return change(request,body)
@router.post('/admin/api/source/delete')
def remove(body: Delete,request: Request): return change(request,body,True)
@router.get('/admin/api/ui/profiles')
def profiles(request: Request):
    authorized(request)
    p=profile_context(request)
    keys=('collection','generation_provider','embedding_provider','embedding_model','model','top_k','max_tokens','temperature','cache_enabled','log_content')
    return {m:{k:s[k] for k in keys if k in s} for m,s in p.knowledge_bases.items()}
@router.get('/admin/api/ui/snapshots')
def snapshots(request: Request):
    admin=authorized(request)
    return [{'id':r['id'],'mode':r['mode'],'status':r['status'],'phase':r['phase']} for r in admin.state.rows('SELECT * FROM jobs ORDER BY updated DESC LIMIT 200') if (admin.root/'snapshots'/r['id']).is_dir()]

from admin.profile_settings import Settings, table, saved
import config, time, secrets
class ProfileEdit(Settings):
    mode: str
    revision: str

def profile_view(admin,p,mode):
    s=p.knowledge_bases[mode]
    active={k:s.get(k,getattr(config,k.upper())) for k in ('top_k','max_tokens','temperature')}
    active.update(generation_provider=s.get('generation_provider','openai'), model=s.get('model',config.MODEL))
    pending={**active, **saved(admin.state).get(mode,{})}
    import json
    revision=hashlib.sha256(json.dumps(pending,sort_keys=True).encode()).hexdigest()
    return {'active':active,'saved':pending,'revision':revision,'managed':mode in p.admin_modes,'embedding_provider':s.get('embedding_provider','openai'),'embedding_model':s.get('embedding_model',config.EMBEDDING_MODEL)}
@router.get('/admin/api/ui/profile')
def profile(request:Request,mode:str):
    admin=authorized(request); p=profile_context(request,mode)
    return {**profile_view(admin,p,mode), 'runtime_ready':getattr(request.app.state,'pipeline',None) is not None and mode not in getattr(p,'profile_errors',{})}
@router.put('/admin/api/ui/profile')
def edit_profile(body:ProfileEdit,request:Request):
    admin=authorized(request,True); p=profile_context(request,body.mode)
    if body.mode not in p.admin_modes: raise HTTPException(403,'Read-only profile')
    import json
    with admin.state.db() as db:
        db.execute('BEGIN IMMEDIATE'); table(db)
        row=db.execute('SELECT payload FROM profile_settings WHERE mode=?',(body.mode,)).fetchone()
        s=p.knowledge_bases[body.mode]
        current={k:s.get(k,getattr(config,k.upper())) for k in ('top_k','max_tokens','temperature')}
        current.update(generation_provider=s.get('generation_provider','openai'),model=s.get('model',config.MODEL))
        if row: current.update(Settings.model_validate_json(row['payload']).model_dump(exclude_none=True))
        if hashlib.sha256(json.dumps(current,sort_keys=True).encode()).hexdigest()!=body.revision: raise HTTPException(409,'Profile changed; reload')
        values={**current, **body.model_dump(exclude={'mode','revision'},exclude_none=True)}
        db.execute('INSERT OR REPLACE INTO profile_settings VALUES (?,?)',(body.mode,json.dumps(values)))
        db.execute('INSERT INTO audit VALUES (?,?,?)',(time.time(),'profile_save',body.mode))
    return profile_view(admin,p,body.mode)
class Restore(BaseModel):
    mode:str
    snapshot:str
@router.post('/admin/api/ui/restore',status_code=202)
def restore(body:Restore,request:Request):
    admin=authorized(request,True); p=pipeline_for(request,body.mode)
    if body.mode not in p.admin_modes: raise HTTPException(403,'Read-only source')
    if not re.fullmatch('[0-9a-f]{32}',body.snapshot): raise HTTPException(422,'Invalid snapshot')
    path=admin.root/'snapshots'/body.snapshot
    from admin.restore import files
    job=secrets.token_hex(16)
    with admin.state.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute("SELECT 1 FROM jobs WHERE id=? AND mode=? AND status='succeeded'",(body.snapshot,body.mode)).fetchone(): raise HTTPException(404,'Unknown successful snapshot')
        if not path.is_dir() or path.is_symlink() or not files(path): raise HTTPException(409,'Invalid snapshot')
        if body.mode in p.admin_gate.blocked or db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') OR phase IN ('recovery_required','restore_required')").fetchone(): raise HTTPException(409,'Synchronization or recovery pending')
        db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',(job,body.mode,'queued','queued',time.time(),None,None))
        db.execute('INSERT INTO audit VALUES (?,?,?)',(time.time(),'restore_requested',body.snapshot))
    admin.executor.submit(admin.run,p,job,body.mode,path)
    return {'id':job}

class ProviderProbe(BaseModel):
    mode: str
    capability: str
    provider: str
    model: str = Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]*$")

from threading import Lock
_probe_lock = Lock()
@router.post('/admin/api/ui/provider-test')
def provider_test(body: ProviderProbe, request: Request):
    authorized(request,True)
    p=profile_context(request,body.mode)
    if body.mode not in p.admin_modes: raise HTTPException(403,'Read-only profile')
    if body.provider not in ('openai','gigachat') or body.capability not in ('generation','embedding'):
        raise HTTPException(422,'Invalid provider or capability')
    if not _probe_lock.acquire(blocking=False): raise HTTPException(429,'Probe already running')
    try:
        from providers.registry import registry
        if body.capability=='generation':
            result=registry.generation(body.provider).complete(model=body.model,messages=[{'role':'system','content':'Reply OK.'},{'role':'user','content':'OK'}],temperature=0,max_tokens=16,timeout=10)
            if not result.content: raise ValueError('Empty result')
        else:
            result=registry.embedding(body.provider).embed(text='RAG provider connectivity test',model=body.model,timeout=10)
            if not result.vector: raise ValueError('Empty vector')
        return {'ok':True}
    except Exception:
        raise HTTPException(502,'Provider probe failed; check credentials, model, TLS and network') from None
    finally:
        _probe_lock.release()


class ProviderModels(BaseModel):
    mode: str
    provider: str

@router.post('/admin/api/ui/provider-models')
def provider_models(body: ProviderModels, request: Request):
    authorized(request, True)
    p = profile_context(request, body.mode)
    if body.mode not in p.admin_modes: raise HTTPException(403, 'Read-only profile')
    if body.provider not in ('openai', 'gigachat'): raise HTTPException(422, 'Invalid provider')
    if not _probe_lock.acquire(blocking=False): raise HTTPException(429, 'Probe already running')
    try:
        from providers.model_catalog import list_models
        return {'models': list_models(body.provider)}
    except Exception as exc:
        from providers.model_catalog import safe_error
        raise HTTPException(502, safe_error(exc)) from None
    finally:
        _probe_lock.release()
