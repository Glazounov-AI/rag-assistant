import httpx
import pytest
from types import SimpleNamespace
from providers.giga_adapter import GigaChat, api_base
from providers import ProviderStatus, Completion
from providers.registry import registry
from generation import generate
from fastapi import HTTPException


def test_new_endpoint_and_402(monkeypatch):
    monkeypatch.delenv('GIGACHAT_API_BASE', raising=False)
    monkeypatch.setenv('GIGACHAT_AUTH_KEY','test-only')
    calls=[]
    def handler(req):
        calls.append(str(req.url))
        if req.url.path.endswith('oauth'):
            return httpx.Response(200,json={'access_token':'test'})
        return httpx.Response(402)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderStatus) as e:
            GigaChat(client).embed(text='test',model='Embeddings',timeout=5)
    assert e.value.status_code==402
    assert calls[-1]=='https://api.giga.chat/v1/embeddings'
    assert len(calls)==2
    monkeypatch.setenv('GIGACHAT_API_BASE','http://example.com')
    with pytest.raises(ValueError): api_base()

@pytest.mark.parametrize('content,valid',[('```json\n{"label":"ok"}\n```',True),('{"label":"bad"}',False),('prefix {"label":"ok"}',False)])
def test_structured(monkeypatch,content,valid):
    adapter=SimpleNamespace(complete=lambda **kw:Completion(content,'GigaChat',1,2,'stop',None))
    monkeypatch.setattr(registry,'generation',lambda *a,**kw:adapter)
    p=SimpleNamespace(provider='gigachat',model='GigaChat',profile='test',temperature=0,max_tokens=128,timeout_seconds=10)
    schema={'type':'object','properties':{'label':{'const':'ok'}},'required':['label'],'additionalProperties':False}
    if valid: assert generate((p,'test',schema),'test')['result']=={'label':'ok'}
    else:
        with pytest.raises(HTTPException) as e: generate((p,'test',schema),'test')
        assert e.value.status_code==502
