from test_f10_admin_http import setup, login, P
from admin.ui import router
from admin.state import State, password_hash
from providers.registry import LazyClient
from unittest.mock import Mock


def test_degraded_admin(setup, monkeypatch):
    import config
    c, app, admin = setup
    app.include_router(router)
    monkeypatch.setattr(config, 'KNOWLEDGE_BASES', app.state.pipeline.knowledge_bases)
    monkeypatch.setattr(config, 'ADMIN_MODES', {'portfolio'})
    app.state.pipeline = None
    app.state.index_state = 'unavailable'
    app.state.index_error = 'ProviderStatus HTTP 401'
    h = login(c)
    assert c.get(P+'/status').json()['knowledge_base'] == 'unavailable'
    assert all(x['blocked'] for x in c.get(P+'/collections').json())
    url = P+'/ui/profile'
    d = c.get(url, params={'mode':'portfolio'}).json()
    assert d['runtime_ready'] is False
    body = dict(d['saved'], mode='portfolio', revision=d['revision'], generation_provider='gigachat', model='GigaChat')
    assert c.put(url, json=body, headers=h).status_code == 200
    assert c.post(P+'/sync/jobs',json={'mode':'portfolio'},headers=h).status_code == 503


def test_login_policy(tmp_path, monkeypatch):
    monkeypatch.setenv('RAG_ADMIN_LOGIN_ATTEMPTS','1')
    monkeypatch.setenv('RAG_ADMIN_LOGIN_WINDOW_SECONDS','60')
    state = State(tmp_path/'admin.db')
    expected = password_hash('correct')
    assert state.login('wrong',expected)[1] == 401
    assert state.login('correct',expected)[1] == 429
    assert 1 <= state.retry_after() <= 60


def test_lazy_client(monkeypatch):
    import providers.registry as module
    factory = Mock()
    monkeypatch.setattr(module,'create_client',factory)
    client = LazyClient(10)
    factory.assert_not_called()
    client.operation()
    factory.assert_called_once_with(timeout=10)


def test_migration_mapping(tmp_path):
    import json
    from admin.embedding_migration import apply_migrations
    state = State(tmp_path/'admin.db')
    settings = {'portfolio':{'collection':'old'}}
    apply_migrations(state,settings,{'portfolio'})
    with state.db() as db:
        db.execute('INSERT INTO embedding_migrations VALUES (?,?)',('portfolio',json.dumps({'collection':'new','embedding_provider':'gigachat','embedding_model':'Embeddings'})))
    apply_migrations(state,settings,{'portfolio'})
    assert settings['portfolio']['collection'] == 'new'
