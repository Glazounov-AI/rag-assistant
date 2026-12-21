import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'assistant_api'))
import httpx
import pytest
from providers.giga_adapter import GigaChat, ProviderStatus, ProviderUnavailable
from providers.openai_adapter import registry

def test_giga_transport(monkeypatch):
    monkeypatch.setenv('GIGACHAT_AUTH_KEY','test-only')
    requests=[]
    def handler(req):
        requests.append(req)
        if req.url.path.endswith('oauth'):
            assert req.headers['Authorization']=='Basic test-only'
            return httpx.Response(200,json={'access_token':'token'})
        assert req.headers['Authorization']=='Bearer token'
        if req.url.path.endswith('embeddings'):
            return httpx.Response(200,json={'data':[{'embedding':[0.1,0.2]}]})
        return httpx.Response(200,json={'choices':[{'message':{'content':'{}'},'finish_reason':'stop'}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert registry.embedding('gigachat',client=client).embed(text='a',model='Embeddings',timeout=5).vector==[0.1,0.2]
        assert registry.generation('gigachat',client=client).complete(model='GigaChat',messages=[{'role':'system','content':'test'}],temperature=0,max_tokens=20,timeout=5,schema={'type':'object'}).content=='{}'
    assert len(requests)==4
    assert requests[0].headers['RqUID'] != requests[2].headers['RqUID']

def test_no_fallback(monkeypatch):
    monkeypatch.setenv('GIGACHAT_AUTH_KEY','test-only')
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(503))) as client:
        with pytest.raises(ProviderStatus): GigaChat(client).embed(text='a',model='Embeddings',timeout=5)

def test_missing_credentials(monkeypatch):
    monkeypatch.delenv('GIGACHAT_AUTH_KEY',raising=False)
    with pytest.raises(ProviderUnavailable): GigaChat().embed(text='a',model='Embeddings',timeout=5)

def test_embedding_identity(tmp_path,monkeypatch):
    from vector_store import VectorStore
    monkeypatch.setenv('OPENAI_API_KEY','test-only')
    store=VectorStore('f11_identity',tmp_path,embedding_provider='gigachat',embedding_model='Embeddings')
    assert store.collection.metadata['rag_embedding_identity']=='gigachat:Embeddings'
    with pytest.raises(ValueError,match='identity mismatch'):
        VectorStore('f11_identity',tmp_path)
