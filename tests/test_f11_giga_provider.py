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
    store=VectorStore.create('f11_identity',tmp_path,embedding_provider='gigachat',embedding_model='Embeddings')
    assert store.collection.metadata['rag_embedding_identity']=='gigachat:Embeddings'
    with pytest.raises(ValueError,match='identity mismatch'):
        VectorStore('f11_identity',tmp_path)

def test_token_reuse_and_invalidation(monkeypatch):
    import time
    monkeypatch.setenv('GIGACHAT_AUTH_KEY','test-only')
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith('oauth'):
            return httpx.Response(200,json={'access_token':'token','expires_at':int((time.time()+600)*1000)})
        if len(calls)==4:
            return httpx.Response(401)
        return httpx.Response(200,json={'data':[{'embedding':[1.,2.]}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter=GigaChat(client)
        def embed(): return adapter.embed(text='a',model='Embeddings',timeout=5)
        embed(); embed()
        assert len(calls)==3
        with pytest.raises(ProviderStatus): embed()
        embed()
        assert sum(p.endswith('oauth') for p in calls)==2


def test_legacy_index_preserved(tmp_path, monkeypatch):
    import chromadb
    from vector_store import VectorStore
    monkeypatch.setenv('OPENAI_API_KEY','test-only')
    client=chromadb.PersistentClient(path=str(tmp_path))
    col=client.create_collection('legacy_index',metadata={'hnsw:space':'cosine','custom':'keep'})
    col.add(ids=['a','b'],embeddings=[[1.,0.],[10.,1.]],documents=['a','b'])
    store=VectorStore('legacy_index',tmp_path)
    assert store.collection.count()==2
    assert store.collection.metadata['custom']=='keep'
    with pytest.raises(ValueError,match='legacy index'):
        VectorStore('legacy_index',tmp_path,embedding_provider='gigachat',embedding_model='Embeddings')
    assert store.collection.query(query_embeddings=[[1.,0.]],n_results=2)['ids'][0]==['a','b']
    assert store.collection.query(query_embeddings=[[1.,0.]],n_results=2)['distances'][0][1] < .01


def test_empty_legacy_cosine(tmp_path, monkeypatch):
    import chromadb
    from vector_store import VectorStore
    client=chromadb.PersistentClient(path=str(tmp_path))
    client.create_collection('empty_legacy',metadata={'hnsw:space':'cosine','custom':'keep'})
    with pytest.raises(ValueError,match='Legacy index requires explicit embedding migration'):
        VectorStore('empty_legacy',tmp_path,embedding_provider='gigachat',embedding_model='Embeddings')
    store=VectorStore('empty_legacy',tmp_path)
    assert store.collection.metadata['custom']=='keep'
    store.collection.add(ids=['a','b'],embeddings=[[1.,0.],[10.,1.]])
    assert store.collection.query(query_embeddings=[[1.,0.]],n_results=2)['distances'][0][1] < .01
