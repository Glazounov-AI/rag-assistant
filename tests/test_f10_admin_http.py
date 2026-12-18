"""HTTP contract tests with isolated SQLite and a simulated indexing service."""
import sys
from pathlib import Path
from types import SimpleNamespace
import threading
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assistant_api'))
from admin import router as routes
from admin.state import password_hash
from admin.coordinator import Coordinator

@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(routes, 'DB_DIR', tmp_path / 'db')
    monkeypatch.setenv('RAG_ADMIN_ROOT', str(tmp_path / 'rag'))
    monkeypatch.setenv('RAG_ADMIN_PASSWORD_HASH', password_hash('test-secret'))
    monkeypatch.delenv('RAG_ADMIN_INSECURE_LOCAL', raising=False)
    app = FastAPI(); app.include_router(routes.router)
    admin = routes.Admin(); app.state.admin = admin
    src = tmp_path / 'source'; src.mkdir(); (src / 'a.md').write_text('test')
    app.state.pipeline = SimpleNamespace(knowledge_bases={m: {'collection': m, 'data_dir': src} for m in ('portfolio','package')}, admin_modes={'portfolio'}, admin_gate=Coordinator(), vector_stores={'portfolio': object(), 'package': object()}, object_registry=None)
    monkeypatch.setattr(routes, 'preview', lambda *args: {'a.md': 'new'})
    with TestClient(app, base_url='https://testserver') as client:
        yield client, app, admin
    admin.executor.shutdown(wait=True)

P = '/admin/api'
def login(c):
    r = c.post(P+'/auth/login', json={'password':'test-secret'})
    assert r.status_code == 200
    assert all(x in r.headers['set-cookie'].lower() for x in ('httponly','secure','samesite=strict'))
    return {'X-CSRF-Token':r.json()['csrf']}

def test_auth_csrf_logout(setup):
    c, app, admin = setup
    assert c.get(P+'/collections', headers={'Authorization':'Bearer client-key'}).status_code == 401
    h = login(c)
    assert c.get(P+'/auth/session').status_code == 200
    assert c.post(P+'/sync/preview',json={'mode':'portfolio'}).status_code == 403
    assert c.post(P+'/sync/preview',json={'mode':'portfolio'},headers=h).json() == {'a.md':'new'}
    assert c.post(P+'/auth/logout',headers=h).status_code == 200
    assert c.get(P+'/auth/session').status_code == 401
    assert admin.state.rows('SELECT * FROM sessions') == []

def test_disabled_and_unknown(setup):
    c, app, admin = setup
    h = login(c)
    assert c.get(P+'/documents',params={'mode':'unknown'}).status_code == 404
    assert c.get(P+'/jobs/missing').status_code == 404
    app.state.admin = None
    assert c.get(P+'/collections').status_code == 404

def test_jobs_and_readonly(setup, monkeypatch):
    c, app, admin = setup; h = login(c)
    entered, release = threading.Event(), threading.Event()
    def sync(*args):
        entered.set(); assert release.wait(5); return 1
    monkeypatch.setattr(routes,'synchronize',sync)
    assert c.post(P+'/sync/jobs',json={'mode':'package'},headers=h).status_code == 403
    r = c.post(P+'/sync/jobs',json={'mode':'portfolio'},headers=h)
    assert r.status_code == 202; job = r.json()['id']
    try:
        assert entered.wait(3)
        assert c.get(P+'/documents',params={'mode':'portfolio'}).status_code == 503
        assert c.get(P+'/documents',params={'mode':'package'}).status_code == 200
        assert c.post(P+'/sync/jobs',json={'mode':'portfolio'},headers=h).status_code == 409
    finally: release.set()
    admin.executor.shutdown(wait=True)
    assert c.get(P+'/jobs/'+job).json()['status'] == 'succeeded'
    assert c.get(P+'/audit').status_code == 200

def test_failed_index_stays_blocked(setup, monkeypatch):
    c, app, admin = setup; h = login(c)
    def fail(*args): raise RuntimeError('private detail')
    monkeypatch.setattr(routes,'synchronize',fail)
    r = c.post(P+'/sync/jobs',json={'mode':'portfolio'},headers=h)
    assert r.status_code == 202
    admin.executor.shutdown(wait=True)
    row = c.get(P+'/jobs/'+r.json()['id']).json()
    assert row['phase'] == 'recovery_required' and row['error'] == 'RuntimeError'
    assert c.get(P+'/documents',params={'mode':'portfolio'}).status_code == 503
    assert c.post(P+'/sync/jobs',json={'mode':'portfolio'},headers=h).status_code == 409
