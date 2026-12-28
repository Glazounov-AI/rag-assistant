import os
import secrets
import time
import shutil
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from admin.state import State, digest
from admin.credentials import Credentials, minimum
from admin.sync import preview, synchronize
from admin.coordinator import Busy
from admin.process_lock import ProcessLock
from paths import DB_DIR

router = APIRouter(prefix='/admin/api')
COOKIE = 'rag_admin'

class Login(BaseModel):
    password: str = Field(min_length=1,max_length=1024)

class Target(BaseModel):
    mode: str = Field(min_length=1,max_length=64)

class SyncTarget(Target):
    confirm_mirror: bool = False

class Admin:
    def __init__(self):
        credential_path = os.getenv('RAG_ADMIN_CREDENTIAL_DB')
        self.credentials = Credentials(credential_path) if credential_path else None
        self.bootstrap_hash = os.environ.get('RAG_ADMIN_PASSWORD_HASH', '') if not self.credentials else ''
        salt, hashed = self.expected.split(':')
        if len(bytes.fromhex(salt)) != 16 or len(bytes.fromhex(hashed)) != 32:
            raise ValueError('Invalid admin password hash')
        self.state = State(DB_DIR / 'admin' / 'admin.db')
        self.executor = ThreadPoolExecutor(max_workers=1)
        from admin.batch_jobs import Manager
        self.batch = Manager()
        self.root = Path(os.getenv('RAG_ADMIN_ROOT', str(DB_DIR.parent / 'rag')))
        self.lock = ProcessLock(DB_DIR / 'admin' / 'owner.lock')

    @property
    def expected(self):
        return self.credentials.current() if self.credentials else self.bootstrap_hash

    def run(self, pipeline, job, mode, restore_from=None, confirm_mirror=False):
        phase = "snapshot"
        try:
            with pipeline.admin_gate.write(mode):
                self.state.update(job,'running','snapshot')
                snapshot = self.root / 'snapshots' / job
                source=Path(restore_from or pipeline.knowledge_bases[mode]['data_dir'])
                if source.is_symlink() or any(x.is_symlink() or getattr(x,"is_junction",lambda:False)() for x in source.rglob("*")):
                    raise ValueError("Linked source")
                shutil.copytree(source, snapshot)
                if restore_from:
                    from admin.restore import replay
                    self.state.update(job,'running','restore_sources')
                    phase = 'restore'
                    replay(snapshot,pipeline.knowledge_bases[mode]['data_dir'])
                if not (confirm_mirror or restore_from) and 'deleted' in preview(pipeline.vector_stores[mode],snapshot).values():
                    raise RuntimeError("Mirror deletion requires confirmation")
                self.state.update(job,'running','index')
                phase = 'index'
                count = synchronize(pipeline.vector_stores[mode],pipeline.object_registry,mode,pipeline.knowledge_bases[mode],snapshot,**({'allow_empty':True} if confirm_mirror or restore_from else {}))
                self.state.update(job,'succeeded','verified',count)
        except Exception as exc:
            self.state.update(job,'failed','restore_required' if phase == 'restore' else 'recovery_required' if phase == 'index' else 'snapshot_failed',error=type(exc).__name__)



def service(request):
    admin = getattr(request.app.state,'admin',None)
    if admin is None:
        raise HTTPException(404,'Administration disabled')
    return admin


def authorized(request, mutate=False):
    admin = service(request)
    row = admin.state.session(request.cookies.get(COOKIE,''), admin.expected)
    if row is None:
        raise HTTPException(401,'Admin authentication required')
    if mutate and not secrets.compare_digest(row['csrf'],digest(request.headers.get('X-CSRF-Token',''))):
        raise HTTPException(403,'CSRF validation failed')
    return admin


def pipeline_for(request, mode=None):
    pipeline = getattr(request.app.state,'pipeline',None)
    if pipeline is None:
        raise HTTPException(503,'Knowledge base not ready')
    if mode is not None and mode not in pipeline.knowledge_bases:
        raise HTTPException(404,'Unknown mode')
    if mode in getattr(pipeline, "profile_errors", {}):
        raise HTTPException(503, "Knowledge base not ready")
    return pipeline

