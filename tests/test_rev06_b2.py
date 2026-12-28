from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from admin.coordinator import Coordinator
from admin.embedding_migration import verify_index, switch_mapping, apply_migrations
from admin.state import State


def test_profile_failure_isolated(monkeypatch,tmp_path):
    import rag_pipeline as m
    p = m.RAGPipeline.__new__(m.RAGPipeline)
    p.knowledge_bases = {x: {'collection':x,'data_dir':str(tmp_path)} for x in ('bad','good')}
    p.default_mode = 'bad'
    p.admin_gate = Coordinator()
    p.vector_stores = {}; p.profile_errors = {}; p.object_registry = None
    p._managed_startup = False
    good = Mock()
    monkeypatch.setattr(m,'validate_catalog',lambda s:None)
    def factory(collection_name, **kw):
        if collection_name == 'bad': raise RuntimeError('secret')
        return good
    monkeypatch.setattr(m,'VectorStore',factory)
    p.initialize_profile('bad'); p.initialize_profile('good')
    assert p.profile_errors == {'bad':'RuntimeError'}
    assert p.vector_stores == {'good':good}
    assert p.admin_gate.blocked == {'bad'}
    monkeypatch.setattr(m,'VectorStore',lambda **kw:good)
    p.initialize_profile('bad')
    assert not p.profile_errors and not p.admin_gate.blocked
    assert p.vector_store is good


def test_mapping_switch(tmp_path):
    state=State(tmp_path/'admin.db')
    settings={'m':{'collection':'old'}}
    apply_migrations(state,settings,{'m'})
    switch_mapping(state,'m',{'collection':'old'},{'collection':'new'})
    apply_migrations(state,settings,{'m'})
    assert settings['m']['collection']=='new'
    assert 'old' in state.rows('SELECT payload FROM embedding_migration_history')[0]['payload']


def test_verify_index_content(tmp_path,monkeypatch):
    import admin.sync
    f=tmp_path/'a.md'; f.write_text('hello')
    monkeypatch.setattr(admin.sync,'preview',lambda *a:{'a.md':'current'})
    store=Mock(); store._list_data_files.return_value=[f]; store._chunk_text.return_value=['hello']
    store.collection.count.return_value=1
    rows={'ids':['a.md_rev_0'],'documents':['hello'],'metadatas':[{'source':'a.md'}],'embeddings':[[1.,0.]]}
    store.collection.get.return_value=rows
    assert verify_index(store,tmp_path)==1
    rows['documents']=['wrong']
    with pytest.raises(RuntimeError): verify_index(store,tmp_path)
    rows['documents']=['hello']; rows['embeddings']=[[float('nan'),0.]]
    with pytest.raises(RuntimeError): verify_index(store,tmp_path)
