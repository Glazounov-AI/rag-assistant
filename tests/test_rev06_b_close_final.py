from types import SimpleNamespace
from providers import model_catalog as c

def test_catalog_isolation(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','fake')
    monkeypatch.setenv('GIGACHAT_AUTH_KEY','fake')
    monkeypatch.setattr(c,'GigaChat',lambda:SimpleNamespace(models=lambda:[{'id':'GigaChat-2'},{'id':'Embeddings'}]))
    monkeypatch.setattr(c,'_shared_client',lambda:SimpleNamespace(models=SimpleNamespace(list=lambda **kw:SimpleNamespace(data=[SimpleNamespace(id='gpt-4o-mini'),SimpleNamespace(id='text-embedding-3-small')]))))
    assert c.list_models('gigachat') == ['GigaChat-2']
    assert c.list_models('openai') == ['gpt-4o-mini']

def test_missing_key(monkeypatch):
    import pytest
    monkeypatch.delenv('GIGACHAT_AUTH_KEY',raising=False)
    with pytest.raises(c.MissingKey): c.list_models('gigachat')
    assert c.safe_error(c.MissingKey()) == 'Нет ключа API'