def profile_context(request, mode=None):
    p = getattr(request.app.state, 'pipeline', None)
    if p is None:
        from types import SimpleNamespace
        from copy import deepcopy
        import config
        from admin.profile_settings import apply_saved
        settings = deepcopy(config.KNOWLEDGE_BASES)
        apply_saved(service(request).state, settings, config.ADMIN_MODES)
        from admin.embedding_migration import apply_migrations
        apply_migrations(service(request).state, settings, config.ADMIN_MODES)
        p = SimpleNamespace(knowledge_bases=settings, admin_modes=config.ADMIN_MODES)
    if mode is not None and mode not in p.knowledge_bases:
        raise HTTPException(404, 'Unknown mode')
    return p

@router.get('/status')
def status(request: Request):
    authorized(request)
    p = getattr(request.app.state, 'pipeline', None)
    errors = getattr(p, 'profile_errors', {})
    return {'http':'ready', 'knowledge_base':('degraded' if errors else 'ready') if p is not None else getattr(request.app.state,'index_state','initializing'), 'error':getattr(request.app.state,'index_error',None), 'provider':'not_checked', 'profiles':{m: {'status':'unavailable' if m in errors else 'ready', 'error':errors.get(m)} for m in getattr(p,'knowledge_bases',{})}}

@router.post('/auth/login')
def login(body: Login, request: Request, response: Response):
    admin = service(request)
    scope = request.client.host if request.client else "unknown"
    pair, code = admin.state.login(body.password,admin.expected,scope)
    if not pair:
        if code == 429:
            wait = admin.state.retry_after(scope)
            raise HTTPException(429, f'Login temporarily blocked; retry in {wait} seconds', headers={'Retry-After':str(wait)})
        raise HTTPException(code,'Invalid password')
    token, csrf = pair
    response.set_cookie(COOKIE,token,httponly=True,secure=os.getenv('RAG_ADMIN_INSECURE_LOCAL')!='1',samesite='strict',max_age=28800,path='/admin/api')
    response.headers['Cache-Control'] = 'no-store'
    return {'csrf':csrf}

class PasswordChange(BaseModel):
    current: str = Field(min_length=1,max_length=1024)
    new: str = Field(min_length=1,max_length=1024)

@router.get('/auth/password-policy')
def password_policy(request: Request):
    admin = authorized(request)
    return {'enabled': admin.credentials is not None, 'minimum': minimum()}

@router.post('/auth/password')
def change_password(body: PasswordChange, request: Request, response: Response):
    admin = authorized(request, True)
    if admin.credentials is None:
        raise HTTPException(409, 'External credential store not configured')
    try:
        code = admin.credentials.change(body.current, body.new)
    except ValueError:
        raise HTTPException(422, 'Password length outside policy') from None
    if code != 200:
        raise HTTPException(code, 'Password change rejected')
    with admin.state.db() as db:
        db.execute('DELETE FROM sessions')
        db.execute('INSERT INTO audit VALUES (?,?,?)', (time.time(), 'password_changed', 'admin'))
    response.delete_cookie(COOKIE,path='/admin/api',httponly=True,secure=os.getenv('RAG_ADMIN_INSECURE_LOCAL')!='1',samesite='strict')
    response.headers['Cache-Control'] = 'no-store'
    return {'authenticated':False}

@router.get('/auth/session')
def session(request: Request):
    authorized(request)
    return {'authenticated':True}

@router.post('/auth/logout')
def logout(request: Request,response: Response):
    admin = authorized(request,True)
    with admin.state.db() as db:
        db.execute('DELETE FROM sessions WHERE token=?',(digest(request.cookies[COOKIE]),))
    response.delete_cookie(COOKIE,path='/admin/api',httponly=True,secure=os.getenv('RAG_ADMIN_INSECURE_LOCAL')!='1',samesite='strict')
    response.headers['Cache-Control'] = 'no-store'
    return {'authenticated':False}

def provider_degraded(p, mode):
    error = getattr(p, 'profile_errors', {}).get(mode, '')
    return error in ('ProviderUnavailable', 'TimeoutError') or error.startswith('ProviderStatus HTTP ')


