import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assistant_api'))
from providers.transport import TransportPool
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
import pytest


def test_pool_reuses_and_closes():
    pool = TransportPool()
    factory = Mock()
    with ThreadPoolExecutor(max_workers=8) as executor:
        clients = list(executor.map(lambda _: pool.get('one', factory), range(32)))
    assert all(c is clients[0] for c in clients)
    factory.assert_called_once()
    other = pool.get('two', Mock())
    assert other is not clients[0]
    pool.close()
    pool.close()
    clients[0].close.assert_called_once()
    other.close.assert_called_once()


def test_failed_creation_can_retry():
    pool = TransportPool()
    factory = Mock(side_effect=[RuntimeError('test'), Mock()])
    with pytest.raises(RuntimeError):
        pool.get('one', factory)
    pool.get('one', factory)
    assert factory.call_count == 2
    pool.close()


def test_openai_default_reuses_transport(monkeypatch):
    from providers import openai_adapter as adapter
    from providers.transport import pool
    from types import SimpleNamespace as NS
    pool.close()
    client = Mock()
    client.embeddings.create.return_value = NS(data=[NS(embedding=[1.0])], usage=None)
    factory = Mock(return_value=client)
    monkeypatch.setattr(adapter, 'create_client', factory)
    try:
        for _ in range(2):
            assert adapter.OpenAIEmbedding().embed(text='a', model='m', timeout=2).vector == [1.0]
        factory.assert_called_once()
        assert client.embeddings.create.call_count == 2
        client.close.assert_not_called()
    finally:
        pool.close()
    client.close.assert_called_once()
