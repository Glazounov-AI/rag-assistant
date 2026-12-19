import os
import secrets
import time
import shutil
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from admin.state import State, digest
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

class Admin:
    def __init__(self):
        self.expected = os.environ['RAG_ADMIN_PASSWORD_HASH']
        salt, hashed = self.expected.split(':')
        if len(bytes.fromhex(salt)) != 16 or len(bytes.fromhex(hashed)) != 32:
            raise ValueError('Invalid admin password hash')
        self.state = State(DB_DIR / 'admin' / 'admin.db')
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.root = Path(os.getenv('RAG_ADMIN_ROOT', str(DB_DIR.parent / 'rag')))
        self.lock = ProcessLock(DB_DIR / 'admin' / 'owner.lock')

    def run(self, pipeline, job, mode, restore_from=None):
        phase = "snapshot"
        try:
            with pipeline.admin_gate.write(mode):
                self.state.update(job,'running','snapshot')
                snapshot = self.root / 'snapshots' / job
                shutil.copytree(restore_from or pipeline.knowledge_bases[mode]['data_dir'], snapshot)
                if restore_from:
                    from admin.restore import replay
                    self.state.update(job,'running','restore_sources')
                    phase = 'restore'
                    replay(snapshot,pipeline.knowledge_bases[mode]['data_dir'])
                self.state.update(job,'running','index')
                phase = 'index'
                count = synchronize(pipeline.vector_stores[mode],pipeline.object_registry,mode,pipeline.knowledge_bases[mode],snapshot)
                self.state.update(job,'succeeded','verified',count)
        except Exception as exc:
            self.state.update(job,'failed','restore_required' if phase == 'restore' else 'recovery_required' if phase == 'index' else 'snapshot_failed',error=type(exc).__name__)

    def recover(self):
        # Startup sync has already reconciled live sources before publication.
        with self.state.db() as db:
            db.execute("UPDATE jobs SET status='interrupted',phase='startup_reconciled',updated=? WHERE status IN ('queued','running')",(time.time(),))


def service(request):
    admin = getattr(request.app.state,'admin',None)
    if admin is None:
        raise HTTPException(404,'Administration disabled')
    return admin


def authorized(request, mutate=False):
    admin = service(request)
    row = admin.state.session(request.cookies.get(COOKIE,''))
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
    return pipeline

@router.post('/auth/login')
def login(body: Login, request: Request, response: Response):
    admin = service(request)
    pair, code = admin.state.login(body.password,admin.expected)
    if not pair:
        raise HTTPException(code,'Login rejected')
    token, csrf = pair
    response.set_cookie(COOKIE,token,httponly=True,secure=os.getenv('RAG_ADMIN_INSECURE_LOCAL')!='1',samesite='strict',max_age=28800,path='/admin/api')
    response.headers['Cache-Control'] = 'no-store'
    return {'csrf':csrf}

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

@router.get('/collections')
def collections(request: Request):
    authorized(request)
    p = pipeline_for(request)
    return [{'mode':m,'collection':s['collection'],'managed':m in p.admin_modes,'blocked':m in p.admin_gate.blocked} for m,s in p.knowledge_bases.items()]

@router.get('/documents')
def documents(request: Request, mode: str):
    authorized(request)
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
def start(body: Target,request: Request):
    admin = authorized(request,True)
    p = pipeline_for(request,body.mode)
    if body.mode not in p.admin_modes:
        raise HTTPException(403,'Read-only source')
    job = secrets.token_hex(16)
    with admin.state.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') OR phase IN ('recovery_required','restore_required')").fetchone():
            raise HTTPException(409,'Synchronization already queued')
        db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',(job,body.mode,'queued','queued',time.time(),None,None))
    admin.executor.submit(admin.run,p,job,body.mode)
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