def source_blocked(p, mode, db):
    gate = getattr(p, 'admin_gate', None)
    return (gate is None or mode in gate.writers
            or (mode in gate.blocked and not provider_degraded(p, mode))
            or bool(db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') OR phase IN ('recovery_required','restore_required','restore_sources','index')").fetchone()))


def source_context(request, mode):
    p = getattr(request.app.state, 'pipeline', None)
    if p is None or not getattr(p, 'admin_gate', None):
        raise HTTPException(503, 'Knowledge base initializing')
    if mode not in p.knowledge_bases:
        raise HTTPException(404, 'Unknown mode')
    return p


def source_inventory(p, mode):
    root = Path(p.knowledge_bases[mode]['data_dir'])
    if root.is_symlink() or not root.is_dir():
        raise HTTPException(503, 'Source directory unavailable')
    return {f.name: 'unverified' for f in sorted(root.iterdir())
            if f.is_file() and not f.is_symlink() and f.suffix.lower() in {'.md','.txt','.markdown'}}


@router.get('/collections')
def collections(request: Request):
    admin = authorized(request)
    p = profile_context(request)
    gate = getattr(p, 'admin_gate', None)
    with admin.state.db() as db:
        return [{'mode':m,'collection':s['collection'],'managed':m in p.admin_modes,'blocked':gate is None or m in gate.blocked or m in getattr(p,'profile_errors',{}),'source_blocked':source_blocked(p,m,db)} for m,s in p.knowledge_bases.items()]

@router.get('/documents')
def documents(request: Request, mode: str):
    admin = authorized(request)
    p = source_context(request,mode)
    if provider_degraded(p,mode):
        with p.admin_gate.condition, admin.state.db() as db:
            if source_blocked(p,mode,db):
                raise HTTPException(503,'Synchronization or recovery pending')
            return source_inventory(p,mode)
    p = pipeline_for(request,mode)
    try:
        with p.admin_gate.read(mode):
            return preview(p.vector_stores[mode],p.knowledge_bases[mode]['data_dir'])
    except Busy:
        raise HTTPException(503,'Synchronization in progress') from None

@router.post('/sync/preview')
def dry_run(body: Target,request: Request):
    authorized(request,True)
    return documents(request,body.mode)

@router.post('/sync/jobs',status_code=202)
def start(body: SyncTarget,request: Request):
    admin = authorized(request,True)
    p = pipeline_for(request,body.mode)
    if body.mode not in p.admin_modes:
        raise HTTPException(403,'Read-only source')
    # Preserve the conflict response for an already active job, including
    # recovery-required jobs, before taking a reader lease for preview.
    from admin.batch_jobs import pending
    with admin.state.db() as db:
        if pending(db):
            raise HTTPException(409,'Synchronization already queued')
    if not body.confirm_mirror:
        try:
            with p.admin_gate.read(body.mode):
                if "deleted" in preview(p.vector_stores[body.mode],p.knowledge_bases[body.mode]["data_dir"]).values():
                    raise HTTPException(409,"Mirror deletion requires confirmation")
        except Busy:
            raise HTTPException(503,"Synchronization in progress") from None
    job = secrets.token_hex(16)
    with admin.state.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if pending(db):
            raise HTTPException(409,'Synchronization already queued')
        db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',(job,body.mode,'queued','queued',time.time(),None,None))
    admin.executor.submit(admin.run,p,job,body.mode,confirm_mirror=body.confirm_mirror)
    return {'id':job}

@router.get('/jobs')
def jobs(request: Request):
    return authorized(request).state.rows('SELECT * FROM jobs ORDER BY updated DESC LIMIT 200')

@router.get('/jobs/{job}')
def job_detail(job: str,request: Request):
    rows = authorized(request).state.rows('SELECT * FROM jobs WHERE id=?',(job,))
    if not rows:
        raise HTTPException(404,'Unknown job')
    return rows[0]

@router.get('/audit')
def audit(request: Request):
    return authorized(request).state.rows('SELECT * FROM audit ORDER BY at DESC LIMIT 200')
